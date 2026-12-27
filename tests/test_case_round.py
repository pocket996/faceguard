"""Continuous review keeps a temporary selection, never a second copy of the notes."""
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.cases import CaseLibrary
from faceguard.history import HistoryStore
from faceguard.review import ReviewSession


class CaseRoundTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.store = HistoryStore(root / 'history.sqlite3')
        self.path = root / 'test.png'
        self.record = self.store.add(self.path, 'image', 'PNG')
        self.original = dict(size=25, mtime_ns=1783087312345678901)
        self.batch = self.store.set_result(self.record, dict(source_signature=self.original))
        self.notes = [
            dict(id=str(i), kind='feedback', opinion='疑似误报', title='反馈',
                 status='pending' if i < 4 else 'verified', reason='依据',
                 case=dict(scene='夜间' if i else '日间', source='相机'),
                 supplement={'protected': True})
            for i in range(5)]
        self.store.set_reviews(self.record, self.batch, self.notes)
        self.review = ReviewSession(self.store)
        self.addCleanup(self.review.shutdown)
        self.cases = CaseLibrary(self.store, self.review)
        self.addCleanup(self.cases.preview.shutdown)
        self.cases.setFilters(dict(sceneTag='tag:夜间'))

    def remaining(self):
        return [r['id'] for r in self.cases.roundInfo['rows']]

    def reopen(self):
        library = CaseLibrary(HistoryStore(self.store.path), self.review)
        self.addCleanup(lambda: library.preview.shutdown())
        return library

    def test_resume_exact_cursor_with_different_filters_and_only_pending(self):
        self.assertTrue(self.cases.startRound())
        a, b, c = self.remaining()
        self.assertTrue(self.cases.save(a, dict(stage='followup')))
        self.assertTrue(self.cases.pauseRound(c))
        self.assertFalse(self.cases.roundInfo['active'])
        restored = self.reopen()
        restored.setFilters(dict(status='verified'))
        self.assertEqual(restored.savedRound['remaining'], 2)
        self.assertFalse(restored.startRound())
        self.assertTrue(restored.resumeRound())
        self.assertEqual(restored.roundInfo['current'], c)
        self.assertEqual(restored.roundInfo['pending'], 1)
        self.assertTrue(restored.skipRound(c))
        self.assertEqual(restored.roundInfo['current'], b)
        restarted = self.reopen()
        self.assertTrue(restarted.resumeRound())
        self.assertEqual(restarted.roundInfo['current'], b)
        self.assertEqual(restarted.roundInfo['skipped'], 1)
        self.assertTrue(restarted.endRound())
        self.assertEqual(self.reopen().savedRound, {})

    def test_concurrent_cursor_change_cannot_commit_an_edit_or_erase_progress(self):
        self.cases.startRound()
        a, b, _ = self.remaining()
        other = self.reopen()
        self.assertTrue(other.resumeRound())
        self.assertTrue(other.positionRound(b))
        before = self.store.get(self.record)
        self.assertFalse(self.cases.save(a, dict(status='verified', reason='旧窗口')))
        self.assertTrue(self.cases.roundConflict)
        self.assertFalse(self.cases.prepareRoundReport())
        self.assertFalse(self.cases.endRound())
        self.assertEqual(before, self.store.get(self.record))
        self.assertEqual(self.store.load_round()['current'], b)
        self.assertTrue(self.cases.pauseRound(''))
        self.assertTrue(self.cases.resumeRound())
        self.assertEqual(self.cases.roundInfo['current'], b)
        self.assertFalse(self.cases.roundConflict)

    def test_report_preserves_positions_without_restoring_deleted_information(self):
        self.cases.startRound()
        a, b, c = self.remaining()
        before = self.cases.roundReportRows()
        self.cases.skipRound(a)
        self.cases.save(b, dict(status='verified', reason='私人意见'))
        self.store.set_reviews(self.record, self.batch, self.notes[:2])
        restored = self.reopen()
        self.assertTrue(restored.resumeRound())
        self.assertEqual(restored.roundInfo['current'], c)
        self.assertEqual(restored.roundInfo['unavailable'], 2)
        after = restored.roundReportRows()
        self.assertEqual([r['code'] for r in before], [r['code'] for r in after])
        self.assertEqual([r['action'] for r in after], ['unavailable', 'unavailable', 'remaining'])
        self.assertFalse(after[0]['issueLabel'] or after[1]['kindLabel'])
        self.assertFalse(any(value in str(after) for value in ('私人意见', '夜间', 'test.png', self.batch)))

    def test_read_failure_does_not_treat_the_round_as_completed_or_allow_early_end(self):
        self.assertTrue(self.cases.startRound())
        keys = self.remaining()
        saved = self.store.load_round()
        for method in ('case_entries', 'load_round'):
            with self.subTest(method=method), patch.object(self.store, method, side_effect=sqlite3.OperationalError()):
                self.assertFalse(self.cases.prepareRoundReport())
                self.assertTrue(self.cases.readError and self.cases.roundConflict)
                self.assertEqual(self.remaining(), keys)
                self.assertEqual(self.cases.roundReportRows(), [])
                self.assertFalse(self.cases.endRound())
                self.assertFalse(self.cases.skipRound(keys[0]))
                self.assertFalse(self.cases.save(keys[0], dict(stage='followup')))
                self.assertTrue(self.cases.pauseRound(''))
                self.assertFalse(self.cases.resumeRound())
                self.assertFalse(self.cases.savedRound)
                self.assertIn('读取失败', self.cases.message)
            self.assertEqual(self.store.load_round(), saved)
            self.assertTrue(self.cases.resumeRound())
            self.assertFalse(self.cases.readError or self.cases.roundConflict)
            self.assertEqual(self.remaining(), keys)

    def test_interrupted_checkpoint_write_keeps_cursor_and_saved_summary(self):
        self.cases.startRound()
        a, b, c = self.remaining()
        saved = self.store.load_round()
        with patch.object(self.store, 'store_round', side_effect=sqlite3.OperationalError()):
            self.assertFalse(self.cases.pauseRound(b))
            self.assertFalse(self.cases.skipRound(a))
            self.assertFalse(self.cases.endRound())
        self.assertEqual(saved, self.store.load_round())
        self.assertEqual(self.remaining(), [a, b, c])
        self.assertEqual(self.cases.roundInfo['current'], a)
        self.assertTrue(self.cases.error)

    def test_completed_round_can_be_exported_after_restart_until_explicit_end(self):
        self.cases.startRound()
        keys = self.remaining()
        for key in keys:
            self.cases.skipRound(key)
        restored = self.reopen()
        self.assertEqual(restored.savedRound['remaining'], 0)
        self.assertTrue(restored.resumeRound())
        self.assertTrue(restored.prepareRoundReport())
        report = restored.roundReport
        self.assertEqual(report.summary['total'], 3)
        self.assertEqual([r['remainingIndex'] for r in report.details('疑似误报')], [-1, -1, -1])
        with patch('faceguard.round_export.QFileDialog.getSaveFileName', return_value=('', '')):
            self.assertFalse(report.save('pdf'))
        self.assertFalse(report.busy or report.error)
        self.assertTrue(restored.revisitSkipped())
        self.assertEqual(len(restored.roundInfo['rows']), 3)
        self.assertEqual(restored.roundInfo['current'], keys[0])

    def test_snapshot_excludes_verified_hidden_and_later_additions(self):
        self.assertTrue(self.cases.startRound())
        self.assertFalse(self.cases.startRound())
        self.assertFalse(self.cases.startBlind())
        initial = self.remaining()
        self.assertEqual(initial, [self.batch + '/' + str(i) for i in (3, 2, 1)])
        other = self.store.set_result(self.record, {}, new_batch=True)
        self.store.set_reviews(self.record, other, self.notes)
        self.cases.refresh()
        self.assertEqual(self.remaining(), initial)
        self.assertFalse(self.cases.skipRound(other + '/1'))
        self.assertFalse(self.cases.save(self.batch + '/0', {'stage': 'followup'}))
        self.cases.endRound()
        self.assertTrue(self.cases.startRound())
        self.assertEqual(self.remaining()[3:], initial)
        self.assertEqual(len(self.remaining()), 6)

    def test_status_filter_advancement_preserves_evidence_and_skip_is_read_only(self):
        self.cases.setFilters(dict(status='pending', query='夜间'))
        self.cases.startRound()
        started = self.cases.roundInfo['started']
        a, b, c = self.remaining()
        before = self.store.get(self.record, self.batch)
        self.assertTrue(self.cases.skipRound(b))
        self.assertEqual(before, self.store.get(self.record, self.batch))
        self.assertFalse(self.cases.skipRound(b))
        self.assertFalse(self.cases.save(b, {'stage': 'archived'}))
        self.assertTrue(self.cases.save(a, dict(status='verified', reason='核对了原片')))
        self.assertEqual(self.remaining(), [c])
        self.assertEqual([r['id'] for r in self.cases.rows], [b, c])
        self.assertTrue(self.cases.save(c, dict(status='insufficient')))
        self.assertEqual(self.cases.roundInfo, dict(active=True, rows=[], total=3, current='', started=started, verified=1,
                                                  pending=0, skipped=1, insufficient=1, unavailable=0))
        after = self.store.get(self.record, self.batch)
        self.assertEqual(after['result_json'], before['result_json'])
        self.assertEqual(after['reviews'][3]['supplement'], {'protected': True})
        self.assertEqual(after['reviews'][2], before['reviews'][2])
        self.cases.endRound()
        self.assertEqual([r['id'] for r in self.cases.rows], [b])
        self.cases.startRound()
        self.assertEqual(self.remaining(), [b])

    def test_pending_saves_leave_round_but_do_not_imply_verification(self):
        self.cases.startRound()
        key = self.remaining()[0]
        self.assertTrue(self.cases.save(key, dict(scene='日间')))
        self.assertNotIn(key, self.remaining())
        self.assertEqual(self.cases.roundInfo['pending'], 1)
        self.assertEqual(self.cases.roundInfo['verified'], 0)
        self.cases.resetView()
        self.assertFalse(self.cases.roundInfo['active'])
        self.assertEqual(len(self.cases.rows), 5)
        self.assertEqual(next(r['status'] for r in self.cases.rows if r['id'] == key), 'pending')

    def test_validation_or_write_failure_keeps_current_case(self):
        self.cases.startRound()
        initial = self.remaining()
        self.assertFalse(self.cases.save(initial[0], dict(status='verified', reason=' ')))
        with patch.object(self.store, 'update_case', side_effect=sqlite3.OperationalError()):
            self.assertFalse(self.cases.save(initial[0], dict(status='insufficient')))
        self.assertEqual(self.remaining(), initial)
        self.assertEqual(self.cases.roundInfo['insufficient'], 0)

    def test_retry_with_old_form_cannot_overwrite_another_edit(self):
        self.cases.startRound()
        row = self.cases.roundInfo['rows'][0]
        key = row['id']
        other = CaseLibrary(self.store, self.review)
        self.addCleanup(lambda: other.preview.shutdown())
        self.assertTrue(other.save(key, dict(source='已更新来源')))
        for _ in range(2):
            self.assertFalse(self.cases.save(key, dict(source=row['source']), row['revision']))
        latest = self.cases.roundInfo['rows'][0]
        self.assertEqual(latest['source'], '已更新来源')
        self.assertTrue(self.cases.save(key, dict(reason='已补充'), latest['revision']))
        self.assertEqual(self.store.get(self.record)['reviews'][3]['case']['source'], '已更新来源')

    def test_revisit_only_skipped_items_that_are_still_pending(self):
        self.cases.startRound()
        a, b, c = self.remaining()
        self.cases.skipRound(a)
        self.cases.save(b, dict(stage='followup'))
        self.cases.skipRound(c)
        self.store.set_reviews(self.record, self.batch, self.store.get(self.record)['reviews'][:3])
        self.assertTrue(self.cases.revisitSkipped())
        self.assertEqual(self.remaining(), [c])
        self.assertEqual(self.cases.roundInfo['total'], 3)
        self.assertFalse(self.cases.revisitSkipped())

    def test_deleted_or_changed_cases_do_not_count_as_saved(self):
        self.cases.startRound()
        key = self.remaining()[0]
        self.store.set_reviews(self.record, self.batch, self.notes[:2])
        self.assertFalse(self.cases.save(key, {'status': 'insufficient'}))
        self.assertEqual(self.cases.roundInfo['unavailable'], 2)
        self.assertEqual(len(self.remaining()), 1)
        self.store.delete(self.record)
        self.cases.refresh()
        self.assertEqual(self.remaining(), [])
        self.assertEqual(self.cases.roundInfo['unavailable'], 3)
        self.cases.endRound()
        self.assertFalse(self.cases.startRound())

    def test_preview_respects_archived_batch_and_ignores_deleted_note(self):
        key = self.cases.rows[0]['id']
        other = self.store.set_result(self.record, dict(source_signature={'size': 1}), new_batch=True)
        self.store.set_reviews(self.record, other, self.notes)
        with patch.object(self.cases.preview, 'show') as show:
            self.cases.previewCase(key)
            self.assertEqual(show.call_args.args[:2], (self.path, self.original))
            self.assertEqual(show.call_args.args[2]['id'], key.split('/')[1])
            self.store.set_reviews(self.record, self.batch, [])
            self.cases.previewCase(key)
            self.assertEqual(show.call_count, 1)
            self.assertTrue(self.cases.preview.hint)
            self.assertTrue(self.cases.preview.url.isEmpty())
