"""Exercise the shipped desktop process without using the daily history or settings."""
import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, QUrl
from PySide6.QtGui import QFont
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from .app import AppController, UI_DIRECTORY
from .backup import create_backup, preview_backup
from .model_registry import checked_generation_profile, checked_resource, generation_profiles, manifest


class CheckFailed(RuntimeError):
    pass


def verify():
    parser = argparse.ArgumentParser()
    parser.add_argument('--verify-package', required=True, type=Path, metavar='NEW_DIRECTORY')
    parser.add_argument('--photo', type=Path, required=True)
    parser.add_argument('--video', type=Path, required=True)
    args = parser.parse_args()
    output = args.verify_package.resolve()
    output.mkdir(parents=True, exist_ok=False)
    report = dict(passed=False, frozen=bool(getattr(sys, 'frozen', False)), checks=[])
    application = QApplication([])
    application.setFont(QFont('Microsoft YaHei UI', 10))
    QQuickStyle.setStyle('Basic')

    def check(ok, label):
        if not ok:
            raise CheckFailed(label)
        report['checks'].append(label)

    def wait(predicate, label, seconds=90):
        deadline = time.monotonic() + seconds
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(30)
            time.sleep(.01)  # Let the Python parts of the Qt workers run.
        check(predicate(), label)

    phase = 'resources'
    try:
        for key in manifest()['files']:
            checked_resource(key)
        for item in generation_profiles():
            checked_generation_profile(item['id'])
        check(len(generation_profiles()) == 5, 'stable and four candidate profiles')
        with tempfile.TemporaryDirectory(prefix='faceguard-check-') as tmp:
            root = Path(tmp)
            settings = QSettings(str(root / 'prefs.ini'), QSettings.Format.IniFormat)
            settings.setValue('reducedMotion', True)
            phase = 'workbench'
            controller = AppController(settings, history_path=root / 'history.sqlite3')
            engine = QQmlApplicationEngine()
            try:
                engine.rootContext().setContextProperty('controller', controller)
                engine.load(QUrl.fromLocalFile(str(UI_DIRECTORY / 'Main.qml')))
                check(bool(engine.rootObjects()), 'QML')
                window = controller.window = engine.rootObjects()[0]
                actor = window.findChild(QObject, 'ditingCharacter')
                wait(lambda: actor is not None and actor.property('assetReady'), '3D character', 20)
                QTest.qWait(450)
                check(window.grabWindow().save(str(output / 'workbench.png')), 'rendered empty workbench')
                check('torch' not in sys.modules and 'PySide6.QtPdf' not in sys.modules, 'lazy startup')
                phase = 'photo'
                check(controller.load_file(args.photo.resolve()), 'open photo')
                wait(lambda: bool(controller.photoMarkers), 'YuNet localization', 40)
                controller.startDetection()
                wait(lambda: not controller.busy, 'photo worker returned')
                check(controller.hasResult and len(controller.resultDetails) >= 2, 'dual photo inference')
                import torch
                check(torch.version.cuda is None, 'CPU runtime')
                controller.selectDetail(0)
                wait(lambda: not controller._preview_workers, 'preview worker returned')
                check(not controller.heatmapUrl.isEmpty(), 'heatmap')
                phase = 'report'
                check(controller.report.prepare() and controller.report.generate({}, True), 'report request')
                wait(lambda: not controller.report.busy, 'report worker returned')
                check(controller.report.pageCount > 0 and not controller.report.pageUrl.isEmpty(), 'PDF preview')
                controller.report.closePreview()
                phase = 'video'
                check(controller.load_file(args.video.resolve()), 'open video')
                controller.startDetection()
                wait(lambda: not controller.busy, 'video worker returned')
                check(controller.hasResult and bool(controller.resultDetails)
                      and bool(controller._result.get('observations')), 'video inference')
                phase = 'backup'
                backup = root / 'check.fgbackup'
                create_backup(controller.history, backup)
                check(preview_backup(backup)['batches'] == 2, 'backup two batches')
                report['passed'] = True
            finally:
                controller.shutdown()
                if controller.window:
                    controller.window.close()
                engine.deleteLater()
                QTest.qWait(100)
    except Exception as exc:
        report.update(passed=False, stage=phase, error=type(exc).__name__)
        if isinstance(exc, CheckFailed):
            report['check'] = str(exc)
    finally:
        (output / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    return 0 if report['passed'] else 1
