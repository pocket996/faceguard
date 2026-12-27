"""Advisory preflight checks using local, temporary media only."""
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np
from PIL import Image
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.inference.face_quality import assess_face_quality
from faceguard.preflight import PreflightSession, _inspect, _video


def sample(box=(48, 48, 96, 96), light=None, number=1):
    frame = np.full((192, 192, 3), light if light is not None else 125, dtype=np.uint8)
    if light is None:
        frame[::3] = 80
    return dict(face_id=number, detected_bbox=list(box), quality=assess_face_quality(frame, box),
                landmarks=[[72, 72], [120, 72], [96, 91], [79, 120], [113, 120]])


class PreflightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.session = PreflightSession()
        self.addCleanup(self.session.shutdown)

    def wait(self, predicate):
        end = time.monotonic() + 6
        while not predicate() and time.monotonic() < end:
            self.app.processEvents()
            time.sleep(.005)
        self.assertTrue(predicate(), self.session.summary)

    def test_reused_preview_reports_multiple_faces_without_mutating_them(self):
        faces = [sample(), sample((0, 25, 43, 55), 15, 2)]
        before = json.dumps(faces)
        with patch('faceguard.preflight.checked_resource') as load:
            self.session.from_photo(faces, (192, 192), '已定位 2 张人脸')
        load.assert_not_called()
        self.assertEqual(json.dumps(faces), before)
        self.assertFalse(self.session.busy)
        self.assertEqual(self.session.level, 'warn')
        self.assertIn('偏小', self.session.summary)
        warnings = [d for d in self.session.details if d['level'] == 'warn']
        self.assertEqual({r['label'] for r in warnings}, {'面部光线', '面部构图', '人脸大小'})
        self.assertTrue(all('#2' in row['hint'] for row in warnings))
        self.assertEqual(len(warnings), 3)
        for row in self.session.details:
            self.assertEqual(set(row), {'label', 'value', 'level', 'hint'})
            self.assertTrue(all(isinstance(value, str) and value for value in row.values()))

    def test_detail_exposure_and_angle_cues_are_conservative(self):
        for level, expected in [(130, '细节偏少'), (248, '过亮'), (15, '偏暗')]:
            self.session.from_photo([sample(light=level)], (192, 192), '已定位 1 张人脸')
            self.assertIn(expected, self.session.summary)
            if level != 130:
                self.assertNotIn('细节偏少', str(self.session.details))
        face = sample()
        face['landmarks'][:3] = [[70, 50], [110, 90], [75, 85]]
        self.session.from_photo([face], (192, 192), '已定位 1 张人脸')
        self.assertEqual(self.session.level, 'ok')  # Roll alone is not yaw.
        face['landmarks'][:3] = [[70, 70], [110, 70], [108, 90]]
        self.session.from_photo([face], (192, 192), '已定位 1 张人脸')
        self.assertIn('可能侧转', self.session.summary)
        self.assertNotIn('遮挡', str(self.session.details))
        face['landmarks'].pop()
        self.session.from_photo([face], (192, 192), '已定位 1 张人脸')
        self.assertNotIn('侧转', str(self.session.details))

    def test_missing_preview_no_face_and_limit_are_distinct(self):
        for faces, size, status, level in [
                ([], (0, 0), '正在定位人脸', 'idle'), ([], (0, 0), '预览不可用', 'error'),
                ([], (240, 240), '未找到人脸', 'warn'),
                ([sample()], (240, 240), '已定位 2 张，显示 1 张', 'warn')]:
            self.session.from_photo(faces, size, status)
            self.assertEqual(self.session.level, level)
            self.assertLessEqual(len(self.session.details), 6)
        self.assertIn('部分人脸', self.session.summary)
        self.session.clear()
        self.assertEqual((self.session.summary, self.session.level, self.session.details), ('', 'idle', []))

    def test_historical_face_without_quality_never_looks_like_a_pass(self):
        self.session.from_photo([dict(face_id=1, landmarks=None)], (240, 240), '历史检测')
        self.assertEqual(self.session.level, 'error')
        self.assertIn('缺少', self.session.summary)
        self.session.from_photo([sample()], (240, 240), '历史检测')
        self.assertIn('1 张人脸', self.session.details[0]['value'])
        self.assertEqual(self.session.level, 'ok')

    def test_real_yunet_photo_and_video_no_face_no_files_retained(self):
        with tempfile.TemporaryDirectory() as folder:
            photo = Path(folder) / '本地照片.png'
            Image.new('RGB', (192, 128), 'gray').save(photo)
            video = Path(folder) / 'short.avi'
            writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*'MJPG'), 10, (192, 128))
            self.assertTrue(writer.isOpened())
            try:
                for i in range(10):
                    writer.write(np.full((128, 192, 3), i*20, np.uint8))
            finally:
                writer.release()
            for path in [photo, video]:
                self.session.inspect(str(path))
                self.assertTrue(self.session.busy)
                self.wait(lambda: not self.session.busy)
                self.assertIn('未定位到人脸', self.session.summary)
                self.assertEqual(self.session.level, 'warn')
                self.assertEqual(len(self.session.details), 1)
                self.assertNotIn(folder, str(self.session.details))
            self.assertIn('抽查 3 帧', self.session.summary)
            self.assertEqual(set(Path(folder).iterdir()), {photo, video})

    def test_video_seeks_bounded_samples_reports_real_coverage_and_releases(self):
        cap = Mock()
        cap.get.return_value = 1000
        cap.set.side_effect = [False, True]
        cap.read.return_value = (True, np.zeros((128, 192, 3), np.uint8))
        with patch('cv2.VideoCapture', return_value=cap), \
                patch('faceguard.inference.media_faces.detect_face_crops',
                      side_effect=[([], 0), ([sample(light=8)], 1)]) as locate:
            summary, details, level = _video(Path('private.avi'), lambda: False)
        self.assertEqual(cap.read.call_count, 2)
        self.assertEqual(locate.call_count, 2)
        self.assertEqual(level, 'warn')
        self.assertIn('抽查 2 帧', summary)
        self.assertIn('1/2', details[0]['value'])
        self.assertIn('第 851 帧', str(details))
        self.assertNotIn('image', str(details))
        cap.release.assert_called_once()
        cap.reset_mock()
        cap.get.return_value = float('nan')
        with patch('cv2.VideoCapture', return_value=cap):
            summary, _, _ = _video(Path('a.avi'), lambda: False)
        self.assertIn('抽查 1 帧', summary)
        cap.set.assert_not_called()
        cap.release.assert_called_once()

    def test_changed_file_model_unavailable_and_read_errors_do_not_leak_paths(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'private.avi'
            path.write_bytes(b'x')
            with patch('faceguard.preflight.checked_resource', side_effect=OSError(str(path))):
                summary, details, level = _inspect(path, lambda: False)
                self.assertEqual(level, 'error')
                self.assertIn('定位', summary)
                self.assertNotIn(str(path), str(details))
            with patch('faceguard.preflight._video', side_effect=lambda *_: path.write_bytes(b'xxx')):
                self.assertIn('已变化', _inspect(path, lambda: False)[0])
            self.session.inspect(str(path.with_name('missing.avi')))
            self.wait(lambda: not self.session.busy)
            self.assertEqual(self.session.level, 'error')
            self.assertNotIn(folder, str(self.session.details))
            self.session.inspect(str(path))
            self.wait(lambda: not self.session.busy)
            self.assertEqual(self.session.level, 'error')

    def test_capture_released_on_cancellation_and_detector_error(self):
        cap = Mock()
        cap.get.return_value = 5
        cancelled = threading.Event()

        def read():
            cancelled.set()
            return True, np.zeros((128, 192, 3), np.uint8)

        cap.read.side_effect = read
        with patch('cv2.VideoCapture', return_value=cap), \
                patch('faceguard.inference.media_faces.detect_face_crops', side_effect=ValueError) as locate:
            self.assertIsNone(_video(Path('a.avi'), cancelled.is_set))
            cap.release.assert_called_once()
            locate.assert_not_called()
            with self.assertRaises(ValueError):
                _video(Path('a.avi'), lambda: False)
            self.assertEqual(cap.release.call_count, 2)

    def test_only_latest_runs_with_no_late_updates_on_replacement(self):
        entered, release = threading.Event(), threading.Event()
        work, updates = [], []
        self.session.changed.connect(lambda: updates.append((self.session.summary, threading.get_ident())))

        def run(path, cancelled):
            work.append((path.name, threading.get_ident()))
            if path.name == 'first':
                entered.set()
                release.wait(4)
            return path.name, [], 'ok'

        with patch('faceguard.preflight._inspect', side_effect=run):
            try:
                self.session.inspect('ignored')
                self.session.inspect('first')
                self.wait(entered.is_set)
                for i in range(50):
                    self.session.inspect(str(i))
                self.wait(lambda: not self.session._timer.isActive())
                self.assertEqual(len(work), 1)
                self.assertFalse(self.session.details)
            finally:
                release.set()
            self.wait(lambda: self.session.summary == '49')
        self.assertEqual([r[0] for r in work], ['first', '49'])
        self.assertNotIn('first', [r[0] for r in updates])
        self.assertNotIn(threading.get_ident(), {r[1] for r in work})
        self.assertEqual({r[1] for r in updates}, {threading.get_ident()})

    def test_photo_replaces_video_and_shutdown_cancels_and_joins(self):
        entered, exited = threading.Event(), threading.Event()

        def run(path, cancelled):
            entered.set()
            deadline = time.monotonic() + 3
            while not cancelled() and time.monotonic() < deadline:
                time.sleep(.005)
            exited.set()
            return 'stale', [], 'ok'

        with patch('faceguard.preflight._inspect', side_effect=run):
            self.session.inspect('first.avi')
            self.wait(entered.is_set)
            self.session.from_photo([sample(light=20)], (192, 192), '已定位 1 张人脸')
            self.wait(lambda: self.session._worker is None)
            self.assertTrue(exited.is_set())
            self.assertIn('偏暗', self.session.summary)
            entered.clear()
            exited.clear()
            self.session.inspect('second.avi')
            self.wait(entered.is_set)
            self.session.shutdown()
            self.assertTrue(exited.is_set())
            self.session.inspect('closed.avi')
            self.session.from_photo([sample()], (192, 192), '已定位 1 张人脸')
            self.app.processEvents()
            self.assertEqual((self.session.summary, self.session.level, self.session.busy), ('', 'idle', False))
            self.assertIsNone(self.session._worker)


if __name__ == '__main__':
    unittest.main()
