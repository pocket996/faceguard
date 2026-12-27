"""YuNet preview geometry and lifecycle, without loading the classifiers."""
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.photo_preview import PhotoPreview, _locate


class PhotoPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.preview = PhotoPreview()
        self.addCleanup(self.preview.shutdown)

    def wait_until(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            QTest.qWait(10)
            time.sleep(.005)
        self.assertTrue(condition())

    def test_exif_scale_finite_points_limit_and_no_pixels_in_public_result(self):
        row = [10, 20, 40, 50, 15, 25, 40, 25, 30, 40, 20, 55, 35, 55, .98]
        with tempfile.TemporaryDirectory() as directory, \
             patch('faceguard.photo_preview.checked_resource', return_value='yunet.onnx') as check, \
             patch('cv2.FaceDetectorYN') as yunet:
            path = Path(directory) / '旋转照片.jpg'
            exif = Image.Exif()
            exif[274] = 6
            Image.new('RGB', (400, 1280)).save(path, exif=exif)
            detector = yunet.create.return_value
            rows = np.array([row] * 34, dtype=np.float32)
            rows[1, 5] = np.nan
            rows[1, 8] = np.inf
            detector.detect.return_value = (None, rows)
            faces, size, status = _locate(path, lambda: False)
            check.assert_called_once_with('yunet.onnx')
            yunet.create.assert_called_once_with('yunet.onnx', '', (320, 320), .8, .3, 5000)
            detector.setInputSize.assert_called_once_with((640, 200))
            self.assertEqual(size, (1280, 400))
            self.assertEqual(status, '已定位 34 张，显示 32 张')
            self.assertEqual(len(faces), 32)
            self.assertEqual(set(faces[0]), {'face_id', 'detected_bbox', 'landmarks', 'quality'})
            self.assertEqual(faces[0]['face_id'], 1)
            self.assertEqual(faces[0]['detected_bbox'], [20, 40, 80, 100])
            self.assertEqual(faces[0]['landmarks'], [[30, 50], [80, 50], [60, 80], [40, 110], [70, 110]])
            self.assertEqual(faces[0]['quality']['metrics']['short_side_px'], 80)
            self.assertIn('偏暗', faces[0]['quality']['summary'])
            self.assertEqual(faces[1]['landmarks'], [[80, 50], [40, 110], [70, 110]])
            detector.detect.return_value = (None, None)
            self.assertEqual(_locate(path, lambda: False), ([], size, '未找到人脸'))
            detector.detect.return_value = (None, rows[:1])
            self.assertEqual(_locate(path, lambda: False)[2], '已定位 1 张人脸')

    def test_debounce_replacement_and_main_thread_publication(self):
        entered, release = threading.Event(), threading.Event()
        calls, updates = [], []
        self.preview.changed.connect(lambda: updates.append((self.preview.status, threading.get_ident())))

        def locate(path, cancelled):
            calls.append(path)
            if path == 'first':
                entered.set()
                release.wait(4)
            return [], (10, 20), path

        with patch('faceguard.photo_preview._locate', side_effect=locate):
            try:
                self.preview.start('ignored')
                self.preview.start('first')
                self.wait_until(entered.is_set)
                self.preview.start('second')
                QTest.qWait(230)
                self.assertEqual(calls, ['first'])
                self.assertEqual(self.preview.status, '正在定位人脸')
            finally:
                release.set()
            self.wait_until(lambda: self.preview.status == 'second')
            self.assertEqual(calls, ['first', 'second'])
            self.assertNotIn('first', [status for status, _ in updates])
            self.assertEqual({ident for _, ident in updates}, {threading.get_ident()})
            self.preview.clear()
            self.assertEqual((self.preview.faces, self.preview.size, self.preview.status), ([], (0, 0), ''))

    def test_preview_failure_is_local_and_clear_cancels_queued_photo(self):
        with patch('faceguard.photo_preview.checked_resource', side_effect=OSError('bad file')) as check:
            self.preview.start('missing.jpg')
            self.wait_until(lambda: self.preview.status == '预览不可用')
            self.assertFalse(self.preview.faces)
            self.preview.start('queued.jpg')
            self.preview.clear()
            QTest.qWait(230)
            check.assert_called_once()
            self.assertEqual(self.preview.status, '')

    def test_shutdown_waits_for_active_preview_and_rejects_late_completion(self):
        entered, exited = threading.Event(), threading.Event()

        def locate(path, cancelled):
            entered.set()
            deadline = time.monotonic() + 3
            while not cancelled() and time.monotonic() < deadline:
                time.sleep(.005)
            exited.set()
            return [], (10, 20), 'stale'

        with patch('faceguard.photo_preview._locate', side_effect=locate) as work:
            self.preview.start('first')
            self.wait_until(entered.is_set)
            self.preview.shutdown()
            self.assertTrue(exited.is_set())
            self.preview.start('closed')
            QTest.qWait(220)
            work.assert_called_once()
            self.assertEqual(self.preview.status, '')


if __name__ == '__main__':
    unittest.main()
