"""Thread ownership, sample views and the desktop's local-only evaluation state."""
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.app import AppController
from faceguard.regression_engine import summarize


class RegressionSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.ctrl = AppController(QSettings(str(self.root/'test.ini'), QSettings.IniFormat))
        self.addCleanup(self.ctrl.shutdown)
        self.session = self.ctrl.regression
        self.photos = [self.root/f'清单第{i+1}项.png' for i in range(5)]
        for i, file in enumerate(self.photos):
            Image.new('RGB', (64, 60), color=(1, 2, i)).save(file)
        self.ctrl.taskQueue.add_files([*self.photos, self.root/'video.mp4'])
        self.session.fromQueue()
        self.assertEqual((self.session.count, self.ctrl.taskQueue.count), (5, 6))

    def wait(self, predicate):
        deadline = time.monotonic() + 8
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(10)
            time.sleep(.005)
        self.assertTrue(predicate(), self.session.notice)

    def run_job(self, run):
        with patch('faceguard.regression_engine.run_regression', side_effect=run):
            self.session.start()
            self.wait(lambda: not self.session.running)

    @staticmethod
    def result(rows, stopped=False):
        return dict(cancelled=stopped, left={'threshold': .5}, right={'threshold': .3},
                    rows=rows, summary=summarize(rows), total=5)

    @staticmethod
    def reading(i, label, a, b):
        return dict(label=label, sha256=str(i)*64, index=i, status='paired', reason='',
                    left=dict(alert=a, faces=1, score=float(a)),
                    right=dict(alert=b, faces=1, score=float(b)))

    def test_filters_respect_original_index_conflicting_labels_and_clear_on_privacy_change(self):
        session = self.session
        labels = ['real', 'fake', 'fake', 'real', 'unknown']
        for i, label in enumerate(labels):
            session.setLabel(i, label)
        rows = [self.reading(0, 'real', False, True), self.reading(1, 'fake', True, False),
                self.reading(2, 'fake', False, False), self.reading(3, 'real', True, False),
                dict(index=4, sha256='0'*64, label='fake', status='conflict', left=None, right=None)]
        session.setLabel(4, 'fake')
        self.run_job(lambda *a, **k: self.result(rows))
        self.assertEqual(session.summary['labelled'], 3)
        self.assertTrue(session.describe(0)['conflict'])
        self.assertEqual(session.describe(2)['verdict'], '均漏报')
        for key, indices in [('worse', [1]), ('different', [0, 1, 3]), ('right_errors', [1, 2]),
                             ('new_fp', []), ('fixed', [3]), ('excluded', [4])]:
            session.filterRows(key, '')
            self.assertEqual(session.rows.visible, indices)
        session.filterRows('right_errors', '第3项')
        self.assertEqual(session.rows.data(session.rows.index(0), session.rows.ROLE)['number'], 3)
        session.setLabel(2, 'real')
        self.assertEqual(session.items[2]['label'], 'fake')
        self.assertTrue(self.ctrl.localData.switchMode())
        self.assertFalse(session.hasResult or session.count or session.rows.rowCount())
        self.assertFalse(self.ctrl.history.list())

    def test_cancel_preserves_only_completed_pairs_and_prevents_normal_detection(self):
        session = self.session
        started = threading.Event()
        original = self.ctrl.generationModelIndex

        def evaluate(items, left, right, *, progress, cancelled):
            row = self.reading(0, 'unknown', True, True)
            progress(row)
            started.set()
            end = time.monotonic() + 5
            while not cancelled() and time.monotonic() < end:
                time.sleep(.01)
            return self.result([row], stopped=cancelled())

        with patch('faceguard.regression_engine.run_regression', side_effect=evaluate) as worker:
            session.start()
            self.wait(lambda: started.is_set() and session.processed == 1)
            self.assertTrue(self.ctrl.busy)
            self.assertFalse(self.ctrl.load_file(self.photos[0]))
            self.assertFalse(self.ctrl.localData.clearView())
            session.start()
            session.clear()
            self.ctrl.taskQueue.start()
            self.assertFalse(self.ctrl.taskQueue.running)
            session.cancel()
            self.wait(lambda: not self.ctrl.busy)
            worker.assert_called_once()
        self.assertEqual(self.ctrl.generationModelIndex, original)
        self.assertTrue(session.stopped)
        session.filterRows('pending', '')
        self.assertEqual(session.rows.visible, [1, 2, 3, 4])
        session.edit()
        self.assertEqual(session.items[0]['sha256'], '0'*64)
        self.assertFalse(session.hasResult or session.processed)
        self.assertEqual(session.rows.rowCount(), 5)

    def test_bad_unsaved_file_is_not_pinned_and_does_not_bypass_manifest_checks(self):
        self.photos[0].write_bytes(b'broken')
        row = dict(index=0, status='error', sha256='1'*64, label='unknown', left=None, right=None)
        self.run_job(lambda *a, **k: self.result([row], stopped=True))
        self.assertFalse(self.session.items[0]['sha256'])
        file = self.root/'list.json'
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(file), '')):
            self.session.fileAction('save')
        self.wait(lambda: not self.session.running)
        self.assertTrue(self.session.error and self.session.hasResult)
        self.assertFalse(file.exists())

    def test_invalid_load_preserves_labels_and_same_model_cannot_run(self):
        session = self.session
        session.setLabel(1, 'real')
        file = self.root/'invalid.json'
        file.write_text('{}')
        with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(file), '')):
            session.fileAction('load')
        self.wait(lambda: not session.running)
        self.assertTrue(session.error)
        self.assertEqual(session.items[1]['label'], 'real')
        session.select(0, 0)
        session.start()
        self.assertFalse(self.ctrl.busy)
        session.select(0, 1)
        self.run_job(ValueError('模型不可用'))
        self.assertTrue(session.error and not session.hasResult)
        self.assertEqual(session.labelled, 1)

    def test_model_reset_keeps_old_indices_readable_until_reset_begins(self):
        model = self.session.rows
        before = []
        model.modelAboutToBeReset.connect(lambda: before.append(model.data(model.index(4), model.ROLE)['number']))
        self.session.clear()
        self.assertEqual(before, [5])
        self.assertEqual(model.rowCount(), 0)


if __name__ == '__main__':
    unittest.main()
