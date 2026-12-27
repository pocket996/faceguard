"""Checkpoint isolation and atomicity using temporary databases only."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard import backup
from faceguard.history import HistoryStore
from faceguard.local_data import SessionHistory


def note(name):
    return dict(id=name, title='人工意见', opinion='无法确认', kind='feedback',
                status='pending', frame=-1, detail=-1)


def progress(batch):
    names = ('z', 'a', '2', '10', '末项')
    actions = (None, 'pending', 'verified', 'insufficient', 'skipped')
    return dict(token='checkpoint-v1', started='2026-12-01T16:07:00+08:00',
                actions={batch + '/' + key: action for key, action in zip(names, actions)},
                current=batch + '/z')


class RoundStorageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = HistoryStore(self.root / 'history.db')
        self.record, self.batch = self.add_notes(self.store, 'first.jpg')
        self.state = progress(self.batch)

    def add_notes(self, store, name):
        record = store.add(self.root / name, 'image', 'JPG')
        batch = store.set_result(record, {'media_type': 'image', 'faces': 0})
        store.set_reviews(record, batch, [note(n) for n in ('z', 'a', '2', '10', '末项')])
        return record, batch

    def test_legacy_database_order_and_private_fields(self):
        before = self.store.get(self.record)
        with self.store.connect() as db:
            db.execute('DROP TABLE review_round')
        migrated = HistoryStore(self.store.path)
        self.assertIsNone(migrated.load_round())
        migrated.store_round(dict(self.state, query='私密搜索', draft='未保存草稿'), '')
        restored = HistoryStore(self.store.path)
        self.assertEqual(restored.get(self.record), before)
        self.assertEqual(restored.load_round(), self.state)
        self.assertEqual(list(restored.load_round()['actions']), list(self.state['actions']))
        with restored.connect() as db:
            row = str(tuple(db.execute('SELECT * FROM review_round').fetchone()))
        self.assertNotIn('私密搜索', row)
        self.assertNotIn('未保存草稿', row)

    def test_temporary_history_is_independent_and_clear_removes_checkpoint(self):
        session = SessionHistory()
        self.addCleanup(session.close)
        self.store.store_round(self.state, '')
        self.assertIsNone(session.load_round())
        _, batch = self.add_notes(session, 'temporary.jpg')
        session.store_round(progress(batch), '')
        self.assertEqual(session.load_round(), progress(batch))
        session.clear()
        self.assertIsNone(session.load_round())
        self.assertEqual(self.store.load_round(), self.state)
        self.store.clear()
        self.assertIsNone(self.store.load_round())

    def test_simultaneous_writers_and_stale_clear(self):
        self.store.store_round(self.state, '')
        start = Barrier(2)

        def save(token):
            start.wait(timeout=5)
            try:
                self.store.store_round(dict(self.state, token=token), self.state['token'])
            except ValueError as error:
                self.assertIn('进度已变化', str(error))
                return None
            return token

        with ThreadPoolExecutor(max_workers=2) as pool:
            saved = list(filter(None, pool.map(save, ('version-A', 'version-B'))))
        self.assertEqual(saved, [self.store.load_round()['token']])
        with self.assertRaisesRegex(ValueError, '进度已变化'):
            self.store.store_round(None, self.state['token'])
        self.store.store_round(None, saved[0])
        with self.assertRaisesRegex(ValueError, '进度已变化'):
            self.store.store_round(self.state, saved[0])
        self.assertIsNone(self.store.load_round())

    def test_clear_and_delete_roll_back_if_checkpoint_cannot_be_removed(self):
        self.store.store_round(self.state, '')
        with self.store.connect() as db:
            db.execute('''CREATE TRIGGER block_clear BEFORE DELETE ON review_round
                          BEGIN SELECT RAISE(ABORT, 'interrupted'); END''')
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.clear()
        with self.assertRaises(sqlite3.IntegrityError):
            self.store.delete(self.record)
        self.assertEqual(self.store.load_round(), self.state)
        self.assertEqual(self.store.get(self.record)['reviews'][0], note('z'))

    def test_note_and_checkpoint_commit_or_rollback_together(self):
        self.store.store_round(self.state, '')
        new = dict(self.state, token='v2', current=self.batch + '/a',
                   actions={**self.state['actions'], self.batch + '/z': 'verified'})
        args = (self.record, self.batch, note('z'), {}, 'verified', '核对完毕')
        with self.assertRaisesRegex(ValueError, '进度已变化'):
            self.store.update_case(*args, round_change=(new, 'stale'))
        self.assertEqual(self.store.get(self.record)['reviews'][0], note('z'))
        self.assertEqual(self.store.load_round(), self.state)
        saved = self.store.update_case(*args, round_change=(new, self.state['token']))
        self.assertEqual(saved['status'], 'verified')
        self.assertEqual(self.store.get(self.record)['reviews'][0], saved)
        self.assertEqual(self.store.load_round(), new)
        with self.assertRaisesRegex(ValueError, '意见已变化'):
            self.store.update_case(*args, round_change=(None, 'v2'))
        self.assertEqual(self.store.load_round(), new)

    def test_missing_items_retained_until_last_related_note_is_gone(self):
        other, batch = self.add_notes(self.store, 'other.jpg')
        self.add_notes(self.store, 'unrelated.jpg')
        self.state['actions'][batch + '/z'] = None
        self.store.store_round(self.state, '')
        self.store.delete(self.record)
        self.assertEqual(self.store.load_round(), self.state)
        self.store.set_reviews(other, batch, [note('z')])
        self.assertEqual(self.store.load_round(), self.state)
        self.store.set_reviews(other, batch, [note('a')])
        self.assertIsNone(self.store.load_round())
        with self.assertRaisesRegex(ValueError, '全部删除'):
            self.store.store_round(self.state, '')
        self.assertIsNone(self.store.load_round())
        self.store.store_round(progress(batch), '')
        self.store.delete(other)
        self.assertIsNone(self.store.load_round())

    def test_invalid_state_never_replaces_previous_version(self):
        self.store.store_round(self.state, '')
        for changes in (dict(token=''), dict(actions={}), dict(current='missing'),
                        dict(actions={self.state['current']: '草稿'}),
                        dict(actions={**self.state['actions'], 'bad': None})):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.store.store_round({**self.state, 'token': 'new', **changes}, self.state['token'])
        self.assertEqual(self.store.load_round(), self.state)

    def test_invalid_saved_actions_or_position_raise_safe_value_errors(self):
        self.store.store_round(self.state, '')
        valid = json.dumps(self.state['actions'])
        for actions, current, started in (
                (valid, 'missing', 'time'), (valid, '', '   '), ('[]', '', 'time'),
                ('{"x/y":"invalid"}', '', 'time'), ('{"x/y":{}}', '', 'time'),
                ('{"x/y":null,"x/y":"verified"}', '', 'time'),
                ('{"no-id":null}', '', 'time'), ('{"a/":null}', '', 'time'),
                ('{"private-content"', '', 'time')):
            with self.store.connect() as db:
                db.execute('UPDATE review_round SET actions_json=?, current=?, started=?',
                           (actions, current, started))
            with self.subTest(actions=actions), self.assertRaisesRegex(ValueError, '本轮复核'):
                self.store.load_round()
        # Even damaged state cannot prevent deleting its associated local record.
        self.store.delete(self.record)
        self.assertIsNone(self.store.load_round())

    def test_backup_excludes_checkpoint_and_failed_restore_preserves_it(self):
        self.store.store_round(self.state, '')
        path = self.root / 'history.fgbackup'
        digest = backup.create_backup(self.store, path)['sha256']
        self.store.set_category(self.record, '当前分类')
        read = backup._read

        def fail_after_import(stream, database=None):
            result = read(stream, database)
            if database is not None:
                raise sqlite3.OperationalError('simulated interruption')
            return result

        with patch.object(backup, '_read', fail_after_import), self.assertRaises(backup.BackupError):
            backup.restore_backup(self.store, path, digest)
        self.assertEqual(self.store.load_round(), self.state)
        self.assertEqual(self.store.get(self.record)['category'], '当前分类')
        result = backup.restore_backup(self.store, path, digest)
        self.assertIsNone(self.store.load_round())
        self.assertEqual(self.store.get(self.record)['category'], '')
        for target in (path, Path(result['safety_path'])):
            content = target.read_text(encoding='utf-8')
            self.assertNotIn(self.state['token'], content)
            self.assertNotIn(self.state['started'], content)
            tables = {json.loads(line)['table'] for line in content.splitlines()[1:-1]}
            self.assertEqual(tables, {'records', 'detection_batches', 'review_notes'})


if __name__ == '__main__':
    unittest.main()
