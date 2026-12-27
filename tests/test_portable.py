"""Portable runtime contract, including user-visible state after startup."""
from pathlib import Path
import os
import runpy
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication
from faceguard.app import AppController
from faceguard.inference.media_faces import create_face_detector
from faceguard.model_registry import checked_resource


class PortableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / '谛听 测试'
        self.root.mkdir()

    def controller(self):
        app = AppController(QSettings(str(self.root / 'prefs.ini'), QSettings.IniFormat))
        self.addCleanup(app.shutdown)
        return app

    def test_frozen_paths_do_not_use_a_developer_model_override(self):
        program = self.root / 'FaceGuard.exe'
        with patch.object(sys, 'frozen', True, create=True), patch.object(sys, 'executable', str(program)), \
                patch.dict(os.environ, FACEGUARD_MODEL_DIR='ignored'):
            registry = runpy.run_path(str(ROOT / 'src/faceguard/model_registry.py'))
        self.assertEqual(registry['MODEL_DIRECTORY'], self.root / 'weights/runtime')

    def test_yunet_reads_unicode_model_for_preview_and_region_search(self):
        import numpy as np
        weight = self.root / '人脸定位.onnx'
        shutil.copyfile(checked_resource('yunet.onnx'), weight)
        for w, h in ((320, 320), (480, 288)):
            detector = create_face_detector(weight, (w, h))
            _, result = detector.detect(np.zeros((h, w, 3), dtype=np.uint8))
            self.assertIsNone(result)

    def test_history_count_uses_one_read_on_refresh_even_with_filters(self):
        app = self.controller()
        app.history.add(self.root / '导入.png', 'image', 'PNG')
        with patch.object(app.history, 'list', wraps=app.history.list) as read:
            app.historyChanged.emit()
            self.assertEqual(app.historyCount, 1)
            app.library.setFilters(dict(query='无匹配文件'))
            self.assertEqual(app.library.rows, [])
            self.assertEqual(app.historyCount, 1)
            read.assert_called_once_with()

    def test_dismissal_survives_restart_and_preview_is_deferred(self):
        app = self.controller()
        self.assertFalse(app.onboardingDismissed)
        app.setOnboardingDismissed(True)
        app.settings.sync()
        other = self.controller()
        self.assertTrue(other.onboardingDismissed)
        other.report.closePreview()
        self.assertIsNone(other.report._pdf)
        self.assertEqual(other.report.pageCount, 0)
        self.assertFalse(other.report.gotoPage(1))
