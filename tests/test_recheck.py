"""Local verification geometry, bounded supplemental samples and isolated worker results."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image
from PySide6.QtCore import Qt

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.model_registry import manifest
from faceguard.recheck import MAX_ADDED, RecheckWorker, additional_frames, recheck


def signature(path):
    stat = path.stat()
    return dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns)


class RecheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.photo = self.root / '原图.jpg'
        exif = Image.Exif()
        exif[274] = 6
        Image.new('RGB', (100, 200)).save(self.photo, exif=exif)
        catalog = manifest()
        self.threshold = catalog['models']['manipulation.pt']['frame_threshold']
        self.model = catalog['files']['manipulation.pt']['sha256']
        self.original = dict(media_type='image', source_signature=signature(self.photo),
                             model_sha256=self.model, face_results=[])

    def test_exif_roi_inverse_transform_and_no_classification(self):
        # Rotated size 200x100. Selection 40..120 x 20..80, with a padded 120x90 crop at (20,5).
        row = [120, 75, 120, 120, 150, 115, 180, 115, 165, 135, 150, 155, 180, 155, .94]
        outside = [0, 0, 12, 12, *row[4:]]
        with patch('cv2.FaceDetectorYN') as yunet:
            yunet.create.return_value.detect.return_value = None, np.array([row, outside], np.float32)
            out = recheck(self.photo, self.original, rect=dict(x=.2, y=.2, w=.4, h=.6))
        self.assertEqual(out['size'], [200, 100])
        self.assertEqual(out['input_size'], [360, 270])
        face, = out['faces']
        self.assertEqual(face['detected_bbox'], [60, 30, 40, 40])
        self.assertEqual(len(face['landmarks']), 5)
        self.assertAlmostEqual(out['markers'][0]['points'][0]['x'], .35)
        self.assertNotIn('score', face)
        self.assertNotIn('decision', face)
        self.assertIsNone(out['after']['alerts'])
        self.assertEqual(out['before']['faces'], 0)
        json.dumps(out, allow_nan=False)

    def test_invalid_selection_and_changed_file_or_model(self):
        for rect in ([], (0, 0, 0, .5), (0, 0, 1, float('nan')), (.3, 0, 1, 1)):
            with self.assertRaises(ValueError):
                recheck(self.photo, self.original, rect=rect)
        with self.assertRaisesRegex(ValueError, '模型'):
            recheck(self.photo, dict(self.original, model_sha256='wrong'), rect=(0, 0, 1, 1))
        with self.assertRaisesRegex(ValueError, '原文件'):
            recheck(self.photo, dict(self.original, source_signature={}), rect=(0, 0, 1, 1))

        def replace_file(stage, done, total):
            if done == total == 2:
                self.photo.write_bytes(b'replaced')

        with patch('cv2.FaceDetectorYN') as yunet, self.assertRaisesRegex(ValueError, '期间'):
            yunet.create.return_value.detect.return_value = (None, None)
            recheck(self.photo, self.original, rect=(0, 0, 1, 1), progress=replace_file)

    def test_budget_handles_long_intervals_without_building_every_frame(self):
        self.assertEqual(additional_frames(2, 7, [0, 2, 3, 5, 9]), [4, 6, 7])
        self.assertEqual(additional_frames(2, 2, [2]), [])
        extra = additional_frames(0, 10**12, [0, 10**12])
        self.assertEqual(len(set(extra)), MAX_ADDED)
        self.assertIn(5*10**11, extra)
        self.assertTrue(all(0 < i < 10**12 for i in extra))
        for invalid in (0, -1, MAX_ADDED+1, 1.2):
            with self.assertRaises(ValueError):
                additional_frames(0, 3, [], invalid)

    def video(self):
        path = self.root / 'short.avi'
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'), 10, (100, 80))
        if not writer.isOpened():
            self.skipTest('OpenCV MJPEG encoder unavailable')
        try:
            for i in range(10):
                writer.write(np.full((80, 100, 3), i * 20, dtype=np.uint8))
        finally:
            writer.release()
        face = dict(face_id=1, track_id=71, bbox=[10, 10, 40, 40], detected_bbox=[10, 10, 30, 30],
                    landmarks=[], score=.1, threshold=self.threshold, decision='no_manipulation_detected',
                    heatmap={'grid': [[1.]]})
        return path, dict(media_type='video', fps=10., source_signature=signature(path),
                          model_sha256=self.model, inference_device='cpu', observations=[
                              dict(frame_index=0, seconds=0, faces=[]),
                              dict(frame_index=2, seconds=.2, faces=[face]),
                              dict(frame_index=5, seconds=.5, faces=[])])

    def test_interval_retains_original_indices_but_scores_only_new_faces(self):
        path, result = self.video()
        before = deepcopy(result)
        face = dict(face_id=1, bbox=[10, 10, 40, 40], detected_bbox=[10, 10, 30, 30], landmarks=[], image=None)
        with patch('faceguard.inference.core.Predictor') as predictor, \
             patch('faceguard.inference.core.detect_face_crops', return_value=([face], 1)), \
             patch('faceguard.inference.core.score_images', return_value=[self.threshold]) as score:
            predictor.return_value.model_sha256 = self.model
            predictor.return_value.state = dict(frame_threshold=self.threshold)
            out = recheck(path, result, start_seconds=.2, end_seconds=.5)
        self.assertEqual(score.call_count, 2)
        self.assertEqual(out['before'], dict(frames=2, faces=1, alerts=0))
        self.assertEqual(out['after'], dict(frames=4, faces=3, alerts=2))
        self.assertEqual(out['added_frames'], 2)
        self.assertEqual(out['remaining_frames'], 0)
        rows = out['observations']
        self.assertEqual([r['frame_index'] for r in rows], [2, 3, 4, 5])
        self.assertEqual([r['added'] for r in rows], [False, True, True, False])
        self.assertTrue(rows[1]['markers'][0]['attention'])
        self.assertEqual(rows[0]['faces'][0]['original_track_id'], 71)
        self.assertEqual(rows[0]['faces'][0]['track_id'], rows[1]['faces'][0]['track_id'])
        self.assertNotIn('heatmap', json.dumps(out, allow_nan=False))
        rows[0]['faces'][0]['bbox'][0] = 999
        self.assertEqual(result, before)

    def test_all_sampled_no_inference_and_invalid_ranges_are_rejected(self):
        path, result = self.video()
        with patch('faceguard.inference.core.Predictor') as predictor:
            out = recheck(path, result, start_seconds=0., end_seconds=.03)
            predictor.assert_not_called()
        self.assertEqual(out['added_frames'], 0)
        self.assertEqual(out['before'], out['after'])
        for start, end in ((0, 0), (.5, .4), (0, 5), (0, float('inf')), (.02, .04)):
            with self.assertRaises(ValueError):
                recheck(path, result, start_seconds=start, end_seconds=end)
        result['observations'][1]['faces'][0]['threshold'] = .01
        with self.assertRaisesRegex(ValueError, '阈值'):
            recheck(path, result, start_seconds=.1, end_seconds=.4)
        result['fps'] = None
        with self.assertRaisesRegex(ValueError, '帧率'):
            recheck(path, result, start_seconds=0, end_seconds=.4)
        with patch('cv2.FaceDetectorYN') as yunet:
            yunet.create.return_value.detect.return_value = (None, None)
            out = recheck(path, result, frame_index=1, rect=(0, 0, 1, 1))
        self.assertEqual(out['before']['frames'], 0)
        self.assertEqual(out['markers'], [])

    def test_thread_cancel_does_not_publish_partial_results_and_preserves_signature(self):
        for cancel in (False, True):
            worker = RecheckWorker(self.photo, self.original, rect=(0, 0, 1, 1))
            records, failures, cancellations = [], [], []
            direct = Qt.ConnectionType.DirectConnection
            worker.completed.connect(records.append, direct)
            worker.failed.connect(failures.append, direct)
            worker.cancelled.connect(lambda: cancellations.append(True), direct)
            if cancel:
                worker.progress.connect(lambda stage, done, total: worker.cancel() if done == 1 else None, direct)
            with patch('cv2.FaceDetectorYN') as yunet:
                yunet.create.return_value.detect.return_value = (None, None)
                worker.start()
                self.assertTrue(worker.wait(5000))
            self.assertFalse(failures)
            if cancel:
                self.assertEqual(cancellations, [True])
                self.assertFalse(records)
            else:
                self.assertEqual(records[0]['source_signature'], signature(self.photo))


if __name__ == '__main__':
    unittest.main()
