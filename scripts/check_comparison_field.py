"""Offline field replay for cross-tabs, fresh photo inference and saved video batches.

All database writes are temporary. These are selected review cases, not a test
set for ranking classifiers. Print aggregate integration checks only.
"""
from collections import Counter
import json
from pathlib import Path
import re
import sys
import tempfile
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]

from PySide6.QtCore import QCoreApplication, qInstallMessageHandler

from scripts.check_round_replay import CheckFailed, SOURCE, check, fingerprint, session
from scripts.import_field_cases import batch_id, import_cases, note_id, record_id
from faceguard.data_locations import data_location
from faceguard.detection import DetectionWorker
from faceguard.diff_export import export_diff
from faceguard.history import HistoryStore
from faceguard.library import compare_batches
from faceguard.model_registry import checked_generation_profile, digest, generation_profiles, manifest

PROBLEMS = ('false_positive', 'false_negative', 'location', 'other')
PROFILES = ('stable', 'gpt-low-fpr-20261101')
QUERY = '实测1227'


def read_rows(path):
    with path.open(encoding='utf-8-sig') as stream:
        return [json.loads(line) for line in stream if line.strip()]


def expectations(cases):
    """Build independent counts from the field input, before importing it."""
    expected = {}
    groups = {}
    for case in cases:
        sample, path = case['sample_id'], Path(case['path']).resolve()
        for i, note in enumerate(case['notes']):
            key = batch_id(sample) + '/' + (note.get('id') or note_id(sample, i))
            metadata = note['case']
            issue = metadata['issue']
            problem = issue if issue in PROBLEMS[:2] else (
                'location' if issue in ('missed_face', 'shifted_box', 'wrong_box') else 'other')
            scene = unicodedata.normalize('NFKC', metadata['scene'])
            tags = {'tag:' + ' '.join(t.split()).casefold() for t in re.split(r'[、,;·\r\n]+', scene) if t.strip()}
            group = metadata['group']
            # Each field file here has exactly one nonempty family label.
            check(group and groups.setdefault(path, group) == group, 'fixture_family')
            expected[key] = dict(file=path, family=group, task=note['task'], sceneTag=tags,
                                 problem=problem, status=note.get('status', 'pending'))
    check(len(expected) == 135 and len(groups) == 134 and len(set(groups.values())) == 113, 'fixture')
    return expected


def check_counts(actual, items):
    statuses = Counter(r['status'] for r in items)
    expected = dict(notes=len(items), files=len({r['file'] for r in items}),
                    families=len({r['family'] for r in items}),
                    **{k: statuses[k] for k in ('verified', 'pending', 'insufficient')})
    check(all(actual[k] == v for k, v in expected.items()), 'cross_tab_counts')


