"""Scene hints come from already sampled video pixels and never change verdicts."""
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.inference import video_analysis as video


def solid(bgr):
    return np.full((240, 400, 3), bgr, np.uint8)


def changed(a, b):
    return video._scene_changed(video._scene_features(a), video._scene_features(b))


class SceneChangeTests(unittest.TestCase):
    def test_cut_with_different_colours_or_monochrome_layout(self):
        self.assertTrue(changed(solid((220, 35, 10)), solid((10, 35, 220))))
        a, b = solid(30), solid(30)
        a[:, :200] = 220
        b[:120, :] = 220
        self.assertTrue(changed(a, b))
        self.assertFalse(changed(a, a.copy()))

    def test_common_central_subject_does_not_hide_a_background_change(self):
        first, second = solid(24), solid(220)
        first[:120], second[:120] = 220, 24
        subject = np.random.default_rng(13).integers(30, 210, (14, 24, 3), dtype=np.uint8)
        first[50:190, 80:320] = second[50:190, 80:320] = cv2.resize(subject, (240, 140))
        self.assertTrue(changed(first, second))
        self.assertTrue(changed(second, first))

    def test_exposure_flash_compression_and_pan_are_not_boundaries(self):
        rng = np.random.default_rng(39)
        frame = cv2.resize(rng.integers(0, 255, (12, 20, 3), dtype=np.uint8), (400, 240))
        success, data = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 45])
        self.assertTrue(success)
        test_frames = [solid(255), solid(0), cv2.convertScaleAbs(frame, alpha=.5),
                       cv2.convertScaleAbs(frame, alpha=1.3, beta=36), cv2.imdecode(data, cv2.IMREAD_COLOR),
                       np.roll(frame, 70, axis=1), np.roll(frame, -40, axis=0)]
        for i, other in enumerate(test_frames):
            with self.subTest(case=i):
                self.assertFalse(changed(frame, other))
                self.assertFalse(changed(other, frame))
        self.assertFalse(changed(solid(68), solid(196)))
        self.assertFalse(changed(solid((0, 0, 220)), solid((0, 0, 95))))

    def test_unknown_frame_types_have_no_hint(self):
        for frame in (None, Mock(), np.empty((0, 0, 3), np.uint8), np.zeros((48, 64), np.uint8)):
            self.assertFalse(changed(frame, solid(120)))
            self.assertFalse(changed(solid(120), frame))

    def analyze(self, frames):
        cap = Mock()
        cap.get.return_value = 10.
        predictor = SimpleNamespace(state=dict(frame_threshold=.6, video_threshold=.75),
                                    model=None, detector=None, transform=None, head=None, device='cpu')
        decoded = []

        def read(capture, index, previous):
            self.assertIs(capture, cap)
            decoded.append(index)
            return frames[index]

        def detect(frame, detector):
            self.assertIs(frame, frames[decoded[-1]])
            return [dict(bbox=[1, 2, 10, 12], image='crop', face_id=1)], 1

        with patch.object(video, 'sparse_capture', return_value=cap), \
                patch.object(video, 'frame_count', return_value=9), \
                patch.object(video, 'coarse_targets', return_value=([0, 8], {0, 8})), \
                patch.object(video, 'refinement_targets', return_value=[2, 4, 6]), \
                patch.object(video, 'read_sample', side_effect=read), \
                patch.object(video, 'detect_face_crops', side_effect=detect), \
                patch.object(video, 'score_images', return_value=[.8]), \
                patch.object(video, 'load_review_policy', return_value={'threshold': .7}):
            result = video.analyze_video(predictor, 'synthetic.avi')
        cap.release.assert_called_once()
        self.assertEqual(decoded, [0, 8, 2, 4, 6])
        return result

    def test_refinement_is_sorted_and_cuts_do_not_split_calibrated_evidence(self):
        red, blue = solid((10, 35, 220)), solid((220, 35, 10))
        result = self.analyze({0: red, 2: red, 4: blue, 6: blue, 8: blue})
        rows = result['observations']
        self.assertEqual([r['frame_index'] for r in rows], [0, 2, 4, 6, 8])
        self.assertEqual([r['scene_cut'] for r in rows], [False, False, True, False, False])
        self.assertEqual([r['faces'][0]['track_id'] for r in rows], [1] * 5)
        self.assertEqual(result['review_windows'][0]['evidence_frames'], [0, 2, 4, 6, 8])
        self.assertEqual(len(video.temporal_pairs(result)), 4)
        self.assertEqual(result['temporal_review']['decision'], 'review_alerts')
        self.assertEqual(result['legacy_baseline']['decision'], 'suspected_manipulation')
        json.dumps(result, allow_nan=False)
        for r in rows:
            self.assertEqual(set(r), {'frame_index', 'phase', 'seconds', 'faces', 'detected_faces',
                                      'unanalysed_faces', 'scene_cut'})
            r.pop('scene_cut')
        baseline = self.analyze(dict.fromkeys((0, 2, 4, 6, 8), object()))
        for r in baseline['observations']:
            self.assertFalse(r.pop('scene_cut'))
        self.assertEqual(result, baseline)


if __name__ == '__main__':
    unittest.main()
