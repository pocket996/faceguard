"""Local temporary photos, scripted model outputs, no training or external data."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard import regression_engine as engine


def profiles(a, b):
    return [dict(id=name, label=name, threshold=t, sha256=name * 64, device='cpu', yunet_sha256='c' * 64)
            for name, t in ((a, .5), (b, .7))]


def prediction(side, *locations):
    cutoff = .5 if side == 'a' else .7
    faces = [dict(face_id=i + 1, detected_bbox=[x, 4, 20, 25], bbox=[x, 3, x + 25, 30],
                  score=score, threshold=cutoff,
                  decision='suspected_generation' if score >= cutoff else 'no_generation_detected')
             for i, (x, score) in enumerate(locations)]
    return dict(face_results=faces, model_sha256=side * 64, faces=len(faces),
                detected_faces=len(faces), unanalysed_faces=0,
                decision='multiple_face_results' if faces else 'no_face')


class RegressionEngineTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.a, self.b = Mock(), Mock()
        self.a.predict.return_value = prediction('a', (4, .2))
        self.b.predict.return_value = prediction('b', (4, .8))
        self.enterContext(patch.object(engine, '_profiles', side_effect=profiles))
        self.loader = self.enterContext(patch.object(engine, '_load_model',
                                                   side_effect=lambda p: self.a if p['id'] == 'a' else self.b))

    def item(self, index=1, label='unknown', *, digest=''):
        path = self.root / f'私密名称_{index}.png'
        Image.new('RGB', (100, 80), (index, 20, 10)).save(path)
        return dict(path=str(path), sha256=digest, label=label)

    def test_counts_use_class_specific_denominators_and_original_thresholds(self):
        scores = [(.2, .7), (.6, .9), (.4, .6), (.5, .1), (.0, .8), (.9, .9), (.4, .1)]
        labels = ['real'] * 3 + ['fake'] * 2 + ['unknown'] * 2
        items = [self.item(i, label) for i, label in enumerate(labels)]
        self.a.predict.side_effect = [prediction('a', (4, a)) for a, _ in scores]
        self.b.predict.side_effect = [prediction('b', (4, b)) for _, b in scores]
        report = engine.run_regression(items, 'a', 'b')
        self.assertEqual(report['summary'], dict(
            paired=7, labelled=5, real=3, fake=2, unknown=2, conflict=0,
            added=2, removed=1, both=2, neither=2, new_fp=1, new_fn=1,
            left=dict(tp=1, tn=2, fp=1, fn=1, alerts=3),
            right=dict(tp=1, tn=1, fp=2, fn=1, alerts=4)))
        self.assertTrue(report['rows'][0]['right']['alert'])
        self.assertTrue(report['rows'][3]['left']['alert'])
        self.assertNotIn('私密名称', json.dumps(report, ensure_ascii=False, allow_nan=False))
        self.assertTrue(all(call.kwargs['task'] == 'generation' for call in self.a.predict.call_args_list))

    def test_multiple_faces_match_by_both_boxes_and_any_face_can_alert(self):
        self.a.predict.return_value = prediction('a', (3, .2), (56, .79))
        self.b.predict.return_value = prediction('b', (56, .3), (3, .1))
        report = engine.run_regression([self.item(label='fake')], 'a', 'b')
        row, = report['rows']
        self.assertEqual(row['left'], dict(score=.79, alert=True, faces=2))
        self.assertEqual(row['right'], dict(score=.3, alert=False, faces=2))
        self.assertEqual(report['summary']['new_fn'], 1)

    def test_missing_face_extra_detections_changed_boxes_and_threshold_not_paired(self):
        reference = prediction('b', (4, .8))
        self.b.predict.side_effect = [
            prediction('b'), prediction('b', (5, .8)),
            dict(reference, unanalysed_faces=1, detected_faces=2),
            dict(reference, model_sha256='f' * 64),
            *(dict(reference, face_results=[dict(reference['face_results'][0], **change)])
              for change in (dict(score=None), dict(bbox=[5, 3, 29, 30]), dict(threshold=.3),
                             dict(decision='no_generation_detected'), dict(detected_bbox=None)))]
        report = engine.run_regression([self.item(i) for i in range(9)], 'a', 'b')
        self.assertEqual({r['status'] for r in report['rows']}, {'unaligned'})
        self.assertTrue(all(r['left'] is None and r['right'] is None for r in report['rows']))
        self.assertEqual(report['summary']['paired'], 0)

    def test_conflicting_labels_exclude_both_sides_and_relabel_recomputes(self):
        original = self.item(label='real')
        copy = self.root / '副本.png'
        copy.write_bytes(Path(original['path']).read_bytes())
        second = dict(original, path=str(copy))
        updates = []
        report = engine.run_regression([original, second, dict(second, label='fake')],
                                       'a', 'b', progress=updates.append)
        self.assertEqual([r['status'] for r in updates], ['paired', 'duplicate', 'conflict'])
        self.assertEqual(updates, report['rows'])
        self.assertEqual(self.a.predict.call_count, 1)
        self.assertEqual(report['summary']['conflict'], 1)
        self.assertEqual(report['summary']['unknown'], 1)
        self.assertEqual(report['summary']['new_fp'], 0)
        self.assertEqual(report['summary']['labelled'], 0)
        updates[-1]['label'] = 'unknown'
        recalculated = engine.summarize(updates)
        self.assertEqual(recalculated['new_fp'], 1)
        self.assertEqual(recalculated['conflict'], 0)
        self.assertEqual(report['rows'][-1]['label'], 'fake')
        updates[0]['label'] = 'unknown'
        self.assertEqual(engine.summarize(updates)['labelled'], 0)

    def test_verified_photo_failure_is_never_retried_under_another_label(self):
        first = self.item(label='real')
        self.b.predict.side_effect = [RuntimeError('temporary inference error'), prediction('b', (4, .8))]
        rows = [first, dict(first), dict(first, label='fake'), dict(first, label='fake')]
        updates = []
        report = engine.run_regression(rows, 'a', 'b', progress=updates.append)
        self.assertEqual([r['status'] for r in updates], ['error', 'duplicate', 'conflict', 'conflict'])
        self.assertEqual(self.a.predict.call_count, 1)
        self.assertEqual(self.b.predict.call_count, 1)
        self.assertEqual(report['summary']['conflict'], 1)
        self.assertEqual(report['summary']['paired'], 0)
        self.assertEqual(report['summary']['labelled'], 0)
        self.assertEqual(report['summary']['new_fp'], 0)
        self.assertEqual(report['summary']['new_fn'], 0)
        self.assertTrue(all(r['left'] is None and r['right'] is None for r in updates))

    def test_unverified_failure_does_not_claim_the_expected_hash(self):
        valid = self.item(label='real')
        digest = sha256(Path(valid['path']).read_bytes()).hexdigest()
        unreadable = dict(path='relative.jpg', sha256=digest, label='fake')
        report = engine.run_regression([unreadable, valid], 'a', 'b')
        self.assertEqual([r['status'] for r in report['rows']], ['error', 'paired'])
        self.assertEqual(report['summary']['conflict'], 0)
        self.assertEqual(report['summary']['real'], 1)
        self.assertEqual(report['summary']['new_fp'], 1)

    def test_same_size_and_time_replacement_during_inference_is_detected(self):
        item = self.item(label='real')
        path = Path(item['path'])
        initial = path.read_bytes()
        item['sha256'] = sha256(initial).hexdigest()

        def replace(path, **kwargs):
            before = path.stat()
            path.write_bytes(initial[:-1] + bytes([initial[-1] ^ 1]))
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            return prediction('a', (4, .2))

        self.a.predict.side_effect = replace
        before = deepcopy(item)
        report = engine.run_regression([item, item], 'a', 'b')
        self.assertEqual([r['status'] for r in report['rows']], ['changed', 'changed'])
        self.assertTrue(all(r['sha256'] == item['sha256'] for r in report['rows']))
        self.assertEqual(item, before)
        self.b.predict.assert_not_called()

    def test_missing_invalid_changed_no_face_and_inference_failure_stay_separate(self):
        missing = self.item(1, digest='1' * 64)
        Path(missing['path']).unlink()
        invalid = self.item(2)
        Path(invalid['path']).write_bytes(b'invalid')
        changed = self.item(3, digest='3' * 64)
        self.a.predict.side_effect = [prediction('a'), RuntimeError('私密名称'), prediction('a', (4, .2))]
        self.b.predict.side_effect = [prediction('b'), prediction('b', (4, .7))]
        report = engine.run_regression([missing, invalid, changed, self.item(4), self.item(5), self.item(6)],
                                       'a', 'b')
        self.assertEqual([r['status'] for r in report['rows']],
                         ['missing', 'error', 'changed', 'no_face', 'error', 'paired'])
        self.assertEqual(report['rows'][0]['sha256'], missing['sha256'])
        self.assertEqual(report['rows'][2]['sha256'], changed['sha256'])
        self.assertEqual(report['summary']['paired'], 1)
        self.assertNotIn('私密名称', str(report))

    def test_cancel_between_models_returns_only_previous_complete_rows(self):
        stop = []

        def predict(path, *, task, progress):
            if self.a.predict.call_count == 2:
                stop.append(True)
                progress('inference', 0, 1)
            return prediction('a', (4, .2))

        self.a.predict.side_effect = predict
        updates = []
        report = engine.run_regression([self.item(i) for i in range(3)], 'a', 'b',
                                       cancelled=lambda: bool(stop), progress=updates.append)
        self.assertTrue(report['cancelled'])
        self.assertEqual(report['total'], 3)
        self.assertEqual(updates, report['rows'])
        self.assertEqual([r['index'] for r in updates], [0])
        self.assertEqual(self.b.predict.call_count, 1)
        self.assertEqual(report['summary']['paired'], 1)

    def test_pre_cancel_skips_model_load_and_invalid_configuration_fails_safely(self):
        item = self.item()
        result = engine.run_regression([item], 'a', 'b', cancelled=lambda: True)
        self.assertTrue(result['cancelled'])
        self.assertEqual(result['rows'], [])
        self.loader.assert_not_called()
        with self.assertRaises(ValueError):
            engine.run_regression([], 'a', 'b')
        with self.assertRaises(ValueError):
            engine.run_regression([item], 'a', 'a')
        for fields in (dict(sha256='invalid'), dict(label='guessed')):
            with self.assertRaises(ValueError):
                engine.run_regression([dict(item, **fields)], 'a', 'b')
        self.loader.side_effect = [self.a, RuntimeError('私密名称')]
        with self.assertRaisesRegex(ValueError, '模型校验或加载失败') as raised:
            engine.run_regression([item], 'a', 'b')
        self.assertNotIn('私密名称', str(raised.exception))
        self.a.predict.assert_not_called()

    def test_network_paths_are_rejected_before_io(self):
        item = dict(path='//server/share/photo.jpg', label='unknown', sha256='')
        with patch.object(Path, 'lstat') as lstat, patch.object(Path, 'open') as opened:
            report = engine.run_regression([item], 'a', 'b')
            lstat.assert_not_called()
            opened.assert_not_called()
        self.assertEqual(report['rows'][0]['status'], 'error')
        self.assertNotIn('server', str(report))


if __name__ == '__main__':
    unittest.main()
