"""Review navigation must never reinterpret a face score as a clip decision."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.video_sequence import build_sequence


def face(track, x, score):
    return dict(track_id=track, face_id=track, detected_bbox=[x, 10, 30, 36],
                score=score, threshold=.90,
                decision='suspected_manipulation' if score >= .90 else 'no_manipulation_detected')


def sample(frame, *faces, cut=False, **extra):
    return dict(frame_index=frame, seconds=frame / 10, faces=list(faces), scene_cut=cut, **extra)


def video(*samples, windows=()):
    return dict(media_type='video', fps=10, duration_seconds=4., observations=list(samples),
                review_policy=dict(algorithm='adjacent_pair_mean_v1', threshold=.82, max_gap_seconds=1.5),
                temporal_review=dict(decision='review_alerts' if windows else 'no_review_alerts'),
                review_windows=list(windows))


def window(frames, tracks, start=0., end=.65):
    return dict(evidence_frames=frames, track_ids=tracks, start_seconds=start, end_seconds=end)


class VideoSequenceTests(unittest.TestCase):
    def test_absent_and_duplicate_positions_do_not_create_steps(self):
        for result in (None, {}, dict(media_type='image'), video(), video(sample(4), sample(4)),
                       video(sample(-1)), video(dict(frame_index=12)), video(None),
                       video(sample(0, dict(track_id=1))), video(sample(0, None))):
            with self.subTest(result=result):
                self.assertEqual(build_sequence(result), {})

    def test_unsorted_crossing_uses_original_detail_indices_and_preserves_calibrated_ids(self):
        result = video(sample(20, face(8, 30, .3), face(6, 60, .7)),
                       sample(0, face(8, 0, .4), face(6, 90, .6)),
                       sample(10, face(6, 60, .5), face(8, 30, .2), phase='refinement'))
        before = deepcopy(result)
        sequence = build_sequence(result)
        self.assertEqual(before, result)
        self.assertEqual(sequence, build_sequence(before))
        self.assertEqual([s['members'] for s in sequence['samples']], [[2, 3], [4, 5], [0, 1]])
        self.assertEqual([t['members'] for t in sequence['tracks']], [[2, 5, 1], [3, 4, 0]])
        self.assertEqual([t['peak'] for t in sequence['tracks']], [1, 3])
        self.assertEqual([p['order'] for p in sequence['points']], [2, 2, 0, 0, 1, 1])
        self.assertEqual(sequence['samples'][1]['phase'], 'refinement')
        self.assertEqual((sequence['maxFaces'], sequence['multi']), (2, 3))
        for detail, point in enumerate(sequence['points']):
            self.assertEqual(point['detail'], detail)
            self.assertIn(detail, sequence['samples'][point['sample']]['members'])

    def test_merged_window_uses_exact_pairs_without_marking_other_faces(self):
        result = video(
            sample(0, face(11, 0, .89), face(22, 110, .01)),
            sample(1, face(22, 108, .05), face(11, 2, .88)),
            sample(2, face(11, 4, .20), face(22, 106, .96)),
            sample(3, face(22, 104, .98), face(11, 6, .10)),
            windows=[window([0, 1, 2, 3], [11, 22])])
        sequence = build_sequence(result)
        self.assertEqual((sequence['windows'], sequence['unresolved'], sequence['alerts']), (1, 0, 2))
        self.assertEqual([p['detail'] for p in sequence['points'] if p['evidence']], [0, 3, 5, 6])
        self.assertEqual([p['detail'] for p in sequence['points'] if p['alert']], [5, 6])
        self.assertEqual([p['event'] for p in sequence['points']], [0, -1, -1, 0, -1, 1, 1, -1])
        self.assertEqual([(g['window'], g['members'], g['detail'], g['peak']) for g in sequence['events']],
                         [(0, [0, 3], 0, .89), (0, [5, 6], 6, .98)])
        self.assertEqual([(t['evidence'], t['alerts']) for t in sequence['tracks']], [(2, 0), (2, 2)])
        self.assertTrue(all((e['start'], e['end']) == (0, .65) for e in sequence['events']))
        self.assertEqual([p.get('pair', {}).get('other') for p in sequence['points']],
                         [3, None, None, 0, None, 6, 5, None])

    def test_strongest_pair_uses_recorded_scores_and_original_threshold(self):
        result = video(sample(0, face(2, 5, .83)), sample(1, face(2, 6, .86)),
                       sample(2, face(2, 8, .89)), windows=[window([0, 1, 2], [2])])
        a, b, c = build_sequence(result)['points']
        self.assertEqual([p['pair']['other'] for p in (a, b, c)], [1, 2, 1])
        self.assertAlmostEqual(b['pair']['mean'], .875)
        self.assertEqual(b['pair']['threshold'], .82)

    def test_multiple_windows_and_isolated_alert_have_distinct_event_ids(self):
        result = video(sample(0, face(8, 0, .91)), sample(2, face(8, 1, .84)),
                       sample(4, face(9, 154, .97)), sample(6, face(8, 3, .85)),
                       sample(8, face(8, 4, .88)),
                       windows=[window([0, 2], [8], 0., .35), window([6, 8], [8], .48, .95)])
        sequence = build_sequence(result)
        self.assertEqual([(e['kind'], e['window'], e['steps']) for e in sequence['events']],
                         [('window', 0, [0, 1]), ('alert', -1, [2]), ('window', 1, [3, 4])])
        self.assertEqual([p['event'] for p in sequence['points']], [0, 0, 1, 2, 2])
        self.assertEqual(sequence['tracks'][0]['returns'], 1)
        self.assertEqual((sequence['windows'], sequence['unresolved']), (2, 0))

    def test_cut_splits_navigation_but_preserves_existing_window_evidence(self):
        result = video(sample(0, face(6, 0, .86)), sample(1, face(6, 0, .87), cut=True),
                       windows=[window([0, 1], [6])])
        sequence = build_sequence(result)
        self.assertTrue(sequence['sceneKnown'])
        self.assertEqual(sequence['cuts'], 1)
        self.assertEqual([g['reason'] for g in sequence['tracks']], ['start', 'cut'])
        self.assertEqual([g['members'] for g in sequence['events']], [[0], [1]])
        self.assertTrue(all(p['evidence'] and not p['alert'] for p in sequence['points']))
        self.assertEqual(sequence['unresolved'], 0)

    def test_adjacent_alerts_stop_at_clear_sample_cut_and_long_interval(self):
        result = video(sample(0, face(1, 0, .91)), sample(3, face(1, 0, .98)),
                       sample(5, face(1, 0, .02)), sample(7, face(1, 0, .97)),
                       sample(12, face(1, 0, .94), cut=True), sample(31, face(1, 0, .93)))
        sequence = build_sequence(result)
        self.assertEqual([e['steps'] for e in sequence['events']], [[0, 1], [3], [4], [5]])
        self.assertEqual(sequence['points'][2]['event'], -1)
        first = sequence['events'][0]
        self.assertEqual((first['start'], first['detail'], first['frame'], first['peak']), (0., 1, 3, .98))
        self.assertAlmostEqual(first['end'], 1.05)
        self.assertEqual(sequence['intervals'][0]['index'], 4)
        self.assertAlmostEqual(sequence['intervals'][0]['length'], 1.9)
        self.assertEqual([g['reason'] for g in sequence['tracks']], ['start', 'cut', 'gap'])

    def test_empty_skipped_and_partial_frame_have_separate_navigation(self):
        result = video(sample(0), sample(1), sample(2, detected_faces=2),
                       sample(3, face(1, 12, .92), unanalysed_faces=1),
                       sample(4, face(1, 12, .93)), sample(5), sample(6, cut=True))
        data = build_sequence(result)
        self.assertEqual([(e.get('cause', e['kind']), e['steps']) for e in data['events']],
                         [('empty', [0, 1]), ('skipped', [2, 3]), ('alert', [3, 4]),
                          ('empty', [5]), ('empty', [6])])
        self.assertEqual(data['samples'][3]['gap'], 1)
        self.assertEqual(data['points'][0]['event'], 2)
        self.assertTrue(all(e['detail'] == -1 and e['peak'] is None
                            for e in data['events'] if e['kind'] == 'gap'))
        self.assertFalse(data['intervals'])
        empty = build_sequence(video(sample(0)))
        self.assertFalse(empty['points'] or empty['tracks'])
        self.assertEqual(empty['events'][0]['cause'], 'empty')

    def test_untrusted_time_never_supplies_a_playback_range_or_joins_alerts(self):
        base = video(sample(2, face(1, 12, .95)), sample(4, face(1, 15, .94)))
        for result in (dict(base, fps=None), dict(base, fps=0), dict(base, duration_seconds=.2),
                       dict(base, duration_seconds=None), dict(base, fps=12)):
            with self.subTest(fps=result['fps'], duration=result['duration_seconds']):
                data = build_sequence(result)
                self.assertFalse(data['timed'] or data['intervals'])
                self.assertEqual([s['label'] for s in data['samples']], ['帧 2', '帧 4'])
                self.assertEqual([(e['start'], e['end'], e['center']) for e in data['events']],
                                 [(-1, -1, None), (-1, -1, None)])

    def test_unconfirmed_legacy_evidence_never_becomes_a_face_alert(self):
        result = video(sample(0, face(1, 12, .88)), sample(2, face(1, 12, .95)),
                       windows=[window([0, 2], [1])])
        for row in result['observations']:
            del row['scene_cut']
            del row['seconds']
            del row['faces'][0]['detected_bbox']
        for policy in (None, {}, dict(algorithm='obsolete', threshold=.75)):
            data = build_sequence(dict(result, review_policy=policy))
            self.assertFalse(data['sceneKnown'] or data['timed'])
            self.assertEqual((data['windows'], data['unresolved'], data['alerts']), (1, 1, 1))
            self.assertFalse(any(p['evidence'] for p in data['points']))
            self.assertEqual([e['kind'] for e in data['events']], ['alert'])
            self.assertEqual([g['reason'] for g in data['tracks']], ['invalid', 'invalid'])

    def test_bad_time_falls_back_to_frame_numbers(self):
        for seconds in ('0.5', -1, None, float('nan'), float('inf')):
            with self.subTest(seconds=seconds):
                row = dict(sample(5, face(1, 20, .92)), seconds=seconds)
                data = build_sequence(video(row))
                self.assertFalse(data['timed'])
                self.assertEqual(data['points'][0]['label'], '帧 5')
                self.assertEqual(data['events'][0]['start'], -1)

    def test_incomplete_scores_or_ambiguous_calibrated_ids_keep_windows_unresolved(self):
        valid = face(11, 10, .95)
        bad = [dict(valid, score=None), dict(valid, score=1.3), dict(valid, score=float('nan')),
               dict(valid, track_id=None), dict(valid, track_id=-1)]
        clips = [video(sample(0, valid), sample(1, item), windows=[window([0, 1], [11])]) for item in bad]
        clips.append(video(sample(0, valid, dict(face(13, 150, .1), score=None)),
                           sample(1, valid), windows=[window([0, 1], [11])]))
        # The same calibrated ID appearing twice on one frame is not a temporal pair.
        clips.append(video(sample(0, valid, face(11, 120, .95)), windows=[window([0], [11])]))
        for result in clips:
            with self.subTest(result=result):
                data = build_sequence(result)
                self.assertEqual((data['windows'], data['unresolved']), (1, 1))
                self.assertFalse(any(p['evidence'] for p in data['points']))
                self.assertEqual(data['alerts'], 2)

    def test_out_of_bounds_window_retains_membership_without_fake_clip_range(self):
        result = video(sample(0, face(9, 30, .85)), sample(3, face(9, 31, .87)),
                       windows=[window([0, 3], [9], 0., 9.)])
        sequence = build_sequence(result)
        event, = sequence['events']
        self.assertEqual((event['start'], event['end'], event['members']), (-1, -1, [0, 1]))
        self.assertEqual(sequence['unresolved'], 0)


if __name__ == '__main__':
    unittest.main()
