"""Face quality hints describe input pixels and leave the model crop unchanged."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.inference.face_quality import assess_face_quality
from faceguard.inference.media_faces import detect_face_crops


class FaceQualityTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.full((192, 192, 3), 128, dtype=np.uint8)
        self.box = (48, 48, 96, 96)

    def test_detailed_interior_box_is_silent_and_metrics_are_json_safe(self):
        self.frame[48:144:4, 48:144] = 80
        quality = assess_face_quality(self.frame, self.box)
        self.assertEqual(quality['issues'], [])
        self.assertEqual(quality['summary'], '')
        self.assertEqual(quality['metrics']['short_side_px'], 96)
        self.assertEqual(quality['metrics']['edge_margin_ratio'], .5)
        self.assertGreater(quality['metrics']['laplacian_variance_96'], 20)
        self.assertEqual(json.loads(json.dumps(quality, allow_nan=False)), quality)

    def test_exposure_uses_only_face_pixels_and_suppresses_duplicate_detail_hint(self):
        for level, key, hint in [(32, 'dark_fraction', '偏暗'), (224, 'bright_fraction', '过亮')]:
            with self.subTest(level=level):
                self.frame.fill(255 - level)
                self.frame[48:120, 48:144] = level
                quality = assess_face_quality(self.frame, self.box)
                self.assertEqual(quality['metrics'][key], .75)
                self.assertIn(hint, quality['summary'])
                self.assertEqual(quality['issues'], [quality['summary']])
                self.frame[119:120, 48:144] = 128
                quality = assess_face_quality(self.frame, self.box)
                self.assertNotIn(hint, quality['summary'])

    def test_few_details_are_reported_without_claiming_a_specific_cause(self):
        quality = assess_face_quality(self.frame, self.box)
        self.assertEqual(quality['metrics']['laplacian_variance_96'], 0)
        self.assertIn('细节偏少', quality['summary'])
        self.assertIn('清晰', quality['summary'])

    def test_small_clipped_face_has_bounded_actionable_hints_and_no_negative_slicing(self):
        self.frame[:40, :36] = 0
        quality = assess_face_quality(self.frame, (-4, 0, 40, 40))
        self.assertEqual(quality['metrics']['dark_fraction'], 1)
        self.assertEqual(quality['metrics']['edge_margin_ratio'], -.1)
        self.assertEqual(len(quality['issues']), 3)
        self.assertTrue(all('建议' in line and len(line) <= 24 for line in quality['issues']))
        self.assertIn('偏小', quality['summary'])
        self.assertIn('边缘', quality['issues'][1])
        self.assertIn('偏暗', quality['issues'][2])
        self.assertNotIn('偏小', assess_face_quality(self.frame, (64, 64, 64, 64))['summary'])

    def test_box_outside_frame_has_no_fabricated_pixel_metrics(self):
        quality = assess_face_quality(self.frame, (-200, 0, 100, 100))
        self.assertIn('边缘', quality['summary'])
        self.assertNotIn('dark_fraction', quality['metrics'])
        self.assertFalse(assess_face_quality(self.frame, (10, 10, 0, 50))['summary'])

    def test_detection_preserves_classifier_pixels_and_measures_unpadded_box(self):
        detector = Mock()
        detector.detect.return_value = None, np.array(
            [[48, 48, 96, 96] + [0] * 10 + [.99]], dtype=np.float32)
        self.frame[48:144, 48:144] = [4, 15, 20]
        original = self.frame.copy()
        records, total = detect_face_crops(self.frame, detector)
        self.assertEqual(total, 1)
        record = records[0]
        self.assertEqual(record['detected_bbox'], list(self.box))
        self.assertEqual(record['bbox'], [33, 33, 159, 159])
        self.assertEqual(record['quality']['metrics']['dark_fraction'], 1)
        expected = cv2.resize(original[33:159, 33:159], (256, 256), interpolation=cv2.INTER_AREA)
        np.testing.assert_array_equal(np.asarray(record['image']), expected[:, :, ::-1])
        np.testing.assert_array_equal(self.frame, original)


if __name__ == '__main__':
    unittest.main()
