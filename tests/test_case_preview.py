"""Case images are local, transient and tied to a specific file version and position."""
import base64
from io import BytesIO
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
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard import case_preview as module


def signature(path):
    stat = path.stat()
    return dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns)


class CasePreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.photo = self.root / 'secret.jpg'
        exif = Image.Exif()
        exif[274], exif[270] = 6, 'private location'
        Image.new('RGB', (400, 1600), '#972234').save(self.photo, exif=exif)
        self.signature = signature(self.photo)
        self.preview = module.CasePreview()
        self.addCleanup(self.preview.shutdown)

    def wait(self, predicate=None):
        predicate = predicate or (lambda: not self.preview.loading)
        deadline = time.monotonic() + 5
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(10)
            time.sleep(.002)
        self.assertTrue(predicate(), self.preview.hint)

    def image(self):
        self.wait()
        url = bytes(self.preview.url.toEncoded())
        self.assertTrue(url.startswith(b'data:image/png;base64,'), self.preview.hint)
        return Image.open(BytesIO(base64.b64decode(url.split(b',', 1)[1], validate=True)))

    def test_orientation_real_detector_size_clip_metadata_and_no_written_preview(self):
        self.preview.show(self.photo, self.signature, dict(detected_bbox=[-80, 40, 400, 200]), 'image')
        self.assertTrue(self.preview.loading)
        with self.image() as image:
            self.assertEqual(image.size, (1280, 320))
            self.assertFalse(image.getexif() or image.info)
        self.assertFalse(self.preview.manual)
        self.assertEqual(self.preview.box, dict(x=0., y=.1, w=.2, h=.5))
        self.assertNotIn('secret', self.preview.hint)
        self.assertEqual(list(self.root.iterdir()), [self.photo])

    def test_manual_box_wins_and_invalid_boxes_are_not_invented(self):
        rect = dict(x=.1, y=.2, w=.3, h=.4)
        note = dict(rect=rect.copy(), detected_bbox=[5, 5, 40, 40])
        self.preview.show(self.photo, self.signature, note, 'image')
        note['rect']['x'] = 1.
        self.wait()
        self.assertTrue(self.preview.manual)
        self.assertEqual(self.preview.box, rect)
        for invalid in [dict(rect=note['rect']), dict(detected_bbox=[1,2,-3,4]),
                        dict(detected_bbox=[1,2,float('nan'),4]), dict(bbox=[0,0,10,10])]:
            self.preview.show(self.photo, self.signature, invalid, 'image')
            self.assertTrue(self.preview.url.isEmpty())
            self.wait()
            self.assertFalse(self.preview.box or self.preview.manual)

    def test_video_seek_only_to_recorded_frame_and_check_decoded_pixels(self):
        path = self.root / 'moving.avi'
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'), 10, (160, 100))
        if not writer.isOpened():
            self.skipTest('MJPEG encoder unavailable')
        try:
            for i in range(12):
                writer.write(np.full((100,160,3), (5, i*15, 200), np.uint8))
        finally:
            writer.release()
        saved = signature(path)
        self.preview.show(path, saved, dict(frame=8, detected_bbox=[16,20,32,50]), 'video')
        with self.image() as image:
            self.assertTrue(np.allclose(image.getpixel((40, 20)), (200,120,5), atol=4))
        self.assertIn('帧 8', self.preview.hint)
        self.assertEqual(self.preview.box, dict(x=.1, y=.2, w=.2, h=.5))
        self.preview.show(path, saved, dict(frame=12), 'video')
        self.wait()
        self.assertTrue(self.preview.url.isEmpty())
        self.assertIn('无法准确', self.preview.hint)
        self.assertNotIn('moving', self.preview.hint)

    def test_no_frame_no_signature_and_remote_paths_do_not_access_media(self):
        with patch.object(module, '_read') as read, patch.object(Path, 'stat') as stat:
            for i in (None, -1, False, .5):
                self.preview.show(self.photo, self.signature, dict(frame=i, start=3., end=5.), 'video')
                self.assertIn('帧号', self.preview.hint)
            self.preview.show(self.photo, None, {}, 'image')
            self.assertIn('版本', self.preview.hint)
            for path in ('//network/folder/private.jpg', 'relative.jpg', 'https://example.org/image.png'):
                self.preview.show(path, self.signature, {}, 'image')
                self.assertIn('本机', self.preview.hint)
            self.assertFalse(self.preview.loading)
            QTest.qWait(100)
            read.assert_not_called()
            stat.assert_not_called()

    def test_source_changed_before_and_during_decode_and_read_failure_never_leak_paths(self):
        with patch.object(module, '_read') as read:
            self.preview.show(self.photo, dict(self.signature, mtime_ns=0), {}, 'image')
            self.wait()
            read.assert_not_called()
        for error in (ImportError('secret'), OSError('secret')):
            with patch.object(module, '_read', side_effect=error):
                self.preview.show(self.photo, self.signature, {}, 'image')
                self.wait()
                self.assertNotIn('secret', self.preview.hint)
                self.assertTrue(self.preview.url.isEmpty())

        def replace(*args):
            self.photo.write_bytes(b'changed')
            return Image.new('RGB', (50, 50))

        with patch.object(module, '_read', side_effect=replace):
            self.preview.show(self.photo, self.signature, {}, 'image')
            self.wait()
        self.assertTrue(self.preview.url.isEmpty())
        self.assertIn('版本', self.preview.hint)

    def test_inaccurate_video_position_releases_capture_and_refuses_display(self):
        capture = Mock()
        capture.get.side_effect = [100, 6]
        capture.read.return_value = True, np.zeros((10,20,3), np.uint8)
        with patch.object(module, 'sparse_capture', return_value=capture):
            self.preview.show(self.photo, self.signature, dict(frame=4), 'video')
            self.wait()
        capture.release.assert_called_once()
        self.assertTrue(self.preview.url.isEmpty())
        self.assertIn('无法准确', self.preview.hint)

    def test_latest_request_only_and_clear_cancel_pending_and_current(self):
        started, release = threading.Event(), threading.Event()
        calls, updates = [], []
        self.preview.changed.connect(lambda: updates.append((self.preview.hint, threading.get_ident())))

        def read(path, frame, cancelled):
            calls.append(frame)
            if frame == 1:
                started.set()
                release.wait(4)
            return Image.new('RGB', (16, 12))

        def show(i):
            self.preview.show(self.photo, self.signature, dict(frame=i), 'video')

        with patch.object(module, '_read', side_effect=read):
            try:
                show(0)
                show(1)
                self.wait(started.is_set)
                show(2)
                show(3)
                QTest.qWait(100)
                self.assertEqual(calls, [1])
            finally:
                release.set()
            self.wait()
            self.assertEqual(calls, [1,3])
            self.assertIn('帧 3', self.preview.hint)
            self.assertFalse(any('帧 1' in hint for hint, _ in updates))
            self.assertEqual({thread for _, thread in updates}, {threading.get_ident()})
            show(4)
            self.preview.clear('已关闭')
            QTest.qWait(120)
            self.assertEqual(calls, [1,3])
            self.assertEqual(self.preview.hint, '已关闭')
            self.assertTrue(self.preview.url.isEmpty())

    def test_shutdown_drains_running_decoder_and_prevents_reopening(self):
        started = threading.Event()

        def read(path, frame, cancelled):
            started.set()
            until = time.monotonic()+3
            while not cancelled() and time.monotonic() < until:
                time.sleep(.005)
            return Image.new('RGB', (16,12))

        with patch.object(module, '_read', side_effect=read):
            self.preview.show(self.photo, self.signature, {}, 'image')
            self.wait(started.is_set)
            self.preview.shutdown()
            self.preview.show(self.photo, self.signature, {}, 'image')
            QTest.qWait(120)
            self.assertTrue(self.preview.url.isEmpty())
            self.assertFalse(self.preview.loading or self.preview.box or self.preview.manual)


if __name__ == '__main__':
    unittest.main()