def check_analysis(database, cases, report):
    expected = expectations(cases)
    loaded = import_cases(SOURCE, database, apply=True)
    check(loaded['new_notes'] == len(expected), 'import')
    with session(database) as library:
        library.setFilters(dict(query=QUERY))
        grid = library.analysis
        check(tuple(c['key'] for c in grid['columns']) == PROBLEMS, 'problem_columns')
        check({r['id'] for r in library.rows} == expected.keys(), 'opinion_ids')
        check_counts(grid['totals'], expected.values())
        totals = Counter(r['problem'] for r in expected.values())
        check(totals == dict(false_positive=33, false_negative=96, location=2, other=4), 'problems')
        for cell in grid['totals']['cells']:
            check_counts(cell, [r for r in expected.values() if r['problem'] == cell['key']])
        intersections = nonempty = 0
        for dimension in ('sceneTag', 'task'):
            groups = {}
            for key, row in expected.items():
                for group in row[dimension] if dimension == 'sceneTag' else [row[dimension]]:
                    groups.setdefault(group, {})[key] = row
            check({line['key'] for line in grid[dimension]} == groups.keys(), 'cross_tab_groups')
            for line in grid[dimension]:
                group = groups[line['key']]
                check_counts(line, group.values())
                check(tuple(c['key'] for c in line['cells']) == PROBLEMS, 'cell_columns')
                for cell in line['cells']:
                    selected = {k: r for k, r in group.items() if r['problem'] == cell['key']}
                    check_counts(cell, selected.values())
                    filters = {dimension: line['key'], 'query': QUERY, 'problem': cell['key']}
                    library.setFilters(filters)
                    check({r['id'] for r in library.rows} == selected.keys(), 'drill_down_ids')
                    check_counts(library.analysis['totals'], selected.values())
                    intersections += 1
                    nonempty += bool(selected)
        report.update(opinions=len(expected), files=loaded['new_records'], families=grid['totals']['families'],
                      problems=totals, scene_tags=len(grid['sceneTag']), tasks=len(grid['task']),
                      intersections=intersections, nonempty=nonempty)
        filters = dict(query=QUERY, task='generation', problem='false_negative')
        library.setFilters(filters)
        keys = [r['id'] for r in library.rows]
        batches = list(dict.fromkeys(r['batchId'] for r in library.rows))[:2]
        library.setFilters(dict(filters, batchIds=batches))
        subset = {k for k in keys if k.split('/', 1)[0] in batches}
        check({r['id'] for r in library.rows} == subset, 'two_batch_filter')
        check_counts(library.analysis['totals'], [expected[k] for k in subset])
        library.setFilters(filters)
        check(len(keys) == 83 and library.startRound(), 'start_from_cell')
        check(library.skipRound(keys[0]), 'skip')
        check(library.save(keys[1], dict(status='insufficient', reason='临时库回放')), 'save')
        check(library.pauseRound(keys[9]), 'pause')

    with session(database) as library:
        check(not library.roundInfo['active'] and library.savedRound['remaining'] == 81, 'checkpoint')
        check(library.resumeRound(), 'resume')
        info = library.roundInfo
        check(info['current'] == keys[9] and [r['id'] for r in info['rows']] == keys[2:]
              and info['skipped'] == info['insufficient'] == 1, 'resumed_selection')
        check(library.endRound(), 'end')
        library.setFilters(filters)
        expected[keys[1]]['status'] = 'insufficient'
        check_counts(library.analysis['totals'], [expected[k] for k in keys])
        report.update(round_selected=len(keys), resumed_remaining=len(info['rows']))


def select_photos(cases, local):
    """Take four original photos per label without consulting either model's scores."""
    photos = {Path(c['path']).resolve(): c['result'] for c in cases if c['result']['media_type'] == 'image'}
    raw = data_location('field_raw').resolve()
    selected = []
    for label in ('real', 'fake'):
        candidates = []
        for row in local:
            path = Path(row['path']).resolve()
            if row['task'] != 'generation' or row['label'] != label or path not in photos:
                continue
            if photos[path]['faces'] > 0 and path.is_relative_to(raw):
                candidates.append((photos[path]['faces'], row['sha256'], path, label, photos[path]['source_signature']))
        selected.extend(sorted(candidates, key=lambda item: item[:2])[:4])
    check(len({r[1] for r in selected}) == 8, 'balanced_selection')
    return selected


def infer(history, selected):
    import cv2
    import torch
    from faceguard.inference.face_analysis import FaceAnalyzer

    torch.set_num_threads(2)
    cv2.setNumThreads(1)
    stable = manifest()['models']['generation.pt']
    candidate = next(p for p in generation_profiles() if p['id'] == PROFILES[1])
    thresholds = [stable['frame_threshold'], candidate['threshold']]
    checkpoints = [checked_generation_profile(p) for p in PROFILES]
    hashes = [digest(p) for p in checkpoints]
    check(hashes[0] != hashes[1], 'model_versions')
    analyzers = [FaceAnalyzer(device='cpu', generation_checkpoint=p) for p in checkpoints]
    for count, sha, path, _, signature in selected:
        check(digest(path) == sha, 'photo_hash')
        identifier = history.add(path, 'image', path.suffix.upper())
        batches = []
        for i, profile in enumerate(PROFILES):
            results = []
            worker = DetectionWorker(str(path), task='both', analyzer=analyzers[i],
                                     generation_profile=profile, source_signature=signature)
            worker.completed.connect(results.append)
            worker.run()
            check(len(results) == 1 and not results[0].get('errors'), 'photo_inference')
            result = results[0]
            generation = result['results']['generation']
            check(generation['model_sha256'] == hashes[i] and generation['faces'] == count and
                  all(r['threshold'] == thresholds[i] for r in generation['face_results']), 'model_metadata')
            check(result['source_signature'] == signature and Path(result['path']) == path, 'version')
            batches.append(history.set_result(identifier, result, new_batch=True))
        left, right = (history.get(identifier, b) for b in batches)
        check(left['batch_no'] == 1 and right['batch_no'] == 2 and
              left['file_path'] == right['file_path'] == str(path), 'batch_origin')
        yield left, right


