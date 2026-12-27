"""Geometry fixtures only. Calibrated IDs, scores and face order must not drive review links."""
from copy import deepcopy
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.review_tracks import associate


def face(x, y=10, w=30, h=38):
    return dict(detected_bbox=[x, y, w, h], bbox=[0, 0, 400, 400],
                track_id=99, face_id=7, score=.9)


def row(frame, *positions, **extra):
    return dict(frame_index=frame, faces=[x if isinstance(x, dict) else face(x) for x in positions], **extra)


def tracks(rows, fps=30):
    return [item['track'] for item in associate(rows, fps)]


class ReviewTrackTests(unittest.TestCase):
    def test_crossing_with_reversed_detector_order_retains_motion(self):
        # A goes 0 -> 30 -> 60 -> 90, B goes in the opposite direction.
        samples = [row(0, 0, 90), row(10, 60, 30), row(20, 30, 60), row(30, 90, 0)]
        unchanged = deepcopy(samples)
        self.assertEqual(tracks(samples), [1, 2, 2, 1, 2, 1, 1, 2])
        self.assertEqual(samples, unchanged)
        for sample in samples:
            sample['faces'].reverse()
            for index, item in enumerate(sample['faces']):
                item.update(score=.1, track_id=index, face_id=index)
        self.assertEqual(tracks(samples), [2, 1, 1, 2, 1, 2, 2, 1])

    def test_flat_indices_follow_input_but_motion_uses_sorted_frame_times(self):
        # Refinement samples are unevenly spaced and delivered out of order.
        samples = [row(30, 90, 0), row(0, 0, 90), row(20, 30, 60), row(5, 75, 15), row(10, 30, 60)]
        self.assertEqual(tracks(samples), [1, 2, 1, 2, 2, 1, 2, 1, 1, 2])
        self.assertEqual([r['reason'] for r in associate(samples, 30)][2:4], ['start', 'start'])

    def test_position_is_two_dimensional_and_scale_jumps_do_not_match(self):
        samples = [row(0, face(10, 0), face(10, 120)), row(4, face(11, 119), face(9, 3))]
        self.assertEqual(tracks(samples), [1, 2, 2, 1])
        self.assertEqual(tracks([row(0, 0), row(1, face(3, w=33)), row(2, face(3, w=111))]), [1, 1, 2])
        self.assertEqual(tracks([row(0, 0), row(1, 300)]), [1, 2])

    def test_wider_sampling_interval_after_steady_approach(self):
        # The prior 2-frame motion alone would be capped at x=63 instead
        # of x=105. Three consecutive positions support the longer step.
        samples = [row(0, 0, 240), row(3, 240, 21), row(5, 35, 240),
                   row(15, 240, face(105, w=36, h=46)), row(18, 126, 240)]
        output = associate(samples, 12)
        self.assertEqual([r['track'] for r in output], [1, 2, 2, 1, 1, 2, 2, 1, 1, 2])
        self.assertEqual(output[7]['reason'], 'matched')
        vertical = [row(f, face(30, y=y)) for f, y in [(0, 145), (3, 118), (5, 100), (15, 10)]]
        self.assertEqual(tracks(vertical), [1] * 4)

    def test_longer_prediction_needs_reliable_consecutive_history(self):
        path = [row(0, 0), row(3, 21), row(5, 35)]
        cases = {
            'two positions': path[1:] + [row(15, 105)],
            'direction reversal': [row(0, 0), row(3, 26), row(5, 18), row(15, 54)],
            'abrupt slowdown': [row(0, 0), row(3, 30), row(5, 36), row(15, 108)],
            'miss within history': [path[0], row(1), *path[1:], row(15, 105)],
            'miss before target': [*path, row(7), row(15, 105)],
            'cut': [*path, row(15, 105, scene_cut=True)],
            'elapsed time': [*path, row(16, 112)],
            'off course': [*path, row(15, face(105, y=39))],
            'large scale change': [*path, row(15, face(105, w=49))],
        }
        for cause, samples in cases.items():
            with self.subTest(cause=cause):
                ids = tracks(samples)
                self.assertEqual(ids[:-1], [1] * (len(ids) - 1))
                self.assertEqual(ids[-1], 2)

    def test_extended_prediction_cannot_take_a_contested_position(self):
        path = [row(0, 0), row(3, 21), row(5, 35)]
        # One strong candidate with a second nearby (outside the tight gate).
        self.assertEqual(tracks([*path, row(15, 105, 130)]), [1, 1, 1, 2, 3])
        # Two independent extrapolations converge on one detection.
        converging = [row(0, 0, 210), row(3, 21, 189), row(5, 35, 175), row(15, 105)]
        self.assertEqual(tracks(converging), [1, 2, 1, 2, 1, 2, 3])
        # A normal candidate at either endpoint takes precedence.
        still = [row(0, 0, 105), row(3, 21, 105), row(5, 35, 105), row(15, 105)]
        self.assertEqual(tracks(still)[-1], 2)
        self.assertEqual(tracks([*path, row(15, 63, 105)]), [1, 1, 1, 1, 2])

    def test_short_occlusion_and_surviving_neighbor_have_separate_paths(self):
        single = associate([row(0, 0), row(6, 9), row(12), row(18, 27)], 25)
        self.assertEqual(single[-1], dict(track=1, reason='return'))
        samples = [row(0, 0, 30), row(4, 30), row(8, 30), row(12, 30, 0)]
        linked = associate(samples, 25)
        self.assertEqual([r['track'] for r in linked], [1, 2, 2, 2, 2, 1])
        self.assertEqual([r['reason'] for r in linked[-2:]], ['matched', 'return'])

    def test_time_or_missed_samples_end_a_track(self):
        for samples in ([row(0, 3), row(31, 3)],
                        [row(0, 3), row(1), row(2), row(3), row(4, 3)],
                        [row(0, 3), row(80), row(81, 3)]):
            with self.subTest(frames=[s['frame_index'] for s in samples]):
                self.assertEqual(associate(samples, 20)[-1], dict(track=2, reason='gap'))
        self.assertEqual(tracks([row(0, 3), row(30, 3)], 20), [1, 1])

    def test_unknown_fps_prefers_real_timestamps_then_limits_frame_distance(self):
        for fps in (None, 0, -1, float('nan'), float('inf'), 'unknown'):
            with self.subTest(fps=fps):
                samples = [row(0, 3, seconds=0.), row(60, 3, seconds=.8), row(61, 3, seconds=5.)]
                self.assertEqual(tracks(samples, fps), [1, 1, 2])
                self.assertEqual(tracks([row(0, 3), row(10, 4), row(41, 4)], fps), [1, 1, 2])

    def test_cut_breaks_even_identical_boxes_and_survives_empty_sample(self):
        direct = [row(0, 3, 45), row(1, 3, 45, scene_cut=True)]
        self.assertEqual(associate(direct, 25)[2:], [dict(track=3, reason='cut'), dict(track=4, reason='cut')])
        delayed = [row(0, 3), row(1, scene_cut=True), row(2, 3), row(3, 3)]
        self.assertEqual(associate(delayed, 25)[1:], [dict(track=2, reason='cut'), dict(track=2, reason='matched')])

    def test_ambiguous_links_are_retired_in_both_directions(self):
        for samples in ([row(0, 0, 30), row(1, 15), row(2, 0, 30)],
                        [row(0, 15), row(1, 14, 16), row(2, 15)],
                        [row(0, 0, 30), row(1, 14, 16), row(2, 0, 30)]):
            with self.subTest(samples=samples):
                output = associate(samples, 25)
                count = len(samples[0]['faces'])
                self.assertEqual(output[count]['reason'], 'ambiguous')
                self.assertTrue(all(item['track'] > count for item in output[count:]))
                self.assertEqual(len({r['track'] for r in output}), len(output))

    def test_indistinguishable_crossing_ends_both_tracks(self):
        samples = [row(0, 0, 100), row(1, 25, 75), row(2, 50, 50), row(3, 25, 75)]
        linked = associate(samples, 30)
        self.assertEqual([r['reason'] for r in linked[4:6]], ['ambiguous', 'ambiguous'])
        self.assertFalse({r['track'] for r in linked[4:]} & {1, 2})

    def test_legacy_crop_corners_and_bad_boxes(self):
        samples = [row(0, dict(bbox=[200, 130, 230, 168])), row(1, face(204, 130)),
                   row(2, dict(bbox=[295, 130, 325, 168]))]
        self.assertEqual(tracks(samples), [1, 1, 2])
        invalid = [{}, dict(bbox=[10, 10, 9, 19]), dict(detected_bbox=[0, 1, 2]),
                   face(0, h=0), face(False), face(float('nan')), face(0, w=float('inf'))]
        output = associate([row(0, *invalid), row(1, 0)], None)
        self.assertTrue(all(x['reason'] == 'invalid' for x in output[:-1]))
        self.assertEqual(len({x['track'] for x in output}), len(output))
        self.assertEqual(output[-1]['reason'], 'start')

    def test_invalid_and_duplicate_frame_numbers_are_isolated(self):
        self.assertEqual(associate([], None), [])
        self.assertEqual(associate([row(1), row(2)], 30), [])
        output = associate([row(-1, 12), row(None, 12), row(1, 12), row(1, 12), row(2, 12)], 30)
        self.assertEqual([x['reason'] for x in output], ['invalid'] * 4 + ['start'])
        self.assertEqual(len({x['track'] for x in output}), 5)

    def test_dense_candidates_remain_one_to_one_without_score_or_id_tiebreaks(self):
        samples = [row(frame, *([15] * 32)) for frame in range(16)]
        output = associate(samples, 25)
        self.assertEqual(len(output), 32 * len(samples))
        self.assertEqual(len({r['track'] for r in output}), len(output))
        self.assertTrue(all(r['reason'] == 'ambiguous' for r in output[32:]))


if __name__ == '__main__':
    unittest.main()
