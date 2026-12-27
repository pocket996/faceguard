"""Only temporary history stores. No application settings, media decoder or model."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard import backup
from faceguard.backup import BackupError, create_backup, preview_backup, restore_backup
from faceguard.history import HistoryStore


def snapshot(store):
    """Compare exact column values, including opaque legacy/extension fields."""
    with store.connect() as db:
        return {name: [tuple(r) for r in db.execute(f'SELECT * FROM {name} ORDER BY 1,2')]
                for name in ('records', 'detection_batches', 'review_notes')}


def package(lines):
    body = b''.join((json.dumps(entry, ensure_ascii=False) + '\n').encode() for entry in lines)
    return body + json.dumps({'checksum': sha256(body).hexdigest()}).encode() + b'\n'


class BackupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.store = HistoryStore(self.root / 'sample.db')
        self.media = self.root / '原片.png'
        self.media.write_bytes(b'raw image content must not be copied')
        self.key = self.store.add(self.media, 'image', 'PNG')
        self.store.set_favorite(self.key, True)
        self.store.set_category(self.key, '自行复核')
        self.store.set_result(self.key, {'score': .3})
        self.prediction = dict(
            path=str(self.media),
            media_type='image', task='photo_dual', faces=1,
            source_signature={'size': 8, 'mtime_ns': 1700000000000000000},
            results={'generation': dict(decision='suspected_generation', face_results=[
                dict(face_id=1, score=.9, threshold=.5, decision='suspected_generation',
                     bbox=[10, 20, 90, 100], detected_bbox=[14, 22, 65, 70],
                     heatmap={'grid': [[0.2, 0.8], [0.3, 0.4]]})])})
        batch = self.store.set_result(self.key, self.prediction, 'partial', new_batch=True)
        note = dict(id='opinion', title='复核意见', opinion='疑似误报', kind='feedback',
                    status='verified', reason="经核对\n'; DROP TABLE records; --",
                    frame=-1, detail=0, task='generation', face_id=1,
                    case=dict(scene='暗光', group='g1', source='原片', stage='followup',
                              allowTrain=False, allowEval=True, pool='regression',
                              second={'opinion': '无法确认', 'reason': '亮度过低'}))
        manual = dict(id='manual', title='人工框', kind='manual', opinion='疑似漏脸',
                      status='pending', detail=-1, frame=-1, rect=dict(x=.2, y=.2, w=.2, h=.3))
        self.store.set_reviews(self.key, batch, [note, manual])
        self.store.set_read_keys(self.key, batch, ['frame:1', 'track:2'])
        self.store.add(self.root / '待处理.mp4', 'video', 'MP4')
        self.target = self.root / '备份.fgbackup'
        self.preview = create_backup(self.store, self.target)
        self.lines = [json.loads(s) for s in self.target.read_bytes().splitlines()[:-1]]

    def test_roundtrip_exact_rows_and_recover_pre_restore_state(self):
        expected = snapshot(self.store)
        self.assertNotIn(self.media.read_bytes(), self.target.read_bytes())
        self.assertEqual(preview_backup(self.target), self.preview)
        self.assertEqual(self.preview['sha256'], sha256(self.target.read_bytes()).hexdigest())
        self.assertEqual([self.preview[k] for k in ('records', 'batches', 'reviews', 'favorites')],
                         [2, 2, 2, 1])
        self.store.clear()
        self.store.add(self.root / 'other.jpg', 'image', 'JPG')
        old = snapshot(self.store)
        result = restore_backup(self.store, self.target, self.preview['sha256'])
        self.assertEqual(snapshot(self.store), expected)
        rescue = Path(result['safety_path'])
        self.assertEqual(rescue.parent, self.root)
        self.assertEqual(preview_backup(rescue)['records'], 1)
        restore_backup(self.store, rescue, preview_backup(rescue)['sha256'])
        self.assertEqual(snapshot(self.store), old)
        self.assertEqual(self.media.read_bytes(), b'raw image content must not be copied')

    def test_video_observations_supplement_and_absent_media_roundtrip(self):
        store = HistoryStore(self.root / 'video.db')
        key = store.add(self.root / 'missing.mp4', 'video', 'MP4')
        face = self.prediction['results']['generation']['face_results'][0]
        sample = dict(frame_index=22, seconds=1., faces=[face], added=True)
        batch = store.set_result(key, dict(media_type='video', observations=[sample], fps=22, faces=1))
        store.set_reviews(key, batch, [dict(id='mark', title='局部区间', status='pending',
                          kind='interval', frame=22, detail=-1, start=0., end=3., opinion='补查结果',
                          supplement=dict(kind='interval', observations=[sample]))])
        path = self.root / 'video.fgbackup'
        info = create_backup(store, path)
        restore_backup(self.store, path, info['sha256'])
        self.assertEqual(snapshot(store), snapshot(self.store))
        for changes in (dict(observations=[{'frame_index': 'bad'}]),
                        dict(review_windows=[{'track_ids': [{}]}]),
                        dict(temporal_review=[]), dict(fps='wrong')):
            with self.subTest(changes=changes):
                lines = [json.loads(s) for s in path.read_bytes().splitlines()[:-1]]
                row = lines[1]['row']
                row['result_json'] = json.dumps({**json.loads(row['result_json']), **changes})
                self.reject(lines)

    def test_windows_path_case_and_known_historical_mappings_only(self):
        from faceguard.data_locations import data_location
        from pathlib import PureWindowsPath
        for original, saved in [
                (r'E:\Media\Image.jpg', 'e:/media/IMAGE.jpg'),
                (str(data_location('ffpp') / 'clip.png'),
                 str(Path(__file__).resolve().parents[1] / 'data/raw/ffpp/clip.png'))]:
            lines = deepcopy(self.lines)
            row = next(item['row'] for item in lines if item.get('table') == 'records'
                       and item['row']['kind'] == 'image')
            row.update(file_path=original, file_name=PureWindowsPath(original).name,
                       result_json=json.dumps(dict(self.prediction, path=saved)))
            self.target.write_bytes(package(lines))
            self.assertEqual(preview_backup(self.target)['records'], 2)
            row['result_json'] = json.dumps(dict(self.prediction, path=r'E:\Other\unrelated.jpg'))
            self.reject(lines)

    def test_empty_backup_is_visible_and_still_produces_safety_file(self):
        history = HistoryStore(self.root / 'blank.db')
        output = self.root / 'empty.fgbackup'
        info = create_backup(history, output)
        self.assertEqual(info['records'], 0)
        result = restore_backup(self.store, output, info['sha256'])
        self.assertEqual(self.store.list(), [])
        self.assertEqual(preview_backup(result['safety_path'])['records'], 2)

    def test_reject_existing_files_media_and_missing_directories(self):
        for path in (self.target, self.store.path, self.media, self.root / 'missing.jpg',
                     self.root / 'no-folder' / 'x.fgbackup'):
            with self.subTest(path=path):
                before = path.read_bytes() if path.exists() else None
                with self.assertRaises(BackupError):
                    create_backup(self.store, path)
                self.assertEqual(path.read_bytes() if path.exists() else None, before)

    def test_modified_truncated_broken_or_replaced_preview_changes_nothing(self):
        data = self.target.read_bytes()
        state = snapshot(self.store)
        for content in (data[:-10], data + b'{}\n', b'not a backup', b'\xff\n',
                        data.replace(b'PNG', b'JPG'), self.store.path.read_bytes(),
                        b'{"format":"x","format":"x"}\n', b''):
            self.target.write_bytes(content)
            with self.assertRaises(BackupError):
                preview_backup(self.target)
            with self.assertRaises(BackupError):
                restore_backup(self.store, self.target, self.preview['sha256'])
        self.target.write_bytes(package(self.lines[:1]))  # Different, well-formed empty backup.
        self.assertEqual(preview_backup(self.target)['records'], 0)
        with self.assertRaisesRegex(BackupError, '预览'):
            restore_backup(self.store, self.target, self.preview['sha256'])
        self.assertEqual(state, snapshot(self.store))
        self.assertEqual(list(self.root.glob('before-restore-*')), [])

    def reject(self, lines):
        contents = package(lines)
        before = snapshot(self.store)
        self.target.write_bytes(contents)
        with self.assertRaises(BackupError):
            preview_backup(self.target)
        with self.assertRaises(BackupError):
            restore_backup(self.store, self.target, sha256(contents).hexdigest())
        self.assertEqual(snapshot(self.store), before)

    def test_checksummed_packages_still_require_valid_headers_and_links(self):
        edits = [
            (0, dict(version=999)), (0, dict(version=True)), (0, dict(extra='sql')),
            (1, dict(table='sqlite_master')), (1, dict(row=[])),
        ]
        for index, changes in edits:
            with self.subTest(changes=changes):
                bad = deepcopy(self.lines)
                bad[index].update(changes)
                self.reject(bad)
        self.reject(self.lines + self.lines[-1:])
        self.reject(self.lines[:-3])  # Current result without a live batch.
        self.reject(self.lines[:2] + self.lines[1:])
        for table, changes in [
            ('records', dict(category='A/B')), ('records', dict(favorite=True)),
            ('records', dict(favorite=2)), ('records', dict(extra='not a column')),
            ('records', dict(file_path='https://example.test/remote.jpg')),
            ('records', dict(created_at='bad')), ('records', dict(status='unknown')),
            ('detection_batches', dict(batch_no=3)), ('detection_batches', dict(record_id='missing')),
            ('detection_batches', dict(archived_json=None)),
            ('detection_batches', dict(read_keys_json='["frame:1","frame:1"]')),
            ('review_notes', dict(position=4)), ('review_notes', dict(batch_id='missing')),
            ('review_notes', dict(id='another')), ('review_notes', dict(status='pending')),
        ]:
            with self.subTest(table=table, changes=changes):
                bad = deepcopy(self.lines)
                next(r['row'] for r in bad if r.get('table') == table).update(changes)
                self.reject(bad)

    def test_invalid_inner_json_including_data_that_would_break_case_views(self):
        for payload in ('[]', 'null', '{"score":NaN}', '{"score":1e0999}', '{"score":1,"score":2}',
                        '{"results":{"generation":{"face_results":[]}}}', '{"sql":"DROP TABLE records"}',
                        '{"face_results":[{"face_id":"x"}]}', '{"media_type":"video"}'):
            with self.subTest(payload=payload):
                bad = deepcopy(self.lines)
                next(r['row'] for r in bad if r.get('table') == 'detection_batches')['archived_json'] = payload
                self.reject(bad)
        for change in (dict(detail=10), dict(frame=0), dict(case={'allowEval': 1}),
                       dict(case={'group': []}), dict(rect={'x': -2}), dict(case={'second': 'invalid'})):
            with self.subTest(note=change):
                bad = deepcopy(self.lines)
                row = next(r['row'] for r in bad if r.get('table') == 'review_notes')
                row['payload_json'] = json.dumps({**json.loads(row['payload_json']), **change})
                self.reject(bad)

    def test_limits_apply_to_export_and_preview_and_clean_up_incomplete_file(self):
        dest = self.root / 'bounded.fgbackup'
        for key, limit in [('MAX_BYTES', 160), ('MAX_LINE', 120), ('MAX_ROWS', 2)]:
            with self.subTest(limit=key), patch.object(backup, key, limit):
                with self.assertRaises(BackupError):
                    preview_backup(self.target)
                with self.assertRaises(BackupError):
                    create_backup(self.store, dest)
                self.assertFalse(dest.exists())

    def test_failed_rescue_write_does_not_begin_replacement(self):
        before = snapshot(self.store)
        with patch.object(backup.os, 'fsync', side_effect=OSError('disk full')):
            with self.assertRaises(BackupError):
                restore_backup(self.store, self.target, self.preview['sha256'])
        self.assertEqual(snapshot(self.store), before)
        self.assertEqual(list(self.root.glob('before-restore-*')), [])

    def test_different_valid_content_during_import_still_rolls_back(self):
        # Simulate an in-place change after confirmation, while writing the safety backup.
        state = snapshot(self.store)
        write = backup._snapshot

        def swap(db, path):
            info = write(db, path)
            self.target.write_bytes(package(self.lines[:1]))
            return info

        with patch.object(backup, '_snapshot', side_effect=swap):
            with self.assertRaisesRegex(BackupError, '预览'):
                restore_backup(self.store, self.target, self.preview['sha256'])
        self.assertEqual(snapshot(self.store), state)

    def test_sqlite_write_failure_after_delete_rolls_back_all_tables(self):
        self.store.add(self.root / 'new.jpg', 'image', 'new')
        before = snapshot(self.store)
        with self.store.connect() as db:
            db.execute("""CREATE TRIGGER fail_insert BEFORE INSERT ON review_notes
                          BEGIN SELECT RAISE(ABORT,'simulated constraint'); END""")
        with self.assertRaises(BackupError):
            restore_backup(self.store, self.target, self.preview['sha256'])
        self.assertEqual(snapshot(self.store), before)
        rescue, = self.root.glob('before-restore-*')
        self.assertEqual(preview_backup(rescue)['records'], 3)

    def test_writer_excluded_between_rescue_and_commit(self):
        original = backup._snapshot
        locked = []

        def check(db, path):
            info = original(db, path)
            other = sqlite3.connect(self.store.path, timeout=0)
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    other.execute('BEGIN IMMEDIATE')
                locked.append(True)
            finally:
                other.close()
            return info

        with patch.object(backup, '_snapshot', side_effect=check):
            restore_backup(self.store, self.target, self.preview['sha256'])
        self.assertEqual(locked, [True])


if __name__ == '__main__':
    unittest.main()
