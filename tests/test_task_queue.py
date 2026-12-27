"""The work list is ephemeral, completed records are real HistoryStore batches."""
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QSettings, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.app import AppController
from faceguard.detection import DetectionWorker


class Analyzer:
    def __init__(self):
        self.attempts, self.broken = [], set()
        self.partial = set()
        self.before = None

    def predict(self, filename, task, progress):
        name = Path(filename).name
        self.attempts.append(name)
        if self.before:
            self.before()
        progress('inference',1,1)
        if name in self.broken:
            raise ValueError('解码失败')
        return dict(path=str(filename), media_type='image', task='photo_dual', faces=0,
                    results={'generation':dict(face_results=[],decision='no_face')},
                    errors={'manipulation':'不可用'} if name in self.partial else {},
                    sampled_frames=1, no_face_frames=1, decision='no_face')


class QueueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.photos = [root/f'测试 {i}.png' for i in range(3)]
        for path in self.photos:
            Image.new('RGB',(80,80)).save(path)
        self.ctrl = AppController(QSettings(str(root/'test.ini'),QSettings.IniFormat))
        self.addCleanup(self.ctrl.shutdown)
        self.queue = self.ctrl.taskQueue
        self.analyzer = self.ctrl._analyzer = Analyzer()
        engine = patch('faceguard.app.resource_status',return_value=(True,''))
        engine.start()
        self.addCleanup(engine.stop)

    def wait(self, condition):
        deadline = time.monotonic()+8
        while not condition() and time.monotonic()<deadline:
            QTest.qWait(15)
        self.assertTrue(condition())

    def idle(self):
        self.wait(lambda: not self.ctrl.busy and not self.queue.current)

    def start_paused(self):
        # Keep the fake predictor from finishing before the GUI requests a pause.
        release = threading.Event()
        self.analyzer.before = lambda: release.wait(5)
        self.queue.start()
        self.ctrl.togglePause()
        release.set()
        self.wait(lambda: self.ctrl.paused)
        self.analyzer.before = None

    def test_file_dialog_and_drop_deduplicate_without_premature_history(self):
        paths = list(map(str,self.photos))
        with patch('faceguard.app.QFileDialog.getOpenFileNames', return_value=(paths[:2],'')):
            self.ctrl.chooseFile('media')
        self.ctrl.dropFiles([QUrl.fromLocalFile(paths[0]),QUrl.fromLocalFile(paths[2]),
                             QUrl('https://example.org/photo.png'),QUrl.fromLocalFile(paths[2]+'.exe')],False)
        self.assertEqual(self.queue.count,3)
        self.assertEqual(self.ctrl.historyCount,0)
        self.assertIn('重复 1',self.queue.notice)
        self.assertTrue(self.queue.openItem(self.queue.rows[1]['id']))
        self.assertEqual(self.ctrl.fileName,self.photos[1].name)
        self.assertEqual(self.ctrl.historyCount,0)
        self.ctrl.startDetection()
        self.idle()
        self.assertEqual(self.analyzer.attempts,[self.photos[1].name])
        self.assertEqual((self.queue.pending,self.queue.completed),(2,1))

    def test_failures_do_not_block_next_item_or_preserve_old_results(self):
        self.queue.add_files(self.photos)
        self.analyzer.broken.add(self.photos[1].name)
        self.photos[-1].write_bytes(b'bad image')
        self.queue.start()
        self.idle()
        self.assertEqual([r['state'] for r in self.queue.rows],['completed','failed','failed'])
        self.assertEqual(self.queue.retryable,2)
        self.assertEqual(self.ctrl.historyCount,2)
        self.assertFalse(self.ctrl.hasResult)
        self.analyzer.broken.clear()
        Image.new('RGB',(80,80)).save(self.photos[-1])
        self.queue.retry('')
        self.queue.start()
        self.idle()
        self.assertEqual(self.ctrl.historyCount,3)
        self.assertEqual(self.queue.completed,3)
        self.queue.clear()
        self.assertEqual(self.ctrl.historyCount,3)

    def test_partial_retry_preserves_first_batch_and_exact_result(self):
        self.analyzer.partial.add(self.photos[0].name)
        self.queue.add_files(self.photos[:1])
        self.queue.start()
        self.idle()
        first = self.queue.rows[0]
        self.assertEqual(first['state'],'partial')
        self.analyzer.partial.clear()
        self.queue.runOne(first['id'])
        self.idle()
        completed = self.queue.rows[0]
        self.assertEqual(completed['record'],first['record'])
        self.assertNotEqual(completed['batch'],first['batch'])
        self.assertEqual(self.ctrl.historyCount,2)
        self.ctrl.startDetection()
        self.idle()
        self.assertTrue(self.queue.openItem(first['id']))
        self.assertEqual(self.ctrl._batch_id,completed['batch'])

    def test_pause_resume_and_stop_releases_paused_worker(self):
        self.queue.add_files(self.photos)
        self.start_paused()
        self.assertTrue(self.ctrl.busy)
        self.queue.remove(self.queue.current)
        self.assertEqual(self.queue.count,3)
        self.assertFalse(self.ctrl.load_file(self.photos[1]))
        self.queue.stop()
        self.idle()
        self.assertEqual([r['state'] for r in self.queue.rows],['cancelled','pending','pending'])
        self.assertFalse(self.ctrl.paused)
        self.queue.retry('')
        self.start_paused()
        self.ctrl.togglePause()
        self.idle()
        self.assertEqual(self.queue.completed,3)
        self.assertEqual(self.ctrl.historyCount,3)

    def test_pause_during_inference_checks_before_publish(self):
        started, release = threading.Event(), threading.Event()
        self.analyzer.before = lambda:(started.set(), release.wait(5))
        self.ctrl.load_file(self.photos[0])
        self.ctrl.startDetection()
        self.wait(started.is_set)
        self.ctrl.togglePause()
        release.set()
        self.wait(lambda:self.ctrl.paused)
        self.assertFalse(self.ctrl.hasResult)
        self.ctrl.togglePause()
        self.idle()
        self.assertTrue(self.ctrl.hasResult)

    def test_cancel_before_launch_while_paused(self):
        worker = DetectionWorker(str(self.photos[0]))
        worker.set_paused(True)
        worker.cancel()
        worker.start()
        self.assertTrue(worker.wait(3000))
        self.assertIsNone(worker.analyzer)

    def test_engine_unavailable_keeps_pending(self):
        self.queue.add_files(self.photos)
        with patch('faceguard.app.resource_status',return_value=(False,'缺少模型')):
            self.queue.start()
        self.assertFalse(self.ctrl.busy)
        self.assertEqual(self.queue.pending,3)
        self.assertEqual(self.ctrl.historyCount,0)
        self.assertIn('缺少模型',self.queue.notice)
        self.queue.start()
        self.idle()
        self.assertEqual(self.queue.completed,3)

    def test_replacing_photo_after_preview_needs_new_selection(self):
        path = self.photos[0]
        self.ctrl.load_file(path)
        Image.new('RGB',(320,180)).save(path)
        self.ctrl.startDetection()
        self.idle()
        self.assertIn('变化',self.ctrl.errorText)
        self.assertFalse(self.analyzer.attempts)
        self.ctrl.load_file(path)
        self.assertEqual(self.ctrl._photo_size,(320,180))
        self.ctrl.startDetection()
        self.idle()
        self.assertTrue(self.ctrl.hasResult)

    def test_last_unreadable_file_does_not_present_previous_verdict(self):
        self.photos[1].write_bytes(b'broken')
        self.queue.add_files(self.photos[:2])
        self.queue.start()
        self.idle()
        self.assertEqual(self.queue.completed,1)
        self.assertIn(self.photos[1].name,self.ctrl.errorText)
        self.assertFalse(self.ctrl.hasResult)
        self.assertTrue(self.queue.openItem(self.queue.rows[0]['id']))
        self.assertTrue(self.ctrl.hasResult)

    def test_remove_failed_history_then_retry_with_missing_engine(self):
        self.queue.add_files(self.photos[:1])
        self.analyzer.broken.add(self.photos[0].name)
        self.queue.start()
        self.idle()
        row = self.queue.rows[0]
        self.ctrl.deleteRecord(row['record'])
        self.assertFalse(self.queue.rows[0]['record'])
        self.analyzer.broken.clear()
        with patch('faceguard.app.resource_status',return_value=(False,'模型不可用')):
            self.queue.runOne(row['id'])
            self.assertEqual(self.queue.retryable,1)
        self.queue.runOne(row['id'])
        self.idle()
        self.assertEqual(self.queue.completed,1)
        self.assertEqual(self.ctrl.historyCount,1)
        self.assertNotEqual(self.queue.rows[0]['record'],row['record'])
        self.ctrl.clearHistory()
        self.assertFalse(self.queue.count)

    def test_pending_retry_previews_current_bytes_not_obsolete_batch(self):
        self.queue.add_files(self.photos[:1])
        self.analyzer.partial.add(self.photos[0].name)
        self.queue.start()
        self.idle()
        self.analyzer.partial.clear()
        self.queue.retry('')
        self.assertTrue(self.queue.openItem(self.queue.rows[0]['id']))
        self.assertFalse(self.ctrl.hasResult)
        self.ctrl.startDetection()
        self.idle()
        self.assertEqual(self.queue.completed,1)
        self.assertEqual(self.ctrl.historyCount,2)

    def test_stopped_task_can_resume_from_workspace(self):
        self.queue.add_files(self.photos[:2])
        self.start_paused()
        self.queue.stop()
        self.idle()
        self.ctrl.startDetection()
        self.idle()
        self.assertEqual([r['state'] for r in self.queue.rows],['completed','pending'])
        self.assertEqual(self.ctrl.historyCount,1)

    def test_filtered_start_snapshots_ids_and_preserves_queue_positions(self):
        self.queue.add_files([self.photos[0], self.photos[0].with_suffix('.mp4'), *self.photos[1:]])
        self.queue.setFilters('  .PnG ', '照片', 'pending')
        self.assertEqual([r['position'] for r in self.queue.view['rows']], [1, 3, 4])
        self.assertEqual(self.queue.view['pending'], 3)
        self.queue.startFiltered()
        self.queue.setFilters('', '', '')  # Closing the dialog must not broaden this run.
        self.idle()
        self.assertEqual(self.analyzer.attempts, [p.name for p in self.photos])
        self.assertEqual(self.queue.processed, 3)
        self.assertEqual(self.queue.view['counts'], {'all': 4, 'pending': 1, 'no_face': 3})
        self.queue.setFilters('', '视频', 'no_face')
        self.assertFalse(self.queue.view['rows'])
        self.queue.startFiltered()
        self.assertFalse(self.ctrl.busy)
        self.assertEqual(self.queue.pending, 1)
        self.queue.clear()
        self.queue.add_files(self.photos)
        self.assertEqual(len(self.queue.view['rows']), 3)

    def test_failure_filter_only_requeues_visible_items(self):
        self.analyzer.broken.update(p.name for p in self.photos[1:])
        self.queue.add_files(self.photos)
        self.queue.start()
        self.idle()
        self.assertEqual((self.queue.processed, self.queue.completed), (3, 1))
        self.queue.setFilters(' 1.PNG', '照片', 'failed')
        self.assertEqual(self.queue.view['retryable'], 1)
        self.queue.retryFiltered()
        self.assertFalse(self.queue.view['rows'])
        self.assertEqual([r['state'] for r in self.queue.rows], ['completed', 'pending', 'failed'])
        self.assertEqual(self.queue.processed, 2)

    def test_running_cancelled_and_no_face_are_distinct(self):
        self.queue.add_files(self.photos)
        self.start_paused()
        self.assertEqual(self.queue.processed, 0)
        self.assertEqual(self.queue.view['counts']['running'], 1)
        self.queue.stop()
        self.idle()
        self.queue.setFilters('', '', 'cancelled')
        self.assertEqual(self.queue.view['retryable'], 1)
        self.queue.runOne(self.queue.view['rows'][0]['id'])
        self.idle()
        self.assertFalse(self.queue.view['rows'])
        self.queue.setFilters('', '', 'no_face')
        row, = self.queue.view['rows']
        self.assertEqual((row['state'], row['displayLabel']), ('completed', '未检出脸'))
        self.assertFalse(row['attention'])
        self.assertNotIn('clear', self.queue.view['counts'])

    def test_mixed_results_include_partial_alerts_without_marking_unknown_clear(self):
        queue = self.queue
        queue.add_files([*self.photos, self.photos[0].with_suffix('.mp4')])
        results = [
            dict(media_type='image', faces=2, results={'generation': dict(
                decision='multiple_face_results', face_results=[dict(decision='no_generation_detected'),
                                                                 dict(decision='suspected_generation')])},
                 errors={'manipulation': '失败'}),
            dict(media_type='image', faces=1, results={'generation': dict(decision='no_generation_detected')}),
            dict(media_type='image', faces=1, unanalysed_faces=1,
                 results={'generation': dict(decision='no_generation_detected')}),
            dict(media_type='video', sampled_frames=24, faces=3, face_frames=3,
                 temporal_review=dict(decision='review_alerts'))]
        with patch.object(self.ctrl, 'run_queued', return_value=True):
            for row, result in zip(queue.rows, results):
                queue.runOne(row['id'])
                state = 'partial' if result.get('errors') else 'completed'
                queue.resolve(state, result=result, batch='batch', record=row['id'])
                queue.finished()
                self.idle()
        queue.setFilters('', '', 'attention')
        self.assertEqual([r['position'] for r in queue.view['rows']], [1, 4])
        self.assertEqual(queue.view['counts'], dict(all=4, partial=1, attention=2, clear=1, unknown=1))
        self.assertEqual(queue.view['retryable'], 1)
        self.assertIn('整脸生成', queue.view['rows'][0]['info'])
        self.assertIn('面部篡改', queue.view['rows'][1]['info'])
        queue.retryFiltered()
        self.assertEqual([r['position'] for r in queue.view['rows']], [4])
        self.assertFalse(queue.rows[0]['attention'])
