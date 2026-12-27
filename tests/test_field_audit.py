"""Validate field metrics and case triage without real media or a live history."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import field_audit as audit


def sample(label='fake'):
    return dict(sample_id='x', label=label, group='pair', source='fixture', path='sample.png',
                scene='测试', origin='fixture', sha256='hash', stratum='test', frames=16)


def face(value, side=100, number=1):
    return dict(face_id=number, decision='suspected_manipulation' if value>=.5 else 'no_manipulation_detected',
                score=value, threshold=.5, bbox=[0,0,100,100],quality=dict(metrics=dict(short_side_px=side)))


def photo(*faces):
    item = dict(decision='multiple_face_results' if faces else 'no_face', face_results=list(faces))
    return dict(media_type='image',results=dict(generation=item,manipulation=item))


class FieldMetricsTests(unittest.TestCase):
    def test_no_face_is_never_a_negative(self):
        for label in ['real','fake']:
            rows, scores, notes = audit.photo(sample(label),photo())
            self.assertTrue(all(r['outcome']=='unavailable' for r in rows))
            self.assertFalse(scores or notes)

    def test_synthetic_portrait_has_no_swap_label(self):
        rows, _, notes = audit.photo(sample(),photo(face(.2)))
        self.assertEqual([(r['task'],r['outcome']) for r in rows],[('generation','FN')])
        self.assertEqual(len(notes),1)
        self.assertFalse(notes[0]['case']['allowTrain'])

    def test_multi_face_alerts_and_abstentions(self):
        rows, _, notes = audit.photo(sample('real'),photo(face(.1,40),face(.9,12,2)))
        self.assertEqual([x['detail'] for x in notes],[1,3])
        for record in rows:
            self.assertEqual(record['outcome'],'FP')
            self.assertEqual(record['if_min_32'],'TN')
            self.assertEqual(record['if_min_48'],'unavailable')

    def test_variants_are_only_noted_for_new_failures(self):
        source = photo(face(.2))
        self.assertEqual(audit.photo(sample(),source,source)[2],[])
        _,_,notes = audit.photo(dict(sample(),condition='cover'),source,photo(face(.6)))
        self.assertEqual(notes[0]['case']['issue'],'request')

    def test_offsets_exclude_missing_frames(self):
        self.assertEqual(audit.phase_means([{'scores':[]} for _ in range(128)]),[])
        frames = [{'scores':[i%8,42]} for i in range(128)]
        self.assertEqual(audit.phase_means(frames),list(range(8)))

    def test_consecutive_review_requires_one_track_and_scheduled_frames(self):
        rows = [dict(frame_index=i*2,phase='coverage',faces=[dict(face(.9),track_id=1)]) for i in range(3)]
        self.assertTrue(audit.repeated_alert(rows,4))
        self.assertFalse(audit.repeated_alert(rows,2))
        rows[1]['faces'][0]['track_id']=2
        self.assertFalse(audit.repeated_alert(rows,4))
        rows[1]['faces'][0]['track_id']=1
        rows[1]['phase']='refinement'
        self.assertFalse(audit.repeated_alert(rows,4))

    @patch.object(audit,'dense_evidence',return_value={})
    def test_raw_frame_is_separate_from_product_alert(self, _):
        rows = [dict(frame_index=i,phase='coverage',faces=[face(float(i==5))]) for i in range(16)]
        result = dict(media_type='video', fps=8, sampled_frames=16,face_frames=16,unanalysed_faces=0,
                      max_sample_gap_seconds=.125, observations=rows, legacy_baseline=dict(score=1/16,
                      threshold=.5, decision='no_manipulation_detected'), temporal_review=dict(
                      decision='no_review_alerts',score=.1,threshold=.9))
        stats, notes = audit.video(sample(),result)
        self.assertEqual(stats['outcome'],'FN')
        self.assertEqual(notes[0]['frame'],5)
        result['temporal_review']['decision']='review_alerts'
        stats, notes = audit.video(sample(),result)
        self.assertEqual((stats['baseline_outcome'],stats['outcome']),('FN','TP'))
        self.assertEqual(notes[0]['case']['issue'],'request')
        self.assertEqual(audit.video(sample('real'),result)[0]['outcome'],'FP')
