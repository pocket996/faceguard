"""Review notes are the only case records. No real faces or personal files are used."""
import csv
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.cases import CaseLibrary, case_code, case_metadata, issue_label, redact_paths
from faceguard.history import HistoryStore
from faceguard.review import ReviewSession


class CaseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / 'private-name.jpg'
        self.path.write_bytes(b'not decoded by review')
        stat = self.path.stat()
        self.history = HistoryStore(self.root / 'history.sqlite3')
        self.identifier = self.history.add(self.path, 'image', 'JPG')
        self.result = dict(media_type='image', task='whole_face_generation',
                           source_signature=dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns),
                           face_results=[dict(face_id=1, score=.9, threshold=.5,
                                              decision='suspected_generation',
                                              detected_bbox=[2, 3, 12, 17], heatmap={'grid': [[.5]]})])
        self.batch = self.history.set_result(self.identifier, self.result)
        self.review = ReviewSession(self.history)
        self.addCleanup(self.review.shutdown)
        self.review.bind(str(self.path), self.result, self.identifier, self.batch, (60, 40))
        self.assertTrue(self.review.enter(0))
        self.cases = CaseLibrary(self.history, self.review)
        self.review.stored.connect(self.cases.refresh)

    def add(self):
        self.assertTrue(self.review.saveNote('疑似误报', 'pending', '', {}, -1, -1))
        return self.cases.rows[0]

    def test_case_is_a_view_of_one_note_and_defaults_to_no_permission(self):
        row = self.add()
        self.assertEqual((row['issue'], row['task'], row['pool'], row['stage']),
                         ('false_positive', 'generation', 'regression', 'open'))
        self.assertFalse(row['allowEval'] or row['allowTrain'])
        self.assertEqual(row['code'], case_code(self.review.focusId))
        self.assertEqual(self.review.report_notes[0]['case'], case_metadata(self.review.note))
        self.assertEqual(self.cases.total, 1)
        self.cases.refresh()
        reopened = CaseLibrary(HistoryStore(self.history.path), self.review)
        self.assertEqual(reopened.rows, [row])
        self.assertNotIn(str(self.root), str(row))
        self.assertNotIn('heatmap', row)
        self.assertEqual(self.history.list()[0]['reviews'][0]['id'], row['noteId'])
        self.assertEqual(self.path.read_bytes(), b'not decoded by review')

    def test_active_edit_and_undo_preserve_latest_permission_and_original_verdict(self):
        key = self.add()['id']
        self.assertTrue(self.cases.save(key, dict(scene='聊天压缩，侧脸', group='A3', source='自摄',
                                                status='verified', reason='比对原片', stage='archived',
                                                issue='none', allowEval=True)))
        self.assertEqual(self.review.currentNote['status'], 'verified')
        self.assertEqual(issue_label(self.review.note), '无异议')
        self.assertEqual(self.review.note['opinion'], '疑似误报')
        self.assertTrue(self.review.updateNote(self.review.focusId, 'insufficient', '需补拍摄记录'))
        self.assertTrue(self.cases.save(key, dict(allowEval=False, allowTrain=True)))
        self.review.undo()
        self.assertEqual(self.review.currentNote['reason'], '比对原片')
        self.assertFalse(self.review.note['case']['allowEval'])
        self.assertTrue(self.review.note['case']['allowTrain'])
        self.review.removeNote()
        self.assertEqual(self.cases.total, 0)
        self.review.undo()
        self.assertEqual(self.cases.rows[0]['group'], 'A3')
        self.assertFalse(self.cases.rows[0]['allowEval'])
        self.assertTrue(self.cases.rows[0]['allowTrain'])
        record = self.history.get(self.identifier)
        self.assertEqual(json.loads(record['result_json']), self.result)
        self.assertEqual(record['reviews'], list(self.review.report_notes))

    def test_legacy_notes_and_supplements_keep_their_positions_in_other_batches(self):
        first = self.add()
        video = self.history.add(self.root / 'v.avi', 'video', 'MJPEG')
        batch = self.history.set_result(video, {'observations': []})
        notes = [dict(id='miss', kind='manual', title='人工补标', frame=7, detail=-1,
                      opinion='疑似漏脸', rect=dict(x=.2, y=.3, w=.1, h=.4), status='pending'),
                 dict(id='time', kind='interval', title='区间补查', frame=11, detail=-1, opinion='补查结果',
                      start=.1, end=2., supplement={'observations': [1, 2, 3]}, status='insufficient')]
        self.history.set_reviews(video, batch, notes)
        self.cases.refresh()
        self.assertEqual(self.cases.total, 3)
        self.cases.setFilters(dict(kind='video', task='location', issue='missed_face'))
        manual, = self.cases.rows
        self.assertEqual((manual['batchId'], manual['recordId'], manual['noteId']), (batch, video, 'miss'))
        self.cases.setFilters(dict(kind='video', task='sampling', status='insufficient'))
        interval, = self.cases.rows
        self.assertNotIn('supplement', interval)
        self.assertTrue(self.cases.save(interval['id'], dict(issue='false_negative', source='试拍')))
        stored = self.history.get(video)['reviews'][1]
        self.assertEqual(stored['supplement'], notes[1]['supplement'])
        self.assertEqual((stored['frame'], stored['start'], stored['end']), (11, .1, 2.))
        self.assertEqual(self.review.note['id'], first['noteId'])
        self.cases.setFilters(dict(query='试拍', permission='neither'))
        self.assertEqual(len(self.cases.rows), 1)
        self.cases.setFilters(dict(query=manual['code'].lower()))
        self.assertEqual(self.cases.rows, [manual])

    def test_same_import_or_named_family_crossing_pools_warns_on_both_sides(self):
        first = self.add()
        second = self.history.set_result(self.identifier, self.result, new_batch=True)
        note = dict(self.review.note, id='another')
        self.history.set_reviews(self.identifier, second, [note])
        self.cases.refresh()
        self.assertTrue(self.cases.save(first['id'], dict(pool='candidate', group='Ａ 1', source='抽样')))
        self.assertTrue(all('隔离' in row['warning'] for row in self.cases.rows))
        other = self.history.add(self.root / 'copy.jpg', 'image', '')
        other_batch = self.history.set_result(other, self.result)
        self.history.set_reviews(other, other_batch, [dict(note, id='copy')])
        self.cases.refresh()
        copied = next(r for r in self.cases.rows if r['recordId'] == other)
        self.assertTrue(self.cases.save(copied['id'], dict(group='a1')))
        self.assertIn('隔离', self.cases.message)
        self.assertFalse(any(row['allowEval'] or row['allowTrain'] for row in self.cases.rows))
        self.cases.setFilters({'pool': 'candidate'})
        self.assertEqual(self.cases.rows[0]['id'], first['id'])
        self.history.delete(self.identifier)
        self.cases.refresh()
        self.assertEqual(self.cases.rows, [])
        self.cases.setFilters({})
        self.assertEqual(self.cases.rows[0]['warning'], '')

    def test_invalid_or_stale_edits_never_overwrite_an_opinion(self):
        key = self.add()['id']
        before = self.history.get(self.identifier)
        for invalid in [dict(status='verified', reason=' '), dict(allowEval='false'), dict(allowTrain=1),
                        dict(phase='invented'), dict(issue='invented'), dict(group='x' * 81),
                        dict(reason='x' * 501), dict(opinion='无异议')]:
            self.assertFalse(self.cases.save(key, invalid), invalid)
            self.assertTrue(self.cases.error)
        self.assertEqual(self.history.get(self.identifier), before)
        self.history.set_reviews(self.identifier, self.batch, [dict(self.review.note, reason='已修改')])
        self.assertFalse(self.cases.save(key, dict(allowTrain=True)))
        self.assertEqual(self.cases.rows[0]['reason'], '已修改')
        self.history.clear()
        self.assertFalse(self.cases.save(key, dict(allowEval=True)))
        self.assertFalse(self.cases.total)
        self.assertIsNone(self.history.get(self.identifier))

    def test_repeat_import_shares_source_warning_without_exporting_a_path(self):
        first = self.add()
        repeated = self.history.add(self.path, 'image', 'JPG')
        new_batch = self.history.set_result(repeated, self.result)
        self.history.set_reviews(repeated, new_batch, [dict(self.review.note, id='second-import')])
        self.cases.refresh()
        self.assertTrue(self.cases.save(first['id'], dict(pool='candidate', group='另一个编号')))
        self.assertEqual(len(self.cases.rows), 2)
        self.assertTrue(all('隔离' in r['warning'] for r in self.cases.rows))
        self.assertTrue(all('_origin' not in r for r in self.cases.rows))
        with patch('faceguard.cases.QFileDialog.getSaveFileName', return_value=('', '')):
            self.assertFalse(self.cases.exportCsv())
        self.assertIn('取消', self.cases.message)
        self.assertFalse(self.cases.error)

    def test_filtered_csv_has_stable_codes_and_no_media_paths_or_spreadsheet_formulas(self):
        row = self.add()
        self.assertTrue(self.cases.save(row['id'], dict(
            reason=' \t=HYPERLINK("file:///C:/private/portrait.jpg")', scene='+SUM(1,2)',
            group='＠example', source='\ufeff-1+2', stage='followup', allowEval=True)))
        self.assertTrue(self.review.saveNote('不确定', 'pending', '', {}, -1, -1))
        self.cases.setFilters(dict(stage='followup', permission='eval', query='sum'))
        target = self.root / 'cases.csv'
        with patch('faceguard.cases.QFileDialog.getSaveFileName', return_value=(str(target), '')):
            self.assertTrue(self.cases.exportCsv(), self.cases.message)
        text = target.read_text(encoding='utf-8-sig')
        for value in ['private-name.jpg', 'portrait.jpg', str(self.root), 'heatmap']:
            self.assertNotIn(value, text)
        with target.open(encoding='utf-8-sig', newline='') as stream:
            line, = csv.DictReader(stream)
        self.assertEqual(line['案例编号'], row['code'])
        self.assertEqual(line['检测框（像素 x y w h）'], '2 3 12 17')
        self.assertEqual((line['评测许可'], line['训练许可']), ('允许', '未授权'))
        self.assertIn('盲标', line['说明'])
        for key in ('核实依据或备注', '场景标签', '同源组', '来源与抽样说明'):
            self.assertTrue(line[key].startswith("'"), line[key])
        self.cases.setFilters(dict(permission='train'))
        self.assertFalse(self.cases.export_csv(target))
        self.assertEqual(target.read_text(encoding='utf-8-sig'), text)
        self.cases.setFilters({})
        self.assertFalse(self.cases.export_csv(self.path))
        self.assertEqual(self.path.read_bytes(), b'not decoded by review')

    def test_common_paths_in_free_text_are_redacted(self):
        for path in [r'D:\secret folder\a.jpg', r'\\server\private\photo.jpg',
                     '/home/user/photos/x.jpg', 'file:///D:/secret/a.png']:
            self.assertEqual(redact_paths('原片 ' + path), '原片 ［路径已隐藏］')

    def candidate(self, key, group='family1'):
        self.assertTrue(self.cases.save(key, dict(pool='candidate', allowEval=True,
                                                 source='抽样', group=group)))

    def test_blind_requires_explicit_permission_complete_provenance_and_current_filters(self):
        key = self.add()['id']
        self.assertFalse(self.cases.startBlind())
        self.assertTrue(self.cases.save(key, dict(pool='candidate', allowTrain=True)))
        self.assertFalse(self.cases.blindCount)
        self.assertTrue(self.cases.save(key, dict(allowEval=True)))
        self.assertFalse(self.cases.blindCount)
        self.candidate(key)
        self.cases.setFilters({'kind': 'video'})
        self.assertFalse(self.cases.startBlind())
        self.cases.setFilters({})
        self.assertEqual(self.cases.blindCount, 1)
        self.assertTrue(self.cases.startBlind())
        self.assertEqual(self.cases.blindKind, 'image')
        self.assertEqual(Path(self.cases.blindUrl.toLocalFile()), self.path)
        self.assertTrue(self.cases.save(key, dict(allowEval=False)))
        self.assertTrue(self.cases.blindUrl.isEmpty())
        self.assertFalse(self.cases.saveBlind('无脸', ''))
        self.assertFalse(self.cases.startBlind())
        self.assertNotIn('second', self.review.note['case'])

    def test_blind_conflicts_and_repeated_family_do_not_create_extra_votes(self):
        first = self.add()
        self.candidate(first['id'])
        self.assertTrue(self.review.saveNote('不确定', 'pending', '', {}, -1, -1))
        self.assertFalse(self.cases.blindCount)
        second = self.cases.rows[0]
        self.candidate(second['id'])
        self.assertEqual(self.cases.blindCount, 1)
        self.assertTrue(self.cases.startBlind())
        self.assertFalse(self.cases.saveBlind('其他', ''))
        self.assertFalse(self.cases.saveBlind('无脸', 'x' * 501))
        self.assertTrue(self.cases.saveBlind('无脸', '未见可识别的脸'))
        self.assertFalse(self.cases.blindCount)
        self.assertFalse(self.cases.blindTotal)
        self.assertFalse(self.cases.startBlind())
        self.assertTrue(self.cases.save(second['id'], dict(scene='多次复查', allowEval=False)))
        self.assertEqual(self.review.note['case']['second']['opinion'], '无脸')
        self.assertEqual(self.review.note['opinion'], '不确定')
        self.assertEqual(self.review.note['status'], 'pending')
        self.assertEqual(json.loads(self.history.get(self.identifier)['result_json']), self.result)
        self.cases.setFilters({'issue': 'false_positive'})
        self.assertEqual(self.cases.blindCount, 0)

    def test_blind_queue_saves_one_opinion_then_advances_and_can_stop(self):
        self.candidate(self.add()['id'])
        video = self.root / 'other.avi'
        video.write_bytes(b'temporary video source')
        stat = video.stat()
        record = self.history.add(video, 'video', 'MJPG')
        batch = self.history.set_result(record, dict(source_signature=dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns)))
        self.history.set_reviews(record, batch, [dict(self.review.note, id='video-opinion',
                                 case=dict(self.review.note['case'], group='family2'))])
        self.cases.refresh()
        self.assertTrue(self.cases.startBlind())
        self.assertEqual((self.cases.blindTotal, self.cases.blindIndex, self.cases.blindKind), (2, 1, 'video'))
        self.assertTrue(self.cases.saveBlind('无法确认', '依据不足'))
        self.assertEqual((self.cases.blindTotal, self.cases.blindIndex, self.cases.blindKind), (2, 2, 'image'))
        self.cases.stopBlind()
        self.assertTrue(self.cases.blindUrl.isEmpty())
        restored = CaseLibrary(self.history, self.review)
        self.assertEqual(restored.rows[0]['secondReason'], '依据不足')
        self.assertEqual(restored.blindCount, 1)
        self.assertTrue(restored.startBlind())
        self.path.write_bytes(b'changed')
        self.assertFalse(restored.saveBlind('疑似生成', ''))
        self.assertTrue(restored.blindUrl.isEmpty())
        self.assertFalse(restored.startBlind())
        self.assertNotIn('second', self.history.get(self.identifier)['reviews'][0]['case'])
