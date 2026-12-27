"""Test field imports using only synthetic media and isolated SQLite files."""
from contextlib import closing, redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import import_field_cases as importer
from faceguard.app import AppController
from faceguard.history import HistoryStore


class FieldImportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source, self.db = self.root / 'input.jsonl', self.root / 'trial.sqlite3'
        self.backups = self.root / 'backups'
        self.photo = self.root / '临时图像.png'
        Image.new('RGB', (100, 120), 'gray').save(self.photo)
        stat = self.photo.stat()
        result = dict(path=str(self.photo), media_type='image', task='whole_face_generation',
                      decision='suspected_generation', faces=1,
                      source_signature=dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns),
                      face_results=[dict(face_id=1, bbox=[10, 15, 90, 95], detected_bbox=[20, 25, 60, 65],
                                         score=.76, threshold=.5, decision='suspected_generation')])
        notes = [dict(title='人脸 #1 · 疑似误报', kind='feedback', opinion='疑似误报',
                      detail=0, frame=-1, reason='待核验', case={'source': '模拟数据'}),
                 dict(title='人工补标', kind='manual', detail=-1, frame=-1,
                      rect=dict(x=.1, y=.2, w=.4, h=.4), opinion='疑似漏脸', issue='missed_face')]
        self.item = dict(sample_id='sample-01', path=str(self.photo), result=result, notes=notes)
        self.write(self.item)

    def write(self, *items):
        self.source.write_text(''.join(json.dumps(i, ensure_ascii=False) + '\n' for i in items), encoding='utf-8-sig')

    def run_import(self, apply=True):
        return importer.import_cases(self.source, self.db, apply=apply, backup_dir=self.backups)

    def legacy(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('''CREATE TABLE records(id TEXT PRIMARY KEY, file_path TEXT, file_name TEXT,
                          kind TEXT, metadata TEXT, created_at TEXT, status TEXT, result_json TEXT)''')
            db.execute("INSERT INTO records VALUES('old', ?, 'old.png', 'image', '', ?, 'completed', ?)",
                       (str(self.photo), '2026-01-01T12:30:46+08:00', json.dumps(self.item['result'])))
            db.execute("INSERT INTO records VALUES('pending', ?, 'x.png', 'image', '', ?, 'pending', NULL)",
                       (str(self.photo), '2026-01-02T12:30:46+08:00'))

    def test_dry_run_default_is_read_only_and_aggregate_only(self):
        out = io.StringIO()
        with patch.object(sys, 'argv', ['import', '--input', str(self.source), '--database', str(self.db)]), \
                redirect_stdout(out):
            importer.main()
        self.assertFalse(self.db.exists())
        self.assertNotIn(self.photo.name, out.getvalue())
        self.assertEqual(json.loads(out.getvalue())['new_notes'], 2)
        self.legacy()
        previous = self.db.read_bytes()
        self.assertEqual(self.run_import(apply=False)['new_records'], 1)
        self.assertEqual(self.db.read_bytes(), previous)
        self.assertFalse(self.backups.exists())

    def test_legacy_backup_migration_and_idempotent_user_edits(self):
        self.legacy()
        counts = self.run_import()
        with closing(sqlite3.connect(self.backups / counts['backup'])) as copy:
            self.assertEqual(copy.execute('SELECT COUNT(*) FROM records').fetchone()[0], 2)
            self.assertIsNone(copy.execute("SELECT name FROM sqlite_master WHERE name='review_notes'").fetchone())
        history = HistoryStore(self.db)
        self.assertEqual(history.get('old')['batch_no'], 1)
        self.assertFalse(history.get('pending')['batch_id'])
        record = history.get(importer.record_id('sample-01'))
        self.assertEqual(record['batch_id'], importer.batch_id('sample-01'))
        self.assertEqual(json.loads(record['result_json']), self.item['result'])
        notes = record['reviews']
        self.assertEqual(notes[0]['id'], importer.note_id('sample-01', 0))
        self.assertFalse(notes[0]['case']['allowEval'])
        self.assertFalse(notes[0]['case']['allowTrain'])
        self.assertEqual(notes[1]['case']['issue'], 'missed_face')
        notes[0]['reason'] = '保留后来补充的依据'
        notes[0]['case']['allowEval'] = True
        self.assertTrue(history.set_reviews(record['id'], record['batch_id'], notes[:1]))
        before = self.db.read_bytes()
        repeated = self.run_import()
        self.assertEqual((repeated['skipped'], repeated['new_records'], repeated['new_notes']), (1, 0, 0))
        self.assertEqual(self.db.read_bytes(), before)
        self.assertNotIn('backup', repeated)
        self.assertEqual(history.get(record['id'])['reviews'], notes[:1])
        self.assertEqual(len(history.list()), 3)

    def test_imported_case_reopens_exact_opinion_in_app_controller(self):
        self.run_import()
        controller = AppController(QSettings(str(self.root / 'prefs.ini'), QSettings.Format.IniFormat),
                                   history_path=self.db)
        self.addCleanup(controller.shutdown)
        self.assertEqual(controller.cases.total, 2)
        for row in controller.cases.rows:
            self.assertTrue(controller.reopenBatch(row['recordId'], row['batchId'], row['noteId']))
            self.assertEqual(controller.review.focusId, row['noteId'])
            if row['task'] == 'generation':
                self.assertEqual(controller.review.record['score'], .76)
            else:
                self.assertEqual(controller.review.currentNote['rect'], self.item['notes'][1]['rect'])
                self.assertFalse(controller.review.record)
        self.assertEqual(controller.historyCount, 1)

    def test_invalid_source_index_status_or_duplicate_blocks_entire_import(self):
        self.legacy()
        unchanged = self.db.read_bytes()
        for change in ('signature', 'detail', 'status', 'duplicate', 'task', 'box', 'permission'):
            with self.subTest(change=change):
                bad = deepcopy(self.item)
                bad['sample_id'] = 'bad'
                if change == 'signature':
                    bad['result']['source_signature']['size'] += 1
                if change == 'detail':
                    bad['notes'][0]['detail'] = 77
                if change == 'status':
                    bad['notes'][0].update(status='verified', reason='')
                if change == 'duplicate':
                    bad['sample_id'] = self.item['sample_id']
                if change == 'task':
                    bad['notes'][0]['task'] = 'manipulation'
                if change == 'box':
                    bad['notes'][1]['rect']['x'] = .9
                if change == 'permission':
                    bad['notes'][0]['case']['allowTrain'] = 'false'
                self.write(self.item, bad)
                with self.assertRaises(ValueError):
                    self.run_import()
                self.assertEqual(self.db.read_bytes(), unchanged)
                self.assertFalse(self.backups.exists())

    def test_failure_during_second_insert_rolls_back_schema_and_first_record(self):
        self.legacy()
        second = dict(self.item, sample_id='sample-02')
        self.write(self.item, second)
        before = self.db.read_bytes()
        original = importer._insert

        def simulated_error(db, item):
            original(db, item)
            if item['sample'] == 'sample-02':
                raise sqlite3.IntegrityError('simulated')

        with patch.object(importer, '_insert', side_effect=simulated_error):
            with self.assertRaises(sqlite3.IntegrityError):
                self.run_import()
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual(len(list(self.backups.glob('*.sqlite3'))), 1)

    def test_existing_database_requires_external_absolute_backup_directory(self):
        self.legacy()
        before = self.db.read_bytes()
        for destination in (None, Path('backups'), ROOT / 'outputs'):
            with self.assertRaises(ValueError):
                importer.import_cases(self.source, self.db, apply=True, backup_dir=destination)
        self.assertEqual(self.db.read_bytes(), before)

    def test_video_interval_and_sample_are_kept_separate(self):
        video = self.root / 'video.avi'
        video.write_bytes(b'compressed bytes for a storage test')
        stat = video.stat()
        result = dict(path=str(video), media_type='video', task='face_manipulation',
                      decision='video_results', duration_seconds=2, fps=10,
                      source_signature=dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns),
                      observations=[dict(frame_index=3, seconds=.3, faces=[])])
        notes = [dict(kind='feedback', frame=3, detail=-1, title='已查看', opinion='无异议'),
                 dict(kind='interval', frame=10, detail=-1, start=.8, end=1.2, opinion='请求复查')]
        self.write(dict(sample_id='video', result=result, path=str(video), notes=notes))
        self.run_import()
        saved = HistoryStore(self.db).get(importer.record_id('video'))
        self.assertEqual([n['frame'] for n in saved['reviews']], [3, 10])
        self.assertEqual(json.loads(saved['result_json'])['observations'], result['observations'])
