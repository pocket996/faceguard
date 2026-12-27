"""Retests, cached heatmaps and human review have separate persistence rules."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from faceguard.history import HistoryStore


class HistoryStoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'history.sqlite3'
        self.media = self.path.with_name('原片.jpg')
        self.media.write_bytes(b'original')
        self.history = HistoryStore(self.path)
        self.record = self.history.add(self.media, 'image', 'JPG')
        self.note = dict(id='issue1', status='pending', title='人脸 2 · 框偏了',
                         bbox=[5, 10, 25, 45], evidence='原片', detail_index=1)

    def test_original_database_migrates_once_and_pending_entries_stay_pending(self):
        path = self.path.with_name('legacy.sqlite3')
        payload = '{"score": 0.42, "decision": "no_generation_detected"}'
        db = sqlite3.connect(path)
        with db:
            db.execute('''CREATE TABLE records(id TEXT PRIMARY KEY, file_path TEXT, file_name TEXT,
                kind TEXT, metadata TEXT, created_at TEXT, status TEXT, result_json TEXT)''')
            db.executemany("INSERT INTO records VALUES(?,?,?,?,?,?,?,?)", [
                ('old', 'x', 'x', 'image', '', '2026-01-01T12:30:46+08:00', 'completed', payload),
                ('new', 'y', 'y', 'video', '', '2026-01-02T12:30:46+08:00', 'pending', None)])
        db.close()
        migrated = HistoryStore(path)
        saved = migrated.get('old')
        self.assertEqual(saved['result_json'], payload)
        self.assertEqual(saved['batch_no'], 1)
        self.assertEqual(migrated.get('new')['batch_id'], '')
        reopened = HistoryStore(path)
        self.assertEqual(reopened.get('old'), saved)
        self.assertEqual(len(reopened.list()), 2)
        reopened.set_result('old', {'score': .1}, new_batch=True)
        self.assertEqual(reopened.get('old', saved['batch_id'])['result_json'], payload)

    def test_only_finished_retests_advance_the_batch(self):
        for status in ('running', 'cancelled', 'failed'):
            self.history.set_result(self.record, None, status)
            self.assertEqual(self.history.list()[0]['status'], status)
            self.assertFalse(self.history.get(self.record)['batch_id'])
        first = self.history.set_result(self.record, {'score': .32}, new_batch=True)
        self.assertTrue(self.history.set_reviews(self.record, first, [self.note]))
        self.history.set_read_keys(self.record, first, ['track-2', 'track-2', 'track-4'])
        for status in ('running', 'failed', 'cancelled'):
            self.history.set_result(self.record, None, status)
            self.assertEqual(self.history.list()[0]['status'], status)
            self.assertEqual(self.history.get(self.record)['batch_id'], first)
            self.assertEqual(json.loads(self.history.get(self.record)['result_json']), {'score': .32})
        second = self.history.set_result(self.record, {'score': .45}, 'partial', new_batch=True)
        self.assertNotEqual(first, second)
        reopened = HistoryStore(self.path)
        self.assertEqual([(r['batch_no'], r['status']) for r in reopened.list()],
                         [(2, 'partial'), (1, 'completed')])
        self.assertEqual(reopened.get(self.record)['batch_id'], second)
        self.assertEqual(reopened.get(self.record)['reviews'], [])
        self.assertEqual(reopened.get(self.record)['read_keys'], [])
        self.assertEqual(reopened.get(self.record, first)['reviews'], [self.note])
        self.assertEqual(reopened.get(self.record, first)['read_keys'], ['track-2', 'track-4'])

    def test_heatmap_updates_both_latest_and_archive_without_creating_batches(self):
        first = self.history.set_result(self.record, {'score': .5})
        self.history.set_reviews(self.record, first, [self.note])
        self.assertEqual(self.history.set_result(self.record, {'heatmap': [1]}), first)
        self.assertEqual(len(self.history.list()), 1)
        second = self.history.set_result(self.record, {'score': .6}, new_batch=True)
        self.history.set_result(self.record, {'heatmap': [2]}, batch_id=first)
        self.history.set_result(self.record, {'heatmap': [3]}, batch_id=second)
        self.assertEqual(json.loads(self.history.get(self.record, first)['result_json']), {'heatmap': [2]})
        self.assertEqual(json.loads(self.history.get(self.record)['result_json']), {'heatmap': [3]})
        self.assertEqual(len(self.history.list()), 2)
        self.assertEqual(self.history.get(self.record, first)['reviews'], [self.note])

    def test_opinions_are_ordered_private_and_independent_of_read_state(self):
        batch = self.history.set_result(self.record, {'large_map': [1, 2, 3]})
        notes = [self.note, dict(self.note, id='another', status='verified', sample_result={'score': .4})]
        self.history.set_reviews(self.record, batch, notes)
        self.history.set_read_keys(self.record, batch, ['frame:1'])
        self.assertEqual(self.history.get(self.record)['reviews'], notes)
        summary = self.history.list()[0]
        self.assertNotIn('result_json', summary)
        self.assertNotIn('read_keys', summary)
        self.assertEqual(summary['reviews'], [{k: n[k] for k in ('id', 'status', 'title')} for n in notes])
        with self.assertRaises(sqlite3.IntegrityError):
            self.history.set_reviews(self.record, batch, [self.note, self.note])
        with self.assertRaises(ValueError):
            self.history.set_reviews(self.record, batch, [dict(self.note, status='invalid')])
        self.assertEqual(self.history.get(self.record)['reviews'], notes)
        self.history.set_reviews(self.record, batch, [])
        self.assertEqual(self.history.get(self.record)['reviews'], [])
        self.assertEqual(self.history.get(self.record)['read_keys'], ['frame:1'])

    def test_wrong_record_stale_writes_and_cascading_delete(self):
        other = self.history.add(self.media, 'image', 'JPG')
        batch = self.history.set_result(self.record, {'score': .6})
        self.assertIsNone(self.history.get(other, batch))
        self.assertFalse(self.history.set_reviews(other, batch, [self.note]))
        self.assertFalse(self.history.set_read_keys(other, batch, ['wrong']))
        self.assertFalse(self.history.set_result(other, {'bad': True}, batch_id=batch))
        self.assertFalse(self.history.get(other)['batch_id'])
        for record in (self.record, other):
            for i in range(2):
                current = self.history.set_result(record, {'score': i}, new_batch=True)
                self.history.set_reviews(record, current, [self.note])
                self.history.set_read_keys(record, current, ['key'])
        self.history.delete(self.record)
        self.assertFalse(self.history.set_reviews(self.record, batch, [self.note]))
        self.assertFalse(self.history.set_result(self.record, {'stale': True}, new_batch=True))
        with self.history.connect() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM review_notes').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM detection_batches').fetchone()[0], 2)
        self.history.clear()
        with self.history.connect() as db:
            for table in ('records', 'review_notes', 'detection_batches'):
                self.assertEqual(db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0], 0)
        self.assertEqual(self.media.read_bytes(), b'original')


if __name__ == '__main__':
    unittest.main()
