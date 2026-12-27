"""Temporary stores only. Exercise session boundaries and the full restore controller."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.app import AppController
from faceguard.backup import create_backup, preview_backup
from faceguard.local_data import inspect_sources, relink_source


def seed(ctrl, path, tag='基础分类'):
    store = ctrl.history
    rid = store.add(path, 'image', 'PNG')
    stat = path.stat()
    result = dict(path=str(path), media_type='image', task='photo_dual', faces=1,
                  source_signature=dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns),
                  results=dict(generation=dict(decision='suspected_generation', face_results=[
                      dict(face_id=1, bbox=[5,5,30,30], detected_bbox=[5,5,30,30],
                           decision='suspected_generation', score=.75, threshold=.6)])))
    first = store.set_result(rid, result)
    latest = store.set_result(rid, result, new_batch=True)
    store.set_favorite(rid, True)
    store.set_category(rid, tag)
    note = dict(id='review-'+rid, opinion='疑似误报', status='pending', frame=-1, detail=0,
                kind='feedback', task='generation', title='核对生成结论', reason=tag)
    store.set_reviews(rid, latest, [note])
    store.set_read_keys(rid, latest, ['p1'])
    ctrl.historyChanged.emit()
    return rid, first, latest


class LocalDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gui = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root/'临时照片.png'
        Image.new('RGB',(128,130),'teal').save(self.path)
        self.ctrl = AppController(QSettings(str(self.root/'test.ini'),QSettings.IniFormat))
        self.addCleanup(self.ctrl.shutdown)
        self.data = self.ctrl.localData
        self.store = self.ctrl.history
        self.key, self.first, self.batch = seed(self.ctrl, self.path)
        self.target = self.root/'copy.fgbackup'

    def done(self):
        deadline = time.monotonic()+10
        while self.data.busy and time.monotonic()<deadline:
            QTest.qWait(20)
            time.sleep(.005)
        self.assertFalse(self.data.busy)

    def test_session_memory_isolated_in_both_directions(self):
        original = self.store.path.read_bytes()
        self.ctrl.taskQueue.add_files([self.path])
        self.ctrl.library.toggleBatch(self.key,self.first)
        self.assertTrue(self.data.switchMode())
        self.assertTrue(self.data.temporary)
        self.assertEqual((self.ctrl.historyCount,self.ctrl.cases.total,self.ctrl.taskQueue.count),(0,0,0))
        self.assertFalse(self.ctrl.library.selected)
        session = self.ctrl.history
        self.assertIs(self.ctrl.review.history,session)
        self.assertIs(self.ctrl.cases.history,session)
        with session.connect() as db:
            self.assertEqual(db.execute('PRAGMA database_list').fetchone()['file'],'')
        tmp,*_ = seed(self.ctrl,self.path,'只在临时库')
        self.assertEqual(self.ctrl.cases.total,1)
        self.assertFalse(self.data.begin('backup',self.target))
        self.assertFalse(self.target.exists())
        self.assertTrue(self.data.switchMode())
        self.assertFalse(self.data.temporary)
        self.assertIs(self.ctrl.history,self.store)
        self.assertIsNone(self.store.get(tmp))
        self.assertEqual(self.store.path.read_bytes(),original)
        self.assertEqual(self.data.counts,dict(records=1,batches=2,reviews=1,favorites=1))
        self.assertNotIn('只在临时库',str(self.ctrl.cases.rows))

    def test_snapshot_preview_cancel_commit_and_recover(self):
        self.assertTrue(self.data.begin('backup',self.target))
        self.assertFalse(self.data.switchMode())
        self.ctrl.clearHistory()
        self.assertIsNotNone(self.store.get(self.key))
        self.done()
        self.assertFalse(self.data.error,self.data.message)
        self.ctrl.clearHistory()
        self.assertEqual(self.ctrl.historyCount,0)
        self.data.begin('preview',self.target)
        self.done()
        self.assertEqual(self.data.preview['records'],1)
        self.assertNotIn('path',self.data.preview)
        self.data.discardPreview()
        self.data.confirmRestore()
        self.assertFalse(self.data.busy)
        self.assertEqual(self.ctrl.historyCount,0)
        self.assertTrue(self.ctrl.load_file(self.path))
        self.ctrl.taskQueue.add_files([self.path])
        self.data.begin('preview',self.target)
        self.done()
        self.data.confirmRestore()
        self.done()
        self.assertFalse(self.data.error,self.data.message)
        self.assertEqual((self.ctrl.fileName,self.ctrl.taskQueue.count),('',0))
        self.assertEqual((self.ctrl.historyCount,self.ctrl.cases.total),(2,1))
        self.assertEqual(self.store.get(self.key)['read_keys'],['p1'])
        self.assertFalse(self.data.preview)
        safety=self.root/self.data.lastFile
        self.assertEqual(preview_backup(safety)['batches'],0)
        self.data.begin('preview',safety)
        self.done()
        self.data.confirmRestore()
        self.done()
        self.assertEqual((self.ctrl.historyCount,self.ctrl.cases.total),(1,0))

    def test_failed_restore_preserves_current_selection_and_queue(self):
        create_backup(self.store,self.target)
        self.ctrl.taskQueue.add_files([self.path])
        self.ctrl.library.toggleBatch(self.key,self.first)
        self.data.begin('preview',self.target)
        self.done()
        self.target.write_text('invalid', encoding='utf8')
        self.data.confirmRestore()
        self.done()
        self.assertTrue(self.data.error)
        self.assertEqual(len(self.ctrl.library.selected),1)
        self.assertEqual((self.ctrl.taskQueue.count,self.ctrl.cases.total),(1,1))
        self.assertFalse(self.data.preview)

    def test_scan_and_relink_rewrites_only_reference_across_existing_batches(self):
        old = self.store.get(self.key)
        self.assertFalse(inspect_sources(self.store)['issues'])
        moved = self.root/'新位置.png'
        self.path.rename(moved)
        self.data.checkFiles()
        self.done()
        self.assertEqual(self.data.checked,1)
        self.assertTrue(self.data.issues[0]['canRelink'])
        wrong = self.root/'不同.png'
        Image.new('RGB',(40,40)).save(wrong)
        with patch('faceguard.app.QFileDialog.getOpenFileName',return_value=(str(wrong),'')):
            self.assertFalse(self.ctrl.relinkRecord(self.key,self.first))
        self.assertEqual(self.store.get(self.key),old)
        with patch('faceguard.app.QFileDialog.getOpenFileName',return_value=(str(moved),'')):
            self.data.reconnect(self.key,self.batch)
        self.done()
        self.assertFalse(self.data.issues)
        before = json.loads(old['result_json'])
        for batch in (self.first,self.batch):
            row=self.store.get(self.key,batch)
            self.assertEqual(row['file_path'],str(moved.resolve()))
            self.assertEqual(json.loads(row['result_json']),dict(before,path=str(moved.resolve())))
        self.assertEqual(create_backup(self.store,self.target)['reviews'],1)
        self.assertEqual(self.store.get(self.key)['reviews'],old['reviews'])

    def test_scan_distinguishes_changed_missing_and_network_paths(self):
        stat=self.path.stat()
        os.utime(self.path,ns=(stat.st_atime_ns,stat.st_mtime_ns+10_000_000_000))
        self.assertIn('变化',inspect_sources(self.store)['issues'][0]['reason'])
        with self.store.connect() as db:
            db.execute('UPDATE records SET file_path=?',(r'\\example.invalid\share\photo.png',))
        with patch('faceguard.local_data.resolve_data_path',side_effect=AssertionError):
            self.assertIn('跳过',inspect_sources(self.store)['issues'][0]['reason'])
        with self.assertRaises(ValueError):
            relink_source(self.store,self.key,self.batch,r'\\example.invalid\share\photo.png',{'.png'})

    def test_clear_preview_clears_active_report_and_owned_files_only(self):
        self.assertTrue(self.ctrl.reopenRecord(self.key))
        self.assertTrue(self.ctrl.report.prepare())
        self.ctrl._preview_directory=tempfile.TemporaryDirectory(dir=self.root)
        cached=Path(self.ctrl._preview_directory.name)/'temp.png'
        cached.write_bytes(b'dummy')
        self.assertTrue(self.data.clearView())
        self.assertFalse(cached.exists())
        self.assertFalse(self.ctrl.hasResult)
        self.assertFalse(self.ctrl.report.document)
        self.assertEqual(self.ctrl.historyCount,2)
        self.assertTrue(self.path.is_file())

    def test_blocked_preview_file_is_reported_without_erasing_history(self):
        with patch.object(self.ctrl.review,'clear_previews',return_value=False):
            self.assertFalse(self.data.clearView())
            self.assertTrue(self.data.error)
            self.assertIn('占用',self.data.message)
        self.assertEqual(self.ctrl.historyCount,2)
        self.assertTrue(self.path.exists())


if __name__=='__main__':
    unittest.main()
