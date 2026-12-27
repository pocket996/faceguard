"""One-to-one location audit and reference-directed rechecks on temporary data."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import field_location as audit
from import_field_cases import _prepare_note
from faceguard.detection import detail_records


class LocationAuditTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'fixture.jpg'
        Image.new('RGB', (120, 100), 'gray').save(self.path)
        self.row = dict(boxes=[[10, 10, 20, 20]], ignore_boxes=[], path=str(self.path),
                        source='fixture', scene='多人小脸', group='family')

    def result(self, *boxes):
        stat = self.path.stat()
        result = dict(media_type='image', task='photo_dual', results={},
                      source_signature=dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns))
        for task in ('generation', 'manipulation'):
            # The larger model crop is deliberately unrelated to the detection box.
            faces = [dict(face_id=i, detected_bbox=box, bbox=[0, 0, 90, 90], threshold=.5,
                          score=.25, decision='no_' + task + '_detected') for i, box in enumerate(boxes, 1)]
            result['results'][task] = dict(face_results=faces)
        return result

    def test_cardinality_wins_over_one_high_overlap(self):
        matrix = np.array([[.99, .51], [.50, .1]])
        self.assertEqual(audit._match(matrix, [0, 1], [0, 1], .5), {0: 1, 1: 0})

    def test_exact_threshold_is_a_hit_and_dual_tasks_count_once(self):
        result = self.result([10, 10, 10, 20])
        before = deepcopy(result)
        with patch.object(audit, 'recheck') as recheck:
            metrics, notes = audit.audit_boxes(self.row, result)
        recheck.assert_not_called()
        self.assertEqual((metrics['detected'], metrics['matched'], metrics['unmatched']), (1, 1, 0))
        self.assertEqual(metrics['details'][0]['iou'], .5)
        self.assertEqual(result, before)
        self.assertFalse(notes)

    def test_shifted_and_missing_have_separate_notes_and_rechecks_do_not_change_hits(self):
        self.row['boxes'].append([60, 10, 20, 20])
        result = self.result([18, 10, 20, 20])
        returns = [dict(faces=[dict(detected_bbox=[10, 10, 20, 20])], input_size=[90, 90], elapsed_ms=7),
                   dict(faces=[], input_size=[90, 90], elapsed_ms=5)]
        with patch.object(audit, 'recheck', side_effect=returns):
            metrics, notes = audit.audit_boxes(self.row, result)
        self.assertEqual((metrics['matched'], metrics['shifted'], metrics['missed']), (0, 1, 1))
        self.assertEqual((metrics['rechecked'], metrics['recheck_hits'], metrics['recheck_missed_hits']), (2, 1, 0))
        self.assertEqual(metrics['details'][0]['elapsed_ms'], 7)
        self.assertEqual(metrics['details'][0]['recheck_iou'], 1.)
        self.assertEqual(notes[0]['detail'], 0)
        self.assertEqual(notes[1]['detail'], -1)
        self.assertEqual(notes[1]['rect'], dict(x=.5, y=.1, w=20/120, h=.2))
        self.assertEqual([n['case']['issue'] for n in notes], ['shifted_box', 'missed_face'])
        json.dumps([metrics, notes], allow_nan=False)
        for i, note in enumerate(notes):
            self.assertEqual(note['status'], 'pending')
            self.assertEqual(note['case']['scene'], '实测1227 · 定位 · 多人小脸')
            self.assertFalse(note['case']['allowEval'] or note['case']['allowTrain'])
            _prepare_note(note, 'fixture', i, '2026-12-27T00:00:00+08:00', result, detail_records(result))

    def test_duplicate_and_unlabelled_predictions_are_uncertain_and_ignored_boxes_excluded(self):
        self.row['ignore_boxes'] = [[60, 60, 20, 20]]
        result = self.result([10, 10, 20, 20], [11, 11, 20, 20], [60, 60, 20, 20], [90, 10, 10, 10])
        metrics, notes = audit.audit_boxes(self.row, result)
        self.assertEqual((metrics['matched'], metrics['ignored'], metrics['extra']), (1, 1, 2))
        self.assertEqual([n['detail'] for n in notes], [1, 3])
        self.assertTrue(all(n['opinion'] == '不确定' and n['case']['issue'] == 'uncertain' for n in notes))
        self.row['boxes'] = []
        metrics, notes = audit.audit_boxes(self.row, result)
        self.assertEqual((metrics['annotated'], metrics['extra'], len(notes)), (0, 3, 3))

    def test_failed_recheck_is_distinct_from_a_negative_result(self):
        with patch.object(audit, 'recheck', side_effect=ValueError('too small')):
            metrics, notes = audit.audit_boxes(self.row, self.result())
        self.assertEqual((metrics['rechecked'], metrics['recheck_failed'], metrics['missed']), (0, 1, 1))
        self.assertIsNone(metrics['details'][0]['recheck_hit'])
        self.assertIn('未完成', notes[0]['reason'])

    def test_exif_axes_and_changed_source(self):
        exif = Image.Exif()
        exif[274] = 6
        Image.new('RGB', (120, 100)).save(self.path, exif=exif)
        result = self.result([70, 10, 20, 20])
        metrics, _ = audit.audit_boxes(self.row, result)
        self.assertEqual(metrics['details'][0]['iou'], 1.)
        self.path.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, '版本'):
            audit.audit_boxes(self.row, result)
