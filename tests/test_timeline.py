"""Video sample positions and links to face-level results."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.timeline import clip_range, video_review_groups, video_timeline


class VideoTimelineTests(unittest.TestCase):
    def test_clip_range_requires_time_frame_and_track_for_explicit_window(self):
        record = dict(frame_index=16, seconds=1.6, track_id=2)
        window = dict(track_ids=[2], evidence_frames=[16], start_seconds=.8, end_seconds=3.)
        result = dict(media_type='video', temporal_review=dict(decision='review_alerts'),
                      review_windows=[window])
        self.assertEqual(clip_range(result, record), dict(center=1.6, start=.8, end=3.))
        for value in [None, -1, float('nan'), float('inf')]:
            self.assertEqual(clip_range(result, dict(record, seconds=value)), {})
        self.assertEqual(clip_range(dict(result, media_type='image'), record), {})
        context = dict(center=1.6, start=-1, end=-1)
        for change in [dict(track_id=1), dict(frame_index=17), dict(track_id=None)]:
            self.assertEqual(clip_range(result, dict(record, **change)), context)
        for change in [dict(start_seconds=None), dict(end_seconds=1.), dict(start_seconds=-1),
                       dict(end_seconds=float('inf')), dict(start_seconds=1.6, end_seconds=1.6)]:
            self.assertEqual(clip_range(dict(result, review_windows=[dict(window, **change)]), record), context)
        result['temporal_review']['decision'] = 'no_review_alerts'
        self.assertEqual(clip_range(result, record), context)

    def test_hidden_without_video_observations(self):
        for result in (None, {}, dict(media_type='image'), dict(media_type='video')):
            self.assertEqual(video_timeline(result), dict(samples=[], order=[], alerts=[], review=[]))
            self.assertEqual(video_review_groups(result), [])

    def test_review_navigation_uses_only_recorded_evidence_and_matching_track(self):
        first = dict(decision='suspected_manipulation', track_id=1)
        second = dict(decision='suspected_manipulation', track_id=2)
        video = dict(media_type='video', observations=[
            dict(frame_index=0, faces=[first]), dict(frame_index=4, faces=[first, second]),
            dict(frame_index=7, faces=[second])],
            temporal_review=dict(decision='review_alerts'),
            review_windows=[dict(evidence_frames=[4, 7], track_ids=[2]),
                            dict(evidence_frames=[0, 7], track_ids=[3])])
        self.assertEqual(video_timeline(video)['review'], [2])
        video['temporal_review']['decision'] = 'no_review_alerts'
        self.assertEqual(video_timeline(video)['review'], [])

    def test_single_frame_without_analyzable_faces_or_fps(self):
        video = dict(media_type='video', observations=[
            dict(frame_index=0, seconds=None, faces=[], unanalysed_faces=3)])
        data = video_timeline(video)
        sample, = data['samples']
        self.assertEqual((sample['position'], sample['label'], sample['skipped']), (.5, '帧 0', 3))
        self.assertEqual(data['order'], [])
        self.assertEqual(data['alerts'], [])

    def test_nonuniform_samples_and_multiple_faces_keep_original_detail_ids(self):
        clear = dict(decision='no_manipulation_detected')
        warning = dict(decision='suspected_manipulation')
        video = dict(media_type='video',
                     legacy_baseline=clear, temporal_review=dict(decision='no_review_alerts'),
                     observations=[dict(frame_index=100, seconds=4, faces=[warning]),
                                   dict(frame_index=0, seconds=0, faces=[clear, warning, warning]),
                                   dict(frame_index=10, seconds=.4, faces=[]),
                                   dict(frame_index=15, seconds=.6, faces=[clear])])
        before = deepcopy(video)
        data = video_timeline(video)
        self.assertEqual(video, before)
        self.assertEqual([s['position'] for s in data['samples']], [0., .1, .15, 1.])
        self.assertEqual(data['samples'][1]['label'], '0.40 秒')
        self.assertEqual(data['order'], [1, 2, 3, 4, 0])
        self.assertEqual(data['alerts'], [2, 3, 0])
        self.assertEqual(data['samples'][0]['alerts'], [2, 3])
        self.assertEqual(data['samples'][1]['alerts'], [])
        self.assertEqual(data['samples'][2]['first'], 4)

    def test_overlapping_tracks_use_contributing_pairs_not_the_cartesian_product(self):
        def face(track, score):
            return dict(face_id=track, track_id=track, score=score,
                        decision='suspected_manipulation' if score >= .6 else 'no_manipulation_detected')

        # Both people are present throughout. Only track 1 contributes at frames
        # 0 and 1, only track 2 at frames 2 and 3. One additional alert is isolated.
        samples = [[face(1, .99), face(2, .01)], [face(1, .96), face(2, .10)],
                   [face(1, .01), face(2, .98)], [face(1, .25), face(2, .95)],
                   [face(1, .71)], [face(1, .15)]]
        result = dict(media_type='video', fps=10,
                      temporal_review=dict(decision='review_alerts'),
                      review_policy=dict(algorithm='adjacent_pair_mean_v1', max_gap_seconds=1.5, threshold=.9),
                      review_windows=[dict(evidence_frames=[0, 1, 2, 3], track_ids=[1, 2],
                                           start_seconds=0, end_seconds=.5)],
                      observations=[dict(frame_index=i, seconds=i/10, faces=samples[i]) for i in range(6)])
        before = deepcopy(result)
        groups = video_review_groups(result)
        self.assertEqual(before, result)
        self.assertEqual(groups, video_review_groups(deepcopy(result)))
        self.assertEqual([g['id'] for g in groups[:3]], ['V001', 'V002', 'V003'])
        self.assertEqual(len({g['key'] for g in groups}), len(groups))
        self.assertEqual([(g['kind'], g['track'], [p['detail'] for p in g['items']])
                          for g in groups[:3]], [('window', 1, [0, 2]), ('window', 2, [5, 7]),
                                                 ('alert', 1, [8])])
        rows = [item for g in groups for item in g['items']]
        self.assertEqual(sorted(r['detail'] for r in rows), list(range(10)))
        self.assertEqual([r['detail'] for r in rows if r['spot']], [9])
        self.assertEqual([s['evidence'] for s in video_timeline(result)['samples']],
                         [[0], [2], [5], [7], [], []])
        context = dict(frame_index=2, seconds=.2, track_id=1)
        self.assertEqual(clip_range(result, context)['start'], -1)
        self.assertEqual(clip_range(result, dict(context, track_id=2))['start'], 0)

    def test_empty_and_unclassified_runs_remain_distinct_and_navigable(self):
        clear = dict(decision='no_manipulation_detected', track_id=7, face_id=1)
        result = dict(media_type='video', observations=[
            dict(frame_index=50, faces=[clear]),
            dict(frame_index=0, faces=[]),
            dict(frame_index=2, faces=[]),
            dict(frame_index=10, faces=[], detected_faces=4),
            dict(frame_index=11, faces=[clear], unanalysed_faces=2),
            dict(frame_index=18, faces=[]),
            dict(frame_index=21, faces=[clear])])
        groups = video_review_groups(result)
        partial, first, second, *ordinary = groups
        self.assertEqual(partial['kind'], 'skipped')
        self.assertEqual([(p['frame'], p['skipped']) for p in partial['items']], [(10, 4), (11, 2)])
        self.assertEqual([g['kind'] for g in (first, second)], ['empty', 'empty'])
        self.assertEqual([p['frame'] for p in first['items']], [0, 2])
        self.assertEqual(second['label'], '帧 18')
        self.assertTrue(all(p['detail'] == -1 and not p['spot'] for g in groups[:3] for p in g['items']))
        self.assertEqual([[p['detail'] for p in g['items']] for g in ordinary], [[1], [2, 0]])
        self.assertEqual([p['frame'] for g in groups for p in g['items'] if p['spot']], [21, 50])

    def test_single_frame_alerts_do_not_become_windows_and_never_enter_spot_checks(self):
        warning = dict(decision='suspected_manipulation', track_id=3)
        clear = dict(decision='no_manipulation_detected')
        result = dict(media_type='video', observations=[
            dict(frame_index=0, faces=[warning, clear]), dict(frame_index=3, faces=[warning]),
            dict(frame_index=10, faces=[clear, clear])],
            temporal_review=dict(decision='no_review_alerts'),
            review_windows=[dict(evidence_frames=[0, 3], track_ids=[3])])
        groups = video_review_groups(result)
        self.assertEqual([g['kind'] for g in groups], ['alert', 'alert', 'clear', 'clear', 'clear'])
        self.assertEqual([p['frame'] for g in groups for p in g['items'] if p['spot']], [10, 10])
        self.assertEqual(len({g['key'] for g in groups}), len(groups))


    def test_risk_marks_use_sampled_face_peaks_and_keep_no_score_distinct_from_zero(self):
        def row(frame, *scores):
            return dict(frame_index=frame, faces=[dict(score=s, decision='no_manipulation_detected') for s in scores])
        result = dict(media_type='video', observations=[
            row(0), dict(row(10), detected_faces=2), row(45, 0), row(61, None, float('nan')),
            row(200, .8, .9, .1)])
        data = video_timeline(result)
        self.assertEqual([p['peak'] for p in data['samples']], [None, None, 0, None, .9])
        self.assertEqual([p['position'] for p in data['samples']], [0, .05, .225, .305, 1])
        self.assertEqual(data['highlights'], [])

    def test_quick_review_preserves_window_membership_and_groups_isolated_alerts_by_frame(self):
        def f(track, score):
            return dict(track_id=track, score=score, decision='suspected_manipulation')
        result = dict(media_type='video', temporal_review=dict(decision='review_alerts'),
                      review_windows=[dict(start_seconds=.8, end_seconds=2.5, evidence_frames=[10, 20],
                                           track_ids=[1], peak_score=.87)],
                      observations=[
                          dict(frame_index=20, seconds=2, faces=[f(1, .94)]),
                          dict(frame_index=3, seconds=.3, faces=[f(2, .88), f(1, .92)]),
                          dict(frame_index=10, seconds=1, faces=[f(1, .8), f(2, .98)]),
                          dict(frame_index=30, faces=[f(1, .65)])])
        before = deepcopy(result)
        first, window, spectator, unknown = video_timeline(result)['highlights']
        self.assertEqual(result, before)
        self.assertEqual(first, dict(kind='alert', label='0.30 秒', members=[1, 2], detail=2,
                                     peak=.92, center=.3, start=-1, end=-1))
        self.assertEqual(window, dict(kind='window', label='0.80–2.50 秒', members=[3, 0], detail=0,
                                      peak=.94, center=2, start=.8, end=2.5))
        self.assertEqual((spectator['members'], spectator['detail'], spectator['start']), ([4], 4, -1))
        self.assertEqual((unknown['kind'], unknown['label']), ('alert', '帧 30'))
        self.assertNotIn('center', unknown)
        playback = video_timeline(result)['playback']
        self.assertEqual([(h['kind'], h['detail']) for h in playback], [('alert', 4), ('window', 0)])
        self.assertEqual(playback[0]['frameCount'], 2)

    def test_playback_limits_dense_single_frame_alerts_without_changing_the_full_list(self):
        observations = [dict(frame_index=i, seconds=t, faces=[
            dict(score=score, decision='suspected_manipulation')])
            for i, (t, score) in enumerate([(0, .7), (.4, .99), (1.99, .9), (2, .8), (3, .8),
                                             (4, None), (4.5, .9), (6, .9), (None, 1)])]
        data = video_timeline(dict(media_type='video', observations=observations))
        self.assertEqual([h['detail'] for h in data['highlights']], list(range(9)))
        self.assertEqual([h['detail'] for h in data['playback']], [1, 3, 6, 7])
        self.assertEqual([h['frameCount'] for h in data['playback']], [3, 2, 2, 1])
        self.assertEqual(data['alerts'], list(range(9)))


if __name__ == '__main__':
    unittest.main()
