"""Evidence navigation uses only recorded decisions, original coordinates and a temporary history."""
import base64
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import time
import unittest

import cv2
import numpy as np
from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.app import AppController
from faceguard.report_model import build_document, build_evidence, edition


def face(number, task='manipulation', alert=False):
    decision = 'suspected_' + task if alert else 'no_' + task + '_detected'
    return dict(face_id=number, decision=decision, score=.94 if alert else .34,
                threshold=.72, detected_bbox=[number * 16, 10, 24, 40], bbox=[0, 0, 60, 60],
                track_id=number, quality=dict(issues=['人脸偏小']))


def photo():
    return dict(media_type='image', faces=2, results={
        'generation': dict(decision='multiple_face_results',
                           face_results=[face(2, 'generation'), face(1, 'generation')]),
        'manipulation': dict(decision='multiple_face_results',
                             face_results=[face(1, alert=True), face(2)])})


def video():
    # Observation order and display order intentionally differ. Only track 2
    # participates in the adjacent-pair alert, even with two faces in one frame.
    return dict(media_type='video', task='face_manipulation', decision='video_results',
                fps=10, duration_seconds=1.2, sampled_frames=3, face_frames=2,
                legacy_baseline=dict(decision='no_manipulation_detected', score=.27, threshold=.51),
                temporal_review=dict(decision='review_alerts', score=.64, threshold=.6),
                review_windows=[dict(start_seconds=.3, end_seconds=.8, evidence_frames=[3, 8], track_ids=[2])],
                observations=[
                    dict(frame_index=8, seconds=.8, faces=[face(2, alert=True)]),
                    dict(frame_index=0, seconds=0., faces=[]),
                    dict(frame_index=3, seconds=.3, faces=[face(1), face(2)], unanalysed_faces=1)])


class EvidenceModelTests(unittest.TestCase):
    def test_distinct_details_share_one_position_and_do_not_leak_into_exports(self):
        result = photo()
        before = deepcopy(result)
        review = dict(id='private', title='核对意见', kind='feedback', frame=-1, detail=1,
                      status='pending', reason='附件不应携带该内容')
        doc, _ = build_document(result, notes=[review])
        snapshot = deepcopy(doc)
        first, second = build_evidence(result, doc)
        self.assertEqual([s['detail'] for s in first['scores']], [1, 2])
        self.assertEqual([s['tone'] for s in first['scores']], ['normal', 'alert'])
        self.assertEqual(first['detail'], 2)
        self.assertEqual(first['quality'], '人脸偏小')
        self.assertEqual(first['notes'][0]['noteId'], 'private')
        self.assertFalse(second['notes'])
        self.assertEqual(second['members'], [0, 3])
        self.assertEqual(doc, snapshot)
        self.assertEqual(result, before)
        self.assertNotIn('private', str(edition(doc)))

    def test_missing_task_geometry_quality_and_rounded_score(self):
        result = photo()
        result['results'].pop('generation')
        result['errors'] = dict(generation='not available')
        row = result['results']['manipulation']['face_results'][0]
        row.pop('quality')
        row.pop('detected_bbox')
        row.update(score=.7100001, threshold=.7100002)
        first = build_evidence(result, build_document(result)[0])[0]
        self.assertFalse(first['box'])
        self.assertFalse(first['quality'])
        missing, known = first['scores']
        self.assertEqual((missing['tone'], missing['detail'], missing['value']), ('muted', -1, -1))
        self.assertEqual(known['tone'], 'alert')  # Use the historical verdict, do not reclassify.
        self.assertEqual(known['reading'], '模型分 0.7100 / 阈值 0.7100')

    def test_video_separates_single_face_temporal_window_and_overall_result(self):
        result = video()
        points = build_evidence(result, build_document(result)[0])
        self.assertEqual([(p['frame'], p['detail']) for p in points],
                         [(0, -1), (3, 1), (3, 2), (3, -1), (8, 0)])
        self.assertEqual([p['tone'] for p in points], ['empty', 'normal', 'alert', 'skipped', 'alert'])
        self.assertTrue(points[2]['link'])
        self.assertEqual(points[2]['link'], points[4]['link'])
        self.assertFalse(points[1]['link'])
        self.assertEqual([r['tone'] for r in points[2]['scores']], ['normal', 'normal', 'alert'])
        self.assertTrue(all(r['detail'] == -1 for r in points[3]['scores']))
        self.assertNotEqual(points[3]['code'], points[2]['code'])

    def test_empty_photo_and_video_without_sample_positions(self):
        for media in ('image', 'video'):
            result = dict(media_type=media, decision='no_face')
            point, = build_evidence(result, build_document(result)[0])
            self.assertEqual(point['available'], media == 'image')
            self.assertFalse(point['box'])
            self.assertEqual(point['detail'], -1)
            self.assertFalse(point['members'])


class EvidenceSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        settings = QSettings(str(self.root / 'prefs.ini'), QSettings.IniFormat)
        self.controller = AppController(settings, history_path=self.root / 'history.sqlite3')
        self.addCleanup(self.controller.shutdown)
        self.report = self.controller.report

    def bind(self, path, result):
        stat = path.stat()
        result['source_signature'] = dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns)
        self.assertTrue(self.controller.load_file(path))
        self.controller._on_result(result)
        self.assertTrue(self.report.prepare())

    def wait_frame(self):
        deadline = time.monotonic() + 8
        while self.report._frame_worker and time.monotonic() < deadline:
            QTest.qWait(15)
            time.sleep(.004)
        self.assertIsNone(self.report._frame_worker)

    def test_photo_position_task_reopen_and_invalidation(self):
        path = self.root / 'input.png'
        Image.new('RGB', (160, 100), '#395f89').save(path)
        self.bind(path, photo())
        session = self.report
        self.assertFalse(session.selectEvidence(0, 3))
        self.assertTrue(session.selectEvidence(0, -1))
        self.wait_frame()
        self.assertEqual(session.frameUrl.scheme(), 'data')
        first, second = session.evidenceMarkers
        self.assertTrue(first['selected'])
        self.assertAlmostEqual(first['x'], .1)
        self.assertFalse(second['selected'])
        self.assertEqual(session.evidenceDetail, 2)
        self.assertTrue(session.selectEvidence(0, 1))
        self.assertIsNone(session._frame_worker)
        self.assertTrue(self.controller.review.enter(session.evidenceDetail))
        self.assertEqual(self.controller.review.record['task'], 'generation')
        self.assertEqual(self.controller.review.record['face_id'], 1)
        path.write_bytes(b'file replaced')
        self.assertTrue(session.selectEvidence(1, -1))
        self.assertIn('变化', session.frameHint)
        self.assertTrue(session.frameUrl.isEmpty())
        self.assertFalse(session.evidenceMarkers)
        self.assertFalse(self.controller.review.enter(session.evidenceDetail))

    def test_rapid_video_selection_and_close_discard_old_frames(self):
        path = self.root / 'frames.avi'
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'), 10, (96, 72))
        if not writer.isOpened():
            self.skipTest('MJPEG unavailable')
        try:
            for i in range(12):
                writer.write(np.full((72, 96, 3), 30 + 12*i, dtype=np.uint8))
        finally:
            writer.release()
        self.bind(path, video())
        session = self.report
        for position in (0, 2, 1, 4):
            self.assertTrue(session.selectEvidence(position, -1))
        self.wait_frame()
        self.assertEqual(session.evidence['frame'], 8)
        self.assertEqual(session.evidenceDetail, 0)
        png = base64.b64decode(session.frameUrl.toString().split(',', 1)[1])
        self.assertAlmostEqual(QImage.fromData(png).pixelColor(4, 4).red(), 126, delta=3)
        self.assertEqual(len(session.evidenceMarkers), 1)
        session.selectEvidence(2, -1)
        session.closeEvidence()
        self.wait_frame()
        self.assertTrue(session.frameUrl.isEmpty())
        self.assertFalse(session.evidence)
        self.assertFalse(session.evidenceMarkers)
        self.assertFalse(list(self.root.glob('*.png')))


if __name__ == '__main__':
    unittest.main()
