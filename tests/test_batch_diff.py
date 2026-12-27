"""Only synthetic, saved detection records. There is no underlying media."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QObject, Signal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.history import HistoryStore
from faceguard.library import LibrarySession, compare_batches


def face(number, x, alert, task='generation', threshold=.65):
    return dict(face_id=number, detected_bbox=[x, 12, 70, 95], bbox=[0, 0, 500, 500],
                threshold=threshold, score=.79 if alert else .43,
                decision='suspected_' + task if alert else 'no_' + task + '_detected')


def branch(*faces, model='a'):
    return dict(face_results=list(faces), model_sha256=model * 64,
                decision='multiple_face_results' if faces else 'no_face')


def photo(*faces, model='a'):
    return dict(media_type='image', faces=len(faces),
                results={'generation': branch(*faces, model=model)})


def sample(frame, *faces, skipped=0):
    return dict(frame_index=frame, faces=list(faces), unanalysed_faces=skipped)


def video(*samples):
    return dict(media_type='video', observations=list(samples), sampled_frames=len(samples),
                legacy_baseline=dict(score=.92, threshold=.8, decision='suspected_manipulation'),
                temporal_review=dict(score=.98, threshold=.87, decision='review_alerts'))


def saved(name, result):
    payload = dict(source_signature=dict(size=4, mtime_ns=2**60 + 1), **result)
    return dict(batch_id=name, batch_status='completed', batch_no=1, reviews=[],
                file_name='sample.jpg', file_path='never-open/private/sample.jpg',
                batch_time='2026-12-22T17:00:00+08:00', kind=result['media_type'],
                result_json=json.dumps(payload))


def diff(a, b):
    return compare_batches(saved('a', a), saved('b', b))['diff']


class DiffTests(unittest.TestCase):
    def test_path_media_and_full_precision_version_gate(self):
        a = saved('a', photo())
        for change in ('path', 'blank', 'media', 'signature', 'missing', 'bool'):
            with self.subTest(change=change):
                left, right = deepcopy(a), saved('b', photo())
                data = json.loads(right['result_json'])
                if change == 'path':
                    right['file_path'] = 'other/private/sample.jpg'
                elif change == 'blank':
                    left['file_path'] = right['file_path'] = ''
                elif change == 'media':
                    right['kind'] = 'video'
                elif change == 'signature':
                    data['source_signature']['mtime_ns'] += 1
                elif change == 'missing':
                    del data['source_signature']
                else:
                    data['source_signature']['size'] = True
                right['result_json'] = json.dumps(data)
                with patch.object(Path, 'stat', side_effect=AssertionError('original access')):
                    result = compare_batches(left, right)
                self.assertFalse(result['diff']['available'])
                self.assertTrue(result['diff']['reason'])
                self.assertEqual(result['diff']['rows'], [])
                self.assertEqual(len(result['sides']), 2)
                self.assertNotIn('private', str(result))

    def test_two_heads_swapped_numbers_and_different_models(self):
        a = photo(face(1, 0, False), face(2, 200, True))
        b = photo(face(1, 200, False), face(2, 2, True, threshold=.76), model='b')
        a['results']['manipulation'] = branch(face(1, 0, True, 'manipulation'), face(2, 200, False, 'manipulation'))
        b['results']['manipulation'] = branch(face(1, 200, False, 'manipulation'), face(2, 2, True, 'manipulation'))
        b['results']['generation']['face_results'][1]['quality'] = {'issues': ['人脸偏小']}
        left, right = saved('a', a), saved('b', b)
        right['file_path'] = 'never-open/private/old/../sample.jpg'
        result = compare_batches(left, right)
        self.assertIn('模型版本不同', result['model'])
        report = result['diff']
        self.assertTrue(report['available'])
        self.assertEqual({item['key']: item['value'] for item in report['metrics']},
                         dict(added=1, removed=1, location=0, sampling=0, stable=2, unknown=0))
        self.assertEqual([(r['left'], r['right'], r['kind']) for r in report['rows']],
                         [(0, 1, 'added'), (1, 0, 'removed'), (0, 1, 'stable'), (1, 0, 'stable')])
        row = report['rows'][0]
        self.assertEqual(row['task'], '整脸生成')
        self.assertEqual((row['before'], row['after']), ('未提示 0.4300', '需复核 0.7900'))
        for text in ('0.6500', '0.7600', '人脸偏小'):
            self.assertIn(text, row['detail'])
        self.assertNotIn('0.3600', str(report))

    def test_decision_is_not_reconstructed_from_rounded_score(self):
        a = face(1, 0, False)
        b = face(1, 0, True)
        a['score'] = .64999999
        b['score'] = .65000001
        row, = diff(photo(a), photo(b))['rows']
        self.assertEqual(row['kind'], 'added')
        self.assertTrue(all('0.6500' in row[k] for k in ('before', 'after')))
        b['decision'] = 'legacy_unavailable'
        self.assertEqual(diff(photo(a), photo(b))['rows'][0]['kind'], 'unknown')

    def test_unmatched_positions_and_empty_photos_never_change_alert_counts(self):
        a, b = photo(face(1, 0, True)), photo(face(1, 200, False))
        self.assertEqual([(r['kind'], r['left'], r['right']) for r in diff(a, b)['rows']],
                         [('location', 0, -1), ('location', -1, 0)])
        self.assertEqual(diff(a, photo())['rows'][0]['kind'], 'location')
        self.assertEqual(diff(photo(), photo())['rows'][0]['kind'], 'stable')
        self.assertEqual(diff(a, dict(photo(), unanalysed_faces=1))['rows'][0]['kind'], 'unknown')

    def test_ambiguous_missing_and_inconsistent_detector_boxes_do_not_match(self):
        a = photo(face(1, 0, False))
        no_box = face(1, 0, True)
        del no_box['detected_bbox']
        mixed = photo(face(1, 0, True))
        mixed['results']['manipulation'] = branch(face(1, 220, True, 'manipulation'))
        for b in (photo(no_box), photo(face(1, 0, True), face(2, 3, False)),
                  photo(face(1, 28, True)), mixed):
            with self.subTest(b=b):
                for rows in (diff(a, b)['rows'], diff(b, a)['rows']):
                    self.assertTrue(rows)
                    for row in rows:
                        self.assertEqual(row['kind'], 'unknown')
                        self.assertIn(-1, (row['left'], row['right']))

    def test_missing_task_is_not_a_clear_verdict(self):
        a = photo(face(1, 0, False))
        b = deepcopy(a)
        b['results']['manipulation'] = branch(face(1, 0, True, 'manipulation'))
        rows = diff(a, b)['rows']
        self.assertEqual([(row['kind'], row['task']) for row in rows],
                         [('unknown', '面部篡改'), ('stable', '整脸生成')])
        self.assertEqual(rows[0]['before'], '无判分')

    def test_video_aligns_by_exact_frame_then_box_without_whole_clip_scores(self):
        first = face(1, 0, False, 'manipulation')
        second = face(2, 210, True, 'manipulation')
        revised = face(9, 0, True, 'manipulation')
        a = video(sample(40, first, second), sample(7), sample(5, first, second), sample(80))
        b = video(sample(7), sample(40, second, revised), sample(80, second), sample(41))
        report = diff(a, b)
        self.assertIn('共同采样 3 帧', report['summary'])
        self.assertEqual([(r['kind'], r['left'], r['right']) for r in report['rows']],
                         [('added', 3, 2), ('location', -1, 4), ('sampling', 0, -1),
                          ('sampling', -1, 3), ('stable', 2, 0), ('stable', 4, 1)])
        self.assertNotIn('0.9200', str(report))
        self.assertNotIn('0.9800', str(report))
        self.assertEqual(report['rows'][0]['task'], '单脸篡改')

    def test_video_skipped_and_legacy_do_not_fabricate_coverage(self):
        first = face(1, 0, False, 'manipulation')
        second = face(2, 210, True, 'manipulation')
        a = video(sample(0, first, skipped=1), sample(8, skipped=1))
        b = video(sample(0, first, second), sample(8))
        self.assertEqual({r['kind'] for r in diff(a, b)['rows']}, {'unknown', 'stable'})
        for old in (video(), video({'faces': [first]}), video(sample(1), sample(1)),
                    dict(video(sample(1)), sampled_frames=2)):
            self.assertFalse(diff(old, b)['available'])
        legacy = compare_batches(saved('a', video({'faces': [first]})), saved('b', b))
        self.assertIn('0.9200', legacy['sides'][0]['conclusions'][0]['text'])
        self.assertIn('没有采样记录', legacy['sides'][0]['points'][0]['label'])
        self.assertFalse(diff(dict(media_type='image', faces=1, score=.8), photo())['available'])

    def test_photo_counts_validate_each_head_without_summing_heads(self):
        first, second = face(1, 0, False), face(2, 200, True)
        full = photo(first, second)
        one = dict(photo(first), faces=2, detected_faces=2)
        self.assertFalse(diff(one, full)['available'])
        partial = dict(photo(first), detected_faces=2, unanalysed_faces=1)
        self.assertEqual({r['kind'] for r in diff(partial, full)['rows']}, {'stable', 'unknown'})
        valid = dict(photo(first), detected_faces=1, unanalysed_faces=0)
        valid['results']['manipulation'] = dict(branch(face(1, 0, True, 'manipulation')),
                                                faces=1, detected_faces=1, unanalysed_faces=0)
        self.assertEqual([r['kind'] for r in diff(valid, valid)['rows']], ['stable', 'stable'])
        invalid = deepcopy(valid)
        invalid['results']['manipulation']['faces'] = 2
        self.assertFalse(diff(invalid, valid)['available'])

    def test_video_counts_distinguish_classified_frames_from_skipped_detections(self):
        face_a = face(1, 0, False, 'manipulation')
        face_b = face(2, 190, True, 'manipulation')
        empty = video(sample(0))
        for counts in (dict(faces=1), dict(face_frames=1), dict(no_face_frames=0),
                       dict(unanalysed_faces=1), dict(detected_faces=1)):
            with self.subTest(counts=counts):
                old = dict(empty, **counts)
                self.assertFalse(diff(old, empty)['available'])
                self.assertFalse(diff(old, video(sample(0, face_a)))['available'])
                side = compare_batches(saved('a', old), saved('b', empty))['sides'][0]
                self.assertIn('不一致', side['coverage'])
                self.assertNotIn('未找到人脸', side['points'][0]['label'])
        valid = dict(video(sample(0, skipped=2), sample(5, face_a, face_b)),
                     faces=2, face_frames=1, no_face_frames=1, unanalysed_faces=2)
        self.assertEqual([r['kind'] for r in diff(valid, valid)['rows']], ['unknown', 'stable', 'stable'])
        invalid = deepcopy(valid)
        invalid['observations'][1]['detected_faces'] = 1
        self.assertFalse(diff(invalid, valid)['available'])

    def test_old_crops_and_missing_readings_keep_other_details_and_overview(self):
        first, second = face(1, 0, False, 'manipulation'), face(2, 200, True, 'manipulation')
        current = video(sample(0, first, second))
        no_crop = dict(first)
        del no_crop['bbox']
        self.assertEqual(diff(video(sample(0, no_crop, second)), current)['rows'][0]['kind'], 'stable')
        missing_threshold = dict(first)
        del missing_threshold['threshold']
        for old in (dict(first, score=None), missing_threshold):
            result = compare_batches(saved('a', video(sample(0, old, second))), saved('b', current))
            self.assertEqual([r['kind'] for r in result['diff']['rows']], ['unknown', 'stable'])
            self.assertIn('0.9200', result['sides'][0]['conclusions'][0]['text'])
            self.assertEqual(result['sides'][0]['points'][0]['scores'][0]['reading'], '')
            self.assertNotIn('nan', json.dumps(result, allow_nan=False).lower())
        old = photo(dict(face(1, 0, True), score=None))
        self.assertEqual(diff(old, photo(face(1, 0, False)))['rows'][0]['kind'], 'unknown')

    def test_legacy_whole_video_score_and_unknown_face_coverage(self):
        old = dict(media_type='video', decision='suspected_manipulation', score=.98,
                   threshold=.5, sampled_frames=12)
        result = compare_batches(saved('a', old), saved('b', video(sample(0))))
        a, b = result['sides']
        self.assertEqual(a['coverage'], '采样 12 帧，含脸帧数未记录')
        self.assertIn('0.9800', a['conclusions'][0]['text'])
        self.assertIn('0.5000', a['conclusions'][0]['text'])
        self.assertEqual(b['coverage'], '采样 1 帧，0 帧有人脸')
        self.assertFalse(result['diff']['available'])

    def test_only_conflicting_known_fps_disables_frame_match(self):
        current = dict(video(sample(120)), fps=29.97002997)
        for fps in (None, 0, 29.97):
            self.assertTrue(diff(current, dict(current, fps=fps))['available'])
        for fps in (30, 25):
            result = diff(current, dict(current, fps=fps))
            self.assertFalse(result['available'])
            self.assertIn('帧率', result['reason'])

    def test_swap_emits_one_nonempty_comparison_and_reverses_direction(self):
        class App(QObject):
            historyChanged = Signal()

        with tempfile.TemporaryDirectory() as tmp:
            app = App()
            store = app.history = HistoryStore(Path(tmp) / 'history.db')
            record = store.add(Path(tmp) / 'absent.jpg', 'image', 'JPG')
            batches = [store.set_result(record, dict(photo(face(1, 0, flag)),
                                       source_signature=dict(size=2, mtime_ns=7)), new_batch=True)
                       for flag in (False, True)]
            library = LibrarySession(app)
            self.assertFalse(library.swapComparison())
            for batch in batches:
                self.assertTrue(library.toggleBatch(record, batch))
            self.assertTrue(library.compare())
            self.assertEqual(library.comparison['diff']['rows'][0]['kind'], 'added')
            events = []
            library.comparisonChanged.connect(lambda: events.append(library.comparison))
            self.assertTrue(library.swapComparison())
            self.assertEqual(library.selected, batches[::-1])
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]['diff']['rows'][0]['kind'], 'removed')
            store.delete(record)
            self.assertFalse(library.swapComparison())
            self.assertEqual(events[-1], {})


if __name__ == '__main__':
    unittest.main()
