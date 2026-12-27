"""Check sparse decode, cancellation, fault handling and preview equivalence on local fixtures."""
from pathlib import Path
from types import SimpleNamespace
import os
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.detection import DetailPreviewWorker
from faceguard.inference import video_analysis
from faceguard.inference.inference_control import InferenceCancelled
from faceguard.video_decode import frame_count, read_frame, read_sample, sparse_capture


class VideoDecodeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.folder / 'clip.avi'

    def fixture(self, count=6):
        writer = cv2.VideoWriter(str(self.path), cv2.VideoWriter_fourcc(*'MJPG'), 25, (160, 96))
        if not writer.isOpened():
            self.skipTest('No MJPEG encoder')
        try:
            for i in range(count):
                writer.write(np.full((96, 160, 3), (i, 20, 210), dtype=np.uint8))
        finally:
            writer.release()

    def test_optional_backend_parameters_have_a_safe_fallback(self):
        if not hasattr(cv2, 'CAP_PROP_N_THREADS'):
            self.skipTest('Thread options unavailable in this OpenCV version')
        first, second = Mock(), Mock()
        first.isOpened.return_value = False
        with patch.object(cv2, 'getNumberOfCPUs', return_value=16), \
                patch.object(cv2.videoio_registry, 'getStreamBackends', return_value=(cv2.CAP_FFMPEG,)), \
                patch.dict(os.environ, OPENCV_FFMPEG_THREADS='', OPENCV_FFMPEG_CAPTURE_OPTIONS=''), \
                patch.object(cv2, 'VideoCapture', side_effect=[first, second, TypeError, second]) as create:
            self.assertIs(sparse_capture(self.path), second)
            first.release.assert_called_once()
            self.assertIs(sparse_capture(self.path), second)
            create.assert_called_with(str(self.path))

    def test_custom_codec_settings_use_normal_open(self):
        with patch.dict(os.environ, OPENCV_FFMPEG_CAPTURE_OPTIONS='threads;2'), \
                patch.object(cv2, 'VideoCapture') as create:
            sparse_capture(self.path)
            create.assert_called_once_with(str(self.path))

    def test_invalid_metadata_seek_decode_and_position_fail_closed(self):
        cap = Mock()
        cap.isOpened.return_value = False
        with self.assertRaises(ValueError):
            frame_count(cap)
        cap.isOpened.return_value = True
        for invalid in (0, -1, float('nan'), float('inf')):
            cap.get.return_value = invalid
            with self.assertRaises(ValueError):
                frame_count(cap)
        cap.set.return_value = False
        with self.assertRaises(ValueError):
            read_frame(cap, 15)
        cap.read.assert_not_called()
        cap.set.return_value = True
        cap.get.return_value = 16
        for output in [(False, None), (True, None), (True, np.empty((0,0,3)))]:
            cap.read.return_value = output
            with self.assertRaises(ValueError):
                read_frame(cap, 15)
        cap.read.return_value = True, np.zeros((2, 2, 3))
        for pos in (14, 17, float('nan')):
            cap.get.return_value = pos
            with self.assertRaises(ValueError):
                read_frame(cap, 15)

    def test_review_omits_unused_thumbnail_preserving_exact_display_png(self):
        self.fixture()
        results, errors = [], []
        for only in (False, True):
            dest = self.folder / f'{only}.png'
            worker = DetailPreviewWorker(str(self.path), dict(frame_index=4), dest, frame_only=only)
            worker.failed.connect(errors.append)
            worker.ready.connect(lambda thumb, display: results.append((thumb, Path(display).read_bytes())))
            worker.run()
            self.assertFalse(errors)
            self.assertEqual(dest.exists(), not only)
            self.assertEqual(worker.frame_size, (160, 96))
        self.assertEqual(results[0][1], results[1][1])
        self.assertEqual(results[1][0], '')

    def test_nearby_forward_advance_matches_independent_seeks_in_both_phases(self):
        self.fixture(62)
        cap = sparse_capture(self.path)
        baseline = sparse_capture(self.path)
        try:
            previous = None
            for i in [0, 1, 4, 16, 29, 39, 61, 3, 5, 12, 14, 15, 52]:
                np.testing.assert_array_equal(read_sample(cap, i, previous), read_frame(baseline, i))
                previous = i
        finally:
            cap.release()
            baseline.release()

    def test_short_hop_checks_position_and_falls_back_after_failure(self):
        image = np.ones((4, 4, 3), dtype=np.uint8)
        cap = Mock()
        cap.read.return_value = True, image
        cap.get.side_effect = [4, 7]
        self.assertIs(read_sample(cap, 6, 3), image)
        self.assertEqual(cap.grab.call_count, 2)
        cap.set.assert_not_called()
        for positions, success in [([4, 6, 7], True), ([4, 7], False), ([8, 7], True)]:
            cap.reset_mock()
            cap.grab.return_value = success
            cap.get.side_effect = positions
            self.assertIs(read_sample(cap, 6, 3), image)
            cap.set.assert_called_once_with(cv2.CAP_PROP_POS_FRAMES, 6)
        cap.get.side_effect = [4, 4, 4]
        with self.assertRaises(ValueError):
            read_sample(cap, 4, 3)

    def test_cancel_during_decode_releases_handle_without_writing_or_publishing(self):
        worker = DetailPreviewWorker('file.avi', dict(frame_index=2), self.folder/'a.png', frame_only=True)
        events = []
        worker.failed.connect(events.append)
        worker.ready.connect(lambda *pair: events.append(pair))
        cap = Mock()
        cap.get.return_value = 3

        def decode():
            worker.cancel()
            return True, np.zeros((8,8,3), np.uint8)

        cap.read.side_effect = decode
        with patch('faceguard.video_decode.sparse_capture', return_value=cap):
            worker.run()
        cap.release.assert_called_once()
        self.assertFalse(events or list(self.folder.iterdir()))

    def test_same_two_phase_results_on_mjpeg_using_deterministic_stub_scoring(self):
        self.fixture(210)
        predictor = SimpleNamespace(state=dict(frame_threshold=.65, video_threshold=.5), detector=None,
                                    model=None, head=None, transform=None, device='cpu')

        def detect(frame, _detector):
            return [dict(face_id=1, bbox=[0, 0, 50, 50], image=float(frame[0,0,0])/255)], 1

        def inspect():
            events = []
            with patch.object(video_analysis, 'load_review_policy', return_value=None), \
                    patch.object(video_analysis, 'detect_face_crops', side_effect=detect), \
                    patch.object(video_analysis, 'score_images', side_effect=lambda *args: args[3]):
                result = video_analysis.analyze_video(predictor, self.path, lambda *s: events.append(s))
            return result, events

        with patch.object(video_analysis, 'sparse_capture', side_effect=lambda p: cv2.VideoCapture(str(p))), \
                patch.object(video_analysis, 'read_sample', side_effect=lambda cap, i, _: read_frame(cap, i)):
            baseline = inspect()
        self.assertGreater(baseline[0]['refined_frames'], 0)
        self.assertEqual(inspect(), baseline)

    def test_progress_cancellation_releases_video(self):
        cap = Mock()
        cap.get.side_effect = [120, 25, 1]
        cap.read.return_value = True, np.zeros((8,8,3), np.uint8)
        predictor = SimpleNamespace(state=dict(frame_threshold=.65), detector=None)
        with patch.object(video_analysis, 'sparse_capture', return_value=cap), \
                patch.object(video_analysis, 'detect_face_crops', return_value=([], 0)), \
                self.assertRaises(InferenceCancelled):
            video_analysis.analyze_video(predictor, self.path, Mock(side_effect=InferenceCancelled))
        cap.release.assert_called_once()


if __name__ == '__main__':
    unittest.main()
