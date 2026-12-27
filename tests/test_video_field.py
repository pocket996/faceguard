"""Small, fully synthetic checks for the offline field auditor."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.check_video_field import check_sequence


def fixture():
    # Each eye-catching pair belongs to a different face. Both pairs are
    # within a single merged policy window, with distractors on all four frames.
    observations = []
    for frame, scores in enumerate(((.98, .1), (.98, .1), (.1, .98), (.1, .98), (), (.72,))):
        faces = [dict(face_id=i, track_id=i, bbox=[i * 40, 10, i * 40 + 12, 22],
                      score=score, threshold=.6, decision='suspected_manipulation' if score >= .6
                      else 'no_manipulation_detected') for i, score in enumerate(scores, 1)]
        skipped = int(frame == 5)
        observations.append(dict(frame_index=frame, seconds=frame / 10, phase='coverage',
                                 scene_cut=frame == 2, detected_faces=len(faces) + skipped,
                                 unanalysed_faces=skipped, faces=faces))
    return dict(media_type='video', observations=observations, duration_seconds=.6,
                sampled_frames=6, face_frames=5, no_face_frames=1, faces=9, fps=10,
                coarse_frames=6, refined_frames=0, unanalysed_faces=1, raw_frame_alert=True,
                review_policy=dict(algorithm='adjacent_pair_mean_v1', max_gap_seconds=1.5, threshold=.95),
                temporal_review=dict(score=.98, threshold=.95, decision='review_alerts'),
                review_windows=[dict(start_seconds=0., end_seconds=.55, peak_score=.98,
                                     evidence_frames=[0, 1, 2, 3], track_ids=[1, 2])])


class VideoFieldTests(unittest.TestCase):
    def test_merged_window_separates_faces_and_preserves_gaps(self):
        summary = check_sequence(fixture(), 6, .6)
        self.assertEqual((summary['windows'], summary['window_events']), (1, 2))
        self.assertEqual((summary['alerts'], summary['evidence'], summary['spectators']), (5, 4, 4))
        self.assertEqual((summary['cuts'], summary['alert_events'], summary['gap_events']), (1, 1, 2))

    def test_missing_or_mutated_evidence_is_rejected(self):
        for key, value in [('track_ids', [1]), ('evidence_frames', [0, 1, 3]),
                           ('peak_score', 1.), ('start_seconds', .1)]:
            with self.subTest(key=key):
                result = fixture()
                result['review_windows'][0][key] = value
                with self.assertRaises(ValueError):
                    check_sequence(result, 6, .6)

    def test_score_decision_disagreement_or_wrong_source_frame_count_is_rejected(self):
        with self.assertRaises(ValueError):
            check_sequence(fixture(), 7, .6)
        result = fixture()
        result['observations'][0]['faces'][1]['decision'] = 'suspected_manipulation'
        with self.assertRaises(ValueError):
            check_sequence(result, 6, .6)