def verify_export(database, comparison, report):
    destination = database.with_suffix('.txt')
    export_diff(destination, comparison)
    text = destination.read_text(encoding='utf-8-sig')
    check(all(s['fileName'] not in text for s in comparison['sides']), 'export_name')
    check(not re.search(r'(?:[a-zA-Z]:[/\\]|file://)', text), 'export_path')
    details = text.split('逐条明细\n')[1].splitlines()[1:]
    rows = comparison['diff']['rows']
    check(len(details) == len(rows), 'export_coverage')
    for number, (detail, row) in enumerate(zip(details, rows), 1):
        values = detail.split('\t')
        check(len(values) == 8 and values[0] == str(number), 'export_columns')
        check([values[i] for i in (2, 3, 4, 6)] ==
              [row[k] for k in ('label', 'task', 'before', 'after')], 'export_values')
    report['text_exports'] = report.get('text_exports', 0) + 1
    report['export_rows'] = report.get('export_rows', 0) + len(rows)


def compare_photos(database, selected, report):
    history = HistoryStore(database)
    changes = Counter()
    pairs = list(infer(history, selected))
    for left, right in pairs:
        comparison = compare_batches(left, right)
        diff = comparison['diff']
        check(diff['available'] and diff['rows'], 'comparison_available')
        verify_export(database, comparison, report)
        a, b = [json.loads(r['result_json']) for r in (left, right)]
        check(a['source_signature'] == b['source_signature'], 'saved_version')
        check(a['results']['manipulation'] == b['results']['manipulation'], 'unchanged_control')
        expected = Counter()
        for task, title in [('generation', '整脸生成'), ('manipulation', '面部篡改')]:
            before, after = [r['results'][task]['face_results'] for r in (a, b)]
            check(len(before) == len(after) == a['faces'], 'position_count')
            for index, (one, two) in enumerate(zip(before, after)):
                check(one['detected_bbox'] == two['detected_bbox'], 'same_position')
                x, y = [r['score'] >= r['threshold'] for r in (one, two)]
                kind = 'stable' if x == y else 'added' if y else 'removed'
                expected[index, index, title, kind] += 1
        actual = Counter((r['left'], r['right'], r['task'], r['kind']) for r in diff['rows'])
        check(actual == expected, 'diff_alignment')
        counts = Counter(r['kind'] for r in diff['rows'])
        check(Counter({m['key']: m['value'] for m in diff['metrics']}) == counts, 'diff_metrics')
        changes.update(counts)
    unrelated = compare_batches(pairs[0][0], pairs[1][1])['diff']
    check(not unrelated['available'] and not unrelated['rows'], 'unrelated_files')
    report.update(photos=Counter(item[3] for item in selected), profiles=PROFILES,
                  paired_batches=len(pairs), faces=sum(x[0] for x in selected), changes=changes,
                  same_media_versions=True, unchanged_manipulation=True, unrelated_blocked=True)


