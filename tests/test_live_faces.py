"""Exercise live localization with synthetic sinks only, never a physical camera."""
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PySide6.QtCore import QEvent, QRect, QSize
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QVideoFrame, QVideoFrameFormat, QVideoSink, QtVideo
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.live_faces import LiveFaces, _display_image, _locate
from faceguard.model_registry import checked_resource


def frame_at(index, image=None):
    if image is None:
        image = QImage(321, 180, QImage.Format.Format_RGB32)
        image.fill(0xff102030)
    frame = QVideoFrame(image)
    frame.setStartTime(index)
    return frame


class LiveFacesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.live = LiveFaces()
        self.source, self.display = QVideoSink(), QVideoSink()
        self.addCleanup(self.live.shutdown)

    def wait_until(self, condition):
        deadline = time.monotonic() + 5
        while not condition() and time.monotonic() < deadline:
            self.application.processEvents()
            time.sleep(.005)
        self.assertTrue(condition(), self.live.status)

    def test_surface_viewport_orientation_and_display_mirror_applied_once(self):
        fmt = QVideoFrameFormat(QSize(12, 8), QVideoFrameFormat.PixelFormat.Format_BGRA8888)
        fmt.setRotation(QtVideo.Rotation.Clockwise90)
        fmt.setMirrored(True)
        fmt.setViewport(QRect(2, 1, 7, 4))
        frame = QVideoFrame(fmt)
        self.assertTrue(frame.map(QVideoFrame.MapMode.WriteOnly))
        try:
            frame.bits(0)[:] = bytes(frame.mappedBytes(0))
            offset = frame.bytesPerLine(0) + 8
            frame.bits(0)[offset:offset+4] = bytes([3, 2, 1, 255])
        finally:
            frame.unmap()
        first = _display_image(frame)
        self.assertEqual(first.size(), QSize(4, 7))
        self.assertEqual(first.pixel(0, 0), 0xff010203)
        frame.setRotation(QtVideo.Rotation.Clockwise90)
        rotated = _display_image(frame)
        self.assertEqual(rotated.size(), QSize(7, 4))
        self.assertEqual(rotated.pixel(6, 0), 0xff010203)
        frame.setMirrored(True)
        self.assertEqual(_display_image(frame).pixel(0, 0), 0xff010203)

    def test_padded_bgr_scanlines_five_points_and_first_quality_issue(self):
        detector = Mock()
        row = [10, 20, 40, 50, 15, 25, 40, 25, 30, 40, 20, 55, 35, 55, .98]
        detector.detect.return_value = (None, np.array([row], dtype=np.float32))
        markers, status = _locate(frame_at(0), detector)
        pixels = detector.detect.call_args.args[0]
        self.assertEqual(pixels.shape, (180, 321, 3))
        self.assertEqual(pixels[-1, -1].tolist(), [48, 32, 16])
        self.assertEqual(markers[0]['x'], 10 / 321)
        self.assertEqual(len(markers[0]['points']), 5)
        self.assertNotIn('image', markers[0])
        self.assertIn('人脸偏小', status)
        self.assertNotIn('#', status)

    def test_actual_yunet_and_timeout_without_saving_frames(self):
        # Optional local fixture allows real face tests without bundling private media.
        path = os.environ.get('FACEGUARD_TEST_PORTRAIT')
        with patch('faceguard.live_faces.checked_resource', wraps=checked_resource) as check:
            self.live.attach(self.source, self.display)
            self.source.setVideoFrame(frame_at(1))
            self.wait_until(lambda: self.live.status == '未找到人脸')
            self.assertEqual(self.display.videoFrame().startTime(), 1)
            if path:
                portrait = QImage(path)
                self.assertFalse(portrait.isNull())
                for stamp in range(2, 6):
                    self.source.setVideoFrame(frame_at(stamp, portrait))
                    self.wait_until(lambda: self.display.videoFrame().startTime() == stamp)
                    self.assertGreaterEqual(len(self.live.markers), 1)
                    self.assertEqual(len(self.live.markers[0]['points']), 5)
            check.assert_called_once_with('yunet.onnx')
            self.wait_until(lambda: not self.display.videoFrame().isValid())
            self.assertEqual((self.live.markers, self.live.status), ([], '等待画面'))
            self.assertFalse(self.live._frame.isValid())
            self.live.detach()
            self.wait_until(lambda: self.live._thread is None)
            self.assertFalse(self.live.active)

    def test_under_load_latest_frame_wins_and_display_matches_result(self):
        entered, release = threading.Event(), threading.Event()
        worker_threads, published = set(), []

        def locate(frame, detector):
            worker_threads.add(threading.get_ident())
            entered.set()
            release.wait(3)
            return [dict(number=frame.startTime())], str(frame.startTime())

        def record():
            if self.live.markers:
                published.append((self.display.videoFrame().startTime(),
                                  self.live.markers[0]['number'], threading.get_ident()))

        def produce_frames():
            for index in range(2, 100):
                self.source.setVideoFrame(frame_at(index))

        self.live.markersChanged.connect(record)
        with patch('faceguard.live_faces._locate', side_effect=locate) as work:
            try:
                self.live.attach(self.source, self.display)
                self.source.setVideoFrame(frame_at(1))
                self.wait_until(entered.is_set)
                producer = threading.Thread(target=produce_frames)
                producer.start()
                self.wait_until(lambda: not producer.is_alive())
                producer.join()
                self.assertFalse(self.display.videoFrame().isValid())
            finally:
                release.set()
            self.wait_until(lambda: self.live.status == '99')
            self.assertEqual(work.call_count, 2)
            main = threading.get_ident()
            self.assertEqual(published, [(1, 1, main), (99, 99, main)])
            self.assertEqual(len(worker_threads), 1)
            self.assertNotIn(main, worker_threads)
            self.source.setVideoFrame(QVideoFrame())
            self.wait_until(lambda: not self.display.videoFrame().isValid())
            self.assertFalse(self.live.markers)

    def test_reattach_ignores_late_results_and_destroyed_sinks(self):
        entered, release = threading.Event(), threading.Event()
        other = QVideoSink()
        seen = []
        self.live.statusChanged.connect(lambda: seen.append(self.live.status))

        def locate(frame, detector):
            if frame.startTime() == 1:
                entered.set()
                release.wait(3)
            return [], str(frame.startTime())

        with patch('faceguard.live_faces._locate', side_effect=locate):
            try:
                self.live.attach(self.source)
                self.source.setVideoFrame(frame_at(1))
                self.wait_until(entered.is_set)
                self.live.attach(other, self.display)
                self.source.setVideoFrame(frame_at(2))
                other.setVideoFrame(frame_at(3))
            finally:
                release.set()
            self.wait_until(lambda: self.live.status == '3')
            self.assertFalse({'1', '2'} & set(seen))
            self.assertEqual(self.display.videoFrame().startTime(), 3)
            self.display.deleteLater()
            self.application.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.assertFalse(self.live.active)
            self.live.attach(other)
            other.deleteLater()
            self.application.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.assertFalse(self.live.active)
            self.wait_until(lambda: self.live._thread is None)

    def test_model_failure_stops_work_and_shutdown_rejects_reopen(self):
        errors = []
        self.live.unavailable.connect(errors.append)
        self.live.attach(self.source, self.source)
        self.assertFalse(self.live.active)
        with patch('faceguard.live_faces.checked_resource', side_effect=ValueError('invalid')) as check:
            self.live.attach(self.source, self.display)
            self.source.setVideoFrame(frame_at(1))
            self.wait_until(lambda: '不可用' in self.live.status)
            self.assertIn('模型', self.live.status)
            self.assertEqual(errors, ['无法读取画面', self.live.status])
            self.assertFalse(self.display.videoFrame().isValid())
            self.assertFalse(self.live._timer.isActive())
            check.assert_called_once_with('yunet.onnx')
        self.live.shutdown()
        self.live.attach(self.source)
        self.assertFalse(self.live.active)
        self.assertEqual((self.live.markers, self.live.status), ([], ''))

    def test_frame_and_dependency_failures_are_distinct_without_private_details(self):
        errors = []
        self.live.unavailable.connect(errors.append)
        for index, (error, hint) in enumerate([(ImportError, '依赖'), (ValueError, '画面')], start=1):
            with patch('faceguard.live_faces._locate', side_effect=error('private/path')):
                self.live.attach(self.source, self.display)
                self.source.setVideoFrame(frame_at(index))
                self.wait_until(lambda: len(errors) == index)
                self.assertIn(hint, errors[-1])
                self.assertNotIn('private/path', errors[-1])
                self.assertFalse(self.display.videoFrame().isValid())
                self.assertFalse(self.live.markers)
                self.live.detach()

    def test_shutdown_waits_for_in_flight_detector(self):
        entered, exited = threading.Event(), threading.Event()

        def locate(frame, detector):
            entered.set()
            time.sleep(.1)
            exited.set()
            return [dict(number=1)], 'late'

        with patch('faceguard.live_faces._locate', side_effect=locate):
            self.live.attach(self.source, self.display)
            self.source.setVideoFrame(frame_at(1))
            self.wait_until(entered.is_set)
            self.live.shutdown()
            self.assertTrue(exited.is_set())
            self.application.processEvents()
            self.assertEqual((self.live.markers, self.live.status), ([], ''))
            self.assertFalse(self.display.videoFrame().isValid())
            self.assertIsNone(self.live._thread)


if __name__ == '__main__':
    unittest.main()
