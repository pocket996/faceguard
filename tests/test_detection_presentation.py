"""Overview emphasis must follow decisions without implying authenticity."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.detection import (task_state, task_summary, overview_rows,
                                 coverage_text, face_markers, detail_records)


class DetectionPresentationTests(unittest.TestCase):
    def test_photo_overview_counts_analyzed_faces_and_keeps_errors_separate(self):
        generation = dict(decision='multiple_face_results', face_results=[
            dict(decision='no_generation_detected'), dict(decision='suspected_generation')])
        photo = dict(media_type='image', faces=2, unanalysed_faces=1,
                     results={'generation': generation}, errors={'manipulation': 'failed'})
        first, second = overview_rows(photo, False, False)
        self.assertEqual(first['state'], 'attention')
        self.assertEqual(first['summary'], '2 张中有 1 张需复核')
        self.assertEqual(second['state'], 'unavailable')
        self.assertEqual(coverage_text(photo), '已分析 2 张人脸，另有 1 张未分析')
        generation['face_results'][1]['decision'] = 'no_generation_detected'
        self.assertEqual(task_state(photo, 'generation'), 'clear')

    def test_video_overview_does_not_turn_frame_or_segment_alerts_into_video_verdicts(self):
        video = dict(media_type='video', sampled_frames=24, face_frames=12,
                     legacy_baseline=dict(decision='no_manipulation_detected'),
                     raw_frame_alert=True, temporal_review=dict(decision='review_alerts'))
        self.assertEqual(coverage_text(video), '采样 24 帧，12 帧有人脸')
        self.assertEqual([r['state'] for r in overview_rows(video, True, False)], ['clear', 'attention'])
        video['temporal_review']['decision'] = 'unavailable'
        self.assertEqual([r['state'] for r in overview_rows(video, True, False)], ['clear', 'unavailable'])
        self.assertTrue(all(r['state'] == 'working' for r in overview_rows({}, True, True)))

    def test_markers_follow_task_without_duplicates_or_expanded_crop(self):
        face = dict(face_id=1, detected_bbox=[-10, 20, 50, 120], bbox=[0, 0, 180, 100],
                    landmarks=[[10, 50], [-5, 50]], decision='no_generation_detected',
                    score=.3, threshold=.6)
        second = dict(face, face_id=2, detected_bbox=[100, 0, 50, 50])
        result = dict(media_type='image', results={
            'generation': dict(face_results=[face, second]),
            'manipulation': dict(face_results=[dict(face, decision='suspected_manipulation'), second])})
        rows = detail_records(result)
        self.assertEqual([m['detail'] for m in face_markers(rows, (200, 100))], [0, 1])
        a, b = face_markers(rows, (200, 100), 2)
        self.assertEqual((a['x'], a['y'], a['w'], a['h']), (0, .2, .2, .8))
        self.assertEqual(a['points'], [dict(x=.05, y=.5)])
        self.assertTrue(a['selected'] and a['attention'])
        self.assertEqual((a['detail'], b['detail']), (2, 3))

    def test_markers_ignore_other_frames_and_old_records_without_boxes(self):
        face = dict(face_id=1, detected_bbox=[0, 0, 10, 5], bbox=[0, 0, 10, 10],
                    decision='no_manipulation_detected', score=.2, threshold=.7)
        rows = detail_records(dict(media_type='video', observations=[
            dict(frame_index=i, faces=[face]) for i in (1, 17)]))
        self.assertEqual([m['detail'] for m in face_markers(rows, (80, 50), 1)], [1])
        self.assertEqual(face_markers([dict(bbox=face['bbox'])], (80, 50)), [])
        self.assertEqual(face_markers(rows, (0, 0)), [])

    def test_errors_missing_tasks_and_no_face_are_not_clear(self):
        self.assertEqual(task_state({}, 'generation'), 'idle')
        for result in [dict(errors={'generation': 'failed'}),
                       dict(task='whole_face_generation', decision='no_face'),
                       dict(results={'manipulation': {'decision': 'no_manipulation_detected'}})]:
            self.assertEqual(task_state(result, 'generation'), 'unavailable')

    def test_any_suspicious_face_receives_attention(self):
        result = dict(results={'generation': dict(decision='multiple_face_results', face_results=[
            dict(decision='no_generation_detected'), dict(decision='suspected_generation')])})
        self.assertEqual(task_state(result, 'generation'), 'attention')
        self.assertEqual(task_state(dict(task='whole_face_generation', decision='no_generation_detected'), 'generation'), 'clear')

    def test_video_review_alerts_remain_visible_despite_negative_baseline(self):
        result = dict(media_type='video', legacy_baseline=dict(decision='no_manipulation_detected'),
                      temporal_review=dict(decision='review_alerts'))
        self.assertEqual(task_state(result, 'generation'), 'unavailable')
        self.assertEqual(task_state(result, 'manipulation'), 'attention')
        self.assertEqual(task_summary(result, 'manipulation'), '局部片段需复核')
        result['temporal_review']['decision'] = 'no_review_alerts'
        self.assertEqual(task_state(result, 'manipulation'), 'clear')


if __name__ == '__main__':
    unittest.main()