def check_video_diff(comparison, observations, *, coverage_only=False):
    """Index the saved observations independently of the product's timeline and diff."""
    diff = comparison['diff']
    check(diff['available'], 'video_alignment')
    rows = {r['left']: r for r in diff['rows']}
    left = right = omitted = 0
    for sample in observations:
        faces, frame = sample['faces'], sample['frame_index']
        check(faces and not sample['unanalysed_faces'], 'video_fixture')
        if coverage_only and sample['phase'] == 'refinement':
            row = rows[left]
            check(row['kind'] == 'sampling' and row['right'] == -1 and row['label'] == f'帧 {frame}',
                  'omitted_sample')
            left += len(faces)
            omitted += 1  # A missing frame counts once, even if it contains multiple faces.
            continue
        for face in faces:
            row = rows[left]
            check(row['kind'] == 'stable' and row['right'] == right and row['before'] == row['after']
                  and row['label'].startswith(f"帧 {frame} · #{face['face_id']} "), 'video_face')
            for side, index in zip(comparison['sides'], (left, right)):
                score = side['points'][index]['scores'][0]
                check(score['value'] == face['score'] and score['threshold'] == face['threshold']
                      and (score['tone'] == 'alert') == (face['decision'] == 'suspected_manipulation'),
                      'video_reading')
            left += 1
            right += 1
    check(len(diff['rows']) == len(rows) == right + omitted, 'video_rows')
    check(Counter({m['key']: m['value'] for m in diff['metrics']}) ==
          Counter(stable=right, sampling=omitted), 'video_metrics')
    return right, omitted


def replay_videos(database, cases, report):
    """Duplicate stored results in the disposable case DB. Never decode or infer a new video."""
    history = HistoryStore(database)
    videos = [c for c in cases if c['result']['media_type'] == 'video']
    check(len(videos) == 14, 'video_cases')
    frames = stable = multiple = shared = omitted = 0
    for case in videos:
        sample, original = case['sample_id'], case['result']
        key = record_id(sample)
        observations = original['observations']
        duplicate = history.set_result(key, original, new_batch=True)
        left = history.get(key, batch_id(sample))
        right = history.get(key, duplicate)
        check(left['batch_id'] != right['batch_id'] and left['file_path'] == right['file_path']
              and json.loads(left['result_json']) == json.loads(right['result_json']) == original,
              'replayed_batch')
        comparison = compare_batches(left, right)
        count, _ = check_video_diff(comparison, observations)
        verify_export(database, comparison, report)
        frames += len(observations)
        stable += count
        multiple += sum(len(s['faces']) > 1 for s in observations)

        # Synthetic coverage check only. Reuse the recorded scores for retained frames.
        kept = [s for s in observations if s['phase'] == 'coverage']
        check(0 < len(kept) < len(observations), 'video_phases')
        sparse = dict(original, observations=kept, sampled_frames=len(kept), face_frames=len(kept),
                      refined_frames=0, faces=sum(len(s['faces']) for s in kept))
        simulated = history.set_result(key, sparse, new_batch=True)
        comparison = compare_batches(left, history.get(key, simulated))
        matched, missing = check_video_diff(comparison, observations, coverage_only=True)
        verify_export(database, comparison, report)
        shared += matched
        omitted += missing
    report['video_replay'] = dict(videos=len(videos), frames=frames, multi_face_frames=multiple,
                                  unchanged_face_verdicts=stable, inference_rerun=False)
    report['simulated_coverage'] = dict(common_frames=frames-omitted, omitted_frames=omitted,
                                       aligned_face_verdicts=shared)


def main():
    qInstallMessageHandler(lambda *_: None)
    app = QCoreApplication([])
    report = dict(passed=False, temporary_database=True)
    try:
        cases = read_rows(SOURCE)
        local = data_location('field_manifest') / 'local.jsonl'
        selected = select_photos(cases, read_rows(local))
        sources = [SOURCE, local, *(Path(case['path']) for case in cases)]
        check(all(p.is_absolute() and not p.drive.startswith('\\') for p in sources), 'local_inputs')
        before = fingerprint(sources)
        with tempfile.TemporaryDirectory(prefix='faceguard-comparison-') as folder:
            database = Path(folder) / 'cases.sqlite3'
            check_analysis(database, cases, report)
            replay_videos(database, cases, report)
            compare_photos(Path(folder) / 'pairs.sqlite3', selected, report)
        check(before == fingerprint(sources), 'sources_changed')
        report.update(passed=True, sources_unchanged=True)
    except Exception as error:
        report['failed_check'] = str(error) if isinstance(error, CheckFailed) else type(error).__name__
    finally:
        app.quit()
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
