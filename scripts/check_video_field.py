"""Offline RTFS-10K integration check. No acquisition, history writes or tuning.

Default: rerun seven deliberately selected pairs, including the known multi-face
samples and review windows. Repeat the first two clips to test reproducibility.
--verify-only rechecks existing raw data without inference. --resume skips
verified files. --first 3 --single-pass runs just three clips. These selected
clips must not be used to estimate accuracy.
"""
import argparse
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]

from faceguard.data_locations import data_location, resolve_data_path
from faceguard.model_registry import checked_resource, digest, manifest

OUTPUT = ROOT / 'outputs/phase13/field'
# Zero-based positions in the collector's pinned order. First three cover the
# busiest multi-face scene, multiple windows and the other multi-face scene.
ORDER = (47, 45, 13, 21, 39, 46, 44, 12, 20, 38, 1, 27, 0, 26)


def check(value, message):
    if not value:
        raise ValueError(message)


def load(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix('.part')
    temp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    temp.replace(path)


def signature(path):
    info = path.stat()
    return dict(size=info.st_size, mtime_ns=info.st_mtime_ns)


def sources():
    # Reuse only offline validation and selection from the acquisition script.
    from scripts.collect_field_video import BASE, REVISION, TABLES, select, verify_selection

    index = data_location('field_manifest') / 'video.jsonl'
    root = data_location('field_raw') / 'video'
    metadata = data_location('field_provenance') / 'video'
    check(load(metadata / 'receipt.json')['manifest_sha256'] == digest(index), 'manifest')
    for name, sha in TABLES.items():
        check(digest(metadata / name) == sha, 'source_table')
    records = [json.loads(line) for line in index.read_text(encoding='utf-8-sig').splitlines()]
    verify_selection(records)
    for pair, (scene, video, swap) in enumerate(select()):
        for fake in (0, 1):
            row = records[2 * pair + fake]
            folder = swap['generator'] if fake else 'original_videos'
            filename = (swap if fake else video)['filename']
            path = (root / folder / filename).resolve()
            check(row['origin'] == BASE + folder + '/' + filename and row['revision'] == REVISION
                  and row['source'] == 'RTFS-10K' and row['task'] == 'manipulation'
                  and row['label'] == ('fake' if fake else 'real') and row['stratum'] == scene
                  and row['generator'] == (folder if fake else '') and row['group'] == 'rtfs-' + video['id']
                  and row['original_video'] == video['filename']
                  and row['sample_id'] == 'rtfs-' + row['sha256'][:14], 'source_metadata')
            check(resolve_data_path(row['path']) == path and path.is_relative_to(root.resolve()), 'source_path')
            row['path'] = path
    chosen = [records[i] for i in ORDER]
    check(len({r['group'] for r in chosen}) == 7 and
          all(i ^ 1 in ORDER for i in ORDER), 'paired_selection')
    for row in chosen:
        row['signature'] = signature(row['path'])
        check(digest(row['path']) == row['sha256'], 'source_hash')
    return chosen


def infer(row, analyzer):
    from faceguard.detection import DetectionWorker

    results, failures = [], []
    worker = DetectionWorker(str(row['path']), analyzer=analyzer, source_signature=row['signature'])
    worker.completed.connect(results.append)
    worker.failed.connect(failures.append)
    worker.run()  # Deliberately serial, with exactly the controller's worker logic.
    check(len(results) == 1 and not failures, 'worker_failed: ' + row['sample_id'])
    return results[0]


def raw_path(row, repeat=False):
    return OUTPUT / ('repeat' if repeat else 'raw') / (row['sample_id'] + '.json')


def run_workers(rows, resume, single_pass):
    import cv2
    import torch
    from faceguard.inference.face_analysis import FaceAnalyzer

    torch.set_num_threads(2)
    torch.set_num_interop_threads(1)
    cv2.setNumThreads(1)
    for repeat, batch in ((False, rows), (True, [] if single_pass else rows[:2])):
        analyzer = FaceAnalyzer(device='cpu')
        for row in batch:
            if resume and raw_path(row, repeat).is_file():
                verify_row(row, repeat)
                print('checked cache', row['sample_id'], flush=True)
                continue
            start = time.monotonic()
            result = infer(row, analyzer)
            write(raw_path(row, repeat), result)
            print('repeat' if repeat else 'raw', row['sample_id'], result['sampled_frames'],
                  result['faces'], len(result['review_windows']), round(time.monotonic() - start, 2),
                  flush=True)


def evidence(result, faces):
    """Reconstruct actual contributing endpoints, independent of timeline.py.

    The cartesian product of the saved frames and track IDs would incorrectly
    mark spectators in merged windows. Pair before inspecting window membership.
    """
    windows, policy = result['review_windows'], result['review_policy']
    fps, duration = result['fps'], result['duration_seconds']
    groups = defaultdict(list)
    for index, (frame, face) in enumerate(faces):
        groups[face['track_id']].append((frame, index, face['score']))
    scores, members, endpoints, partners = [], defaultdict(list), {}, {}
    for track, observations in groups.items():
        for (a, left, x), (b, right, y) in zip(observations, observations[1:]):
            if (b - a) / fps > policy['max_gap_seconds']:
                continue
            score = (x + y) / 2
            scores.append(score)
            if score < policy['threshold']:
                continue
            matches = [i for i, w in enumerate(windows) if track in w['track_ids'] and
                       a in w['evidence_frames'] and b in w['evidence_frames']]
            check(len(matches) == 1, 'pair_coverage')
            window = matches[0]
            members[window].append(score)
            for index, other in ((left, right), (right, left)):
                check(endpoints.setdefault(index, window) == window, 'duplicate_endpoint')
                if index not in partners or partners[index]['mean'] < score:
                    partners[index] = dict(other=other, mean=score, threshold=policy['threshold'])
    review = result['temporal_review']
    check(review['score'] == max(scores, default=None) and review['threshold'] == policy['threshold']
          and review['decision'] == ('review_alerts' if members else 'no_review_alerts' if scores else
                                     'unavailable'), 'temporal_verdict')
    for i, window in enumerate(windows):
        contributing = [faces[d] for d, key in endpoints.items() if key == i]
        frames = sorted({frame for frame, _ in contributing})
        tracks = sorted({face['track_id'] for _, face in contributing})
        check(frames and frames == window['evidence_frames'] and tracks == window['track_ids']
              and window['peak_score'] == max(members[i])
              and window['start_seconds'] == max(0., frames[0] / fps - .25)
              and window['end_seconds'] == min(duration, frames[-1] / fps + .25), 'window_metadata')
    return endpoints, partners


def check_tracks(sequence):
    points, samples = sequence['points'], sequence['samples']
    groups = defaultdict(list)
    for point in points:
        groups[point['track']].append(point['detail'])
    check(len(groups) == len(sequence['tracks']), 'track_count')
    for track in sequence['tracks']:
        indices = groups.pop(track['id'])
        check(indices == track['members'] and track['peak'] == max(indices, key=lambda i: points[i]['score'])
              and track['alerts'] == sum(points[i]['alert'] for i in indices)
              and track['evidence'] == sum(points[i]['evidence'] for i in indices), 'track_members')
        for previous, current in zip(indices, indices[1:]):
            a, b = points[previous], points[current]
            first, last = a['sample'], b['sample']
            check(1 <= last - first <= 3 and 0 < b['seconds'] - a['seconds'] <= 1.500001
                  and not any(s['cut'] for s in samples[first + 1:last + 1])
                  and b['reason'] == ('matched' if last == first + 1 else 'return'), 'track_transition')
    check(not groups, 'missing_track')


def check_events(sequence, windows, endpoints, alerts, gaps):
    points, samples = sequence['points'], sequence['samples']
    seen, uncovered, window_groups = [], [], set()
    for i, event in enumerate(sequence['events']):
        indices, steps, kind = event['members'], event['steps'], event['kind']
        check(event['id'] == i and steps == sorted(set(steps)) and steps, 'event_steps')
        check(0 <= event['start'] <= samples[steps[0]]['seconds'] <= samples[steps[-1]]['seconds']
              <= event['end'] <= sequence['duration'], 'playback_bounds')
        if kind == 'gap':
            check(not indices and event['detail'] == -1 and event['track'] == 0
                  and event['frame'] == samples[steps[0]]['frame']
                  and all(samples[j]['gap'] == i for j in steps), 'gap_target')
            uncovered.extend(steps)
            continue
        seen.extend(indices)
        check(steps == [points[j]['sample'] for j in indices]
              and all(points[j]['track'] == event['track'] and points[j]['event'] == i
                      for j in indices), 'event_members')
        peak = max(indices, key=lambda j: points[j]['score'])
        check(event['detail'] == peak and event['frame'] == points[peak]['frame']
              and event['peak'] == points[peak]['score'], 'event_target')
        if kind == 'window':
            number = event['window']
            key = number, event['track']
            check(key not in window_groups and all(endpoints.get(j) == number for j in indices)
                  and event['start'] == windows[number]['start_seconds']
                  and event['end'] == windows[number]['end_seconds'], 'window_target')
            window_groups.add(key)
        else:
            check(kind == 'alert' and all(j in alerts and j not in endpoints for j in indices)
                  and steps == list(range(steps[0], steps[-1] + 1)), 'alert_target')
    check(sorted(seen) == sorted(alerts.union(endpoints)) and sorted(uncovered) == gaps, 'event_coverage')
    check(all(p['event'] == -1 for p in points if not (p['alert'] or p['evidence'])), 'spectator_event')


def check_sequence(result, frames, threshold):
    from faceguard.detection import detail_records
    from faceguard.video_sequence import build_sequence

    original = json.dumps(result, sort_keys=True)
    details = detail_records(result)
    sequence = build_sequence(result)
    points, samples = sequence['points'], sequence['samples']
    rows = result['observations']
    windows = result['review_windows']
    faces = [(r['frame_index'], f) for r in rows for f in r['faces']]
    endpoints, partners = evidence(result, faces)
    alerts = {i for i, (_, f) in enumerate(faces) if f['score'] >= threshold}
    check(sequence == build_sequence(result) and json.dumps(result, sort_keys=True) == original,
          'sequence_non_destructive')
    check(len(faces) == len(points) == len(details) == result['faces']
          and result['raw_frame_alert'] == bool(alerts) and sequence['alerts'] == len(alerts)
          and sequence['windows'] == len(windows) and sequence['unresolved'] == 0, 'face_totals')
    check(len(rows) == len(samples) == result['sampled_frames'] and sequence['timed']
          and sequence['sceneKnown'] and rows[0]['scene_cut'] is False
          and result['face_frames'] == sum(bool(r['faces']) for r in rows)
          and result['no_face_frames'] == len(rows) - result['face_frames']
          and result['unanalysed_faces'] == sum(r['unanalysed_faces'] for r in rows)
          and sequence['cuts'] == sum(r['scene_cut'] for r in rows)
          and sequence['multi'] == sum(len(r['faces']) > 1 for r in rows), 'sample_totals')
    indices = [r['frame_index'] for r in rows]
    check(indices == sorted(set(indices)) and 0 == indices[0] <= indices[-1] == frames - 1
          and result['coarse_frames'] == sum(r['phase'] == 'coverage' for r in rows)
          and result['refined_frames'] == sum(r['phase'] == 'refinement' for r in rows), 'sampling')
    detail, gaps, spectators = 0, [], 0
    for j, (sample, row) in enumerate(zip(samples, rows)):
        frame = row['frame_index']
        count = len(row['faces'])
        members = list(range(detail, detail + count))
        check(sample['index'] == j and sample['frame'] == frame and sample['phase'] == row['phase']
              and sample['seconds'] == row['seconds'] == frame / result['fps']
              and sample['cut'] is row['scene_cut'] and sample['members'] == members
              and sample['first'] == detail and sample['count'] == count
              and sample['skipped'] == row['unanalysed_faces'] == row['detected_faces'] - count
              and len({f['track_id'] for f in row['faces']}) == count, 'sample_reference')
        if not count or sample['skipped']:
            gaps.append(j)
        if alerts.intersection(members):
            spectators += len(set(members).difference(alerts))
        for number, face in enumerate(row['faces'], 1):
            point, record = points[detail], details[detail]
            alert = detail in alerts
            check(point['detail'] == detail and point['sample'] == j and point['frame'] == record['frame_index'] == frame
                  and point['number'] == record['face_id'] == face['face_id'] == number
                  and point['score'] == record['score'] == face['score']
                  and point['threshold'] == record['threshold'] == face['threshold'] == threshold
                  and record['bbox'] == face['bbox'] and record['track_id'] == face['track_id']
                  and point['alert'] == record['attention'] == alert
                  and point['evidence'] == (detail in endpoints)
                  and point.get('pair') == partners.get(detail)
                  and point['window'] == endpoints.get(detail, -1), 'face_reference')
            detail += 1
    check_tracks(sequence)
    check_events(sequence, windows, endpoints, alerts, gaps)
    kinds = Counter(e['kind'] for e in sequence['events'])
    return dict(samples=len(rows), faces=len(faces), multiple=sequence['multi'], cuts=sequence['cuts'],
                tracks=len(sequence['tracks']), returns=sum(p['reason'] == 'return' for p in points),
                windows=len(windows), evidence=len(endpoints), alerts=len(alerts), spectators=spectators,
                window_events=kinds['window'], alert_events=kinds['alert'], gap_events=kinds['gap'])


def verify_row(row, repeat):
    models = manifest()
    policy = load(checked_resource('video_policy.json'))
    model = models['models']['manipulation.pt']
    path, sample = row['path'], row['sample_id']
    result = load(raw_path(row))
    check(digest(path) == row['sha256'] and signature(path) == row['signature'] == result['source_signature']
          and Path(result['path']) == path and row['fps'] == result['fps']
          and result['duration_seconds'] == row['frames'] / row['fps'], 'input_version')
    check(result['model_sha256'] == models['files']['manipulation.pt']['sha256']
          and result['inference_device'] == 'cpu' and result['review_policy'] == policy
          and result['legacy_baseline']['threshold'] == model['video_threshold'], 'model_metadata')
    metrics = check_sequence(result, row['frames'], model['frame_threshold'])
    previous = ROOT / 'outputs/field-20261227/raw' / (sample + '.json')
    if previous.is_file():
        saved = load(previous)
        past = saved['result']
        old_rows = [{k: v for k, v in s.items() if k != 'scene_cut'} for s in result['observations']]
        check(saved['sha256'] == row['sha256'] and past['observations'] == old_rows
              and all(past[k] == result[k] for k in ('temporal_review', 'review_windows',
                                                    'legacy_baseline', 'model_sha256')), 'prior_readings')
        metrics['prior_match'] = 1
    if repeat:
        repeat_path = raw_path(row, repeat=True)
        if repeat_path.exists():
            second = load(repeat_path)
            check(second.pop('detected_at_beijing') != result['detected_at_beijing']
                  and second == {k: v for k, v in result.items() if k != 'detected_at_beijing'}, 'rerun')
            metrics['repeat_match'] = 1
    return metrics


def verify(rows, single_pass):
    stats, checks = Counter(), []
    for index, row in enumerate(rows):
        metrics = verify_row(row, index < 2 and not single_pass)
        stats.update(metrics)
        checks.append(dict(sample=row['sample_id'], label=row['label'], stratum=row['stratum'],
                           raw_sha256=digest(raw_path(row)), **metrics))
    summary = dict(videos=len(rows), groups=len({r['group'] for r in rows}),
                   labels=Counter(r['label'] for r in rows), totals=stats,
                   strata=Counter(r['stratum'] for r in rows))
    write(OUTPUT / ('summary.json' if len(rows) == len(ORDER) else f'first-{len(rows)}.json'),
          dict(summary=summary, videos=checks))
    print(json.dumps(summary, ensure_ascii=True))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--first', type=int, default=len(ORDER), choices=range(1, len(ORDER) + 1))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--verify-only', action='store_true')
    mode.add_argument('--infer-only', action='store_true')
    parser.add_argument('--resume', action='store_true', help='Reuse only previously checked local results')
    parser.add_argument('--single-pass', action='store_true', help='Skip the extra two repeat runs')
    args = parser.parse_args()
    os.environ['OMP_NUM_THREADS'] = '2'
    os.environ['MKL_NUM_THREADS'] = '2'
    rows = sources()[:args.first]
    if not args.verify_only:
        run_workers(rows, args.resume, args.single_pass)
    if not args.infer_only:
        verify(rows, args.single_pass)


if __name__ == '__main__':
    main()
