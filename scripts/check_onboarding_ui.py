"""Exercise first-use hints and the smallest supported workbench with a temporary store."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

from PySide6.QtCore import QObject, QPointF, QSettings, Qt, QUrl, qInstallMessageHandler
from PySide6.QtGui import QFont, QFontDatabase, QImage
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QSGRendererInterface
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from faceguard.app import AppController, UI_DIRECTORY


def wait(condition):
    deadline = time.monotonic() + 12
    while not condition() and time.monotonic() < deadline:
        QTest.qWait(20)
        time.sleep(.01)
    assert condition(), '界面状态未就绪'


def visible(parent, name):
    for child in parent.childItems():
        if child.isVisible():
            if child.objectName() == name:
                yield child
            yield from visible(child, name)


@contextmanager
def window_session(root, native):
    settings = QSettings(str(root / 'settings.ini'), QSettings.IniFormat)
    settings.setValue('reducedMotion', True)
    controller = AppController(settings, root / 'test.sqlite3')
    engine = QQmlApplicationEngine()
    try:
        engine.rootContext().setContextProperty('controller', controller)
        if native:
            engine.setInitialProperties(dict(visible=False))
        engine.load(QUrl.fromLocalFile(str(UI_DIRECTORY / 'Main.qml')))
        assert engine.rootObjects()
        window = controller.window = engine.rootObjects()[0]
        if native:
            # Windows needs an exposed swap chain for Quick 3D. Keep the test
            # surface transparent, off the desktop and unable to intercept input.
            window.setFlags(Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus |
                            Qt.WindowTransparentForInput)
            window.setOpacity(0)
            window.setPosition(-20000, -20000)
            window.show()
        wait(window.isExposed)
        QTest.qWait(260)
        yield controller, window
    finally:
        controller.shutdown()
        if controller.window:
            controller.window.close()
        engine.deleteLater()
        QTest.qWait(200)


def check_ui(root, native, output):
    checks = []
    with window_session(root, native) as (controller, window):
        def items(name):
            return list(visible(window.contentItem(), name))

        def item(name):
            found = items(name)
            assert found, name
            return found[0]

        def click(name):
            button = item(name)
            assert button.isEnabled(), name
            pt = button.mapToScene(QPointF(button.width()/2, button.height()/2)).toPoint()
            assert 0 <= pt.x() < window.width() and 0 <= pt.y() < window.height()
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, pt)
            QTest.qWait(130)

        def inside(parent, child):
            point = child.mapToItem(parent, QPointF())
            assert -1 <= point.x() <= parent.width() - child.width() + 1, child.objectName()
            assert -1 <= point.y() <= parent.height() - child.height() + 1, child.objectName()

        def capture(name):
            QTest.qWait(180)
            assert window.grabWindow().save(str(output / (name + '.png')))

        guide = window.findChild(QObject, 'guideDialog')
        settings = window.findChild(QObject, 'settingsDialog')
        assert not controller.historyCount and not guide.property('visible')
        assert not item('startDetection').isEnabled() and not item('resultsEntry').isEnabled()
        checks.append('no blocking dialog')
        if native:
            assert window.rendererInterface().graphicsApi() == QSGRendererInterface.GraphicsApi.Direct3D11
            wait(lambda: item('ditingCharacter').property('assetReady'))
            checks.append('native 3D character')
        for width, height in ((1380, 860), (1080, 790), (1080, 720)):
            window.resize(width, height)
            QTest.qWait(160)
            left, right = item('workbenchMedia'), item('workbenchSummary')
            character, actions = item('characterStage'), item('workbenchActions')
            assert left.x() + left.width() < character.x() < character.x() + character.width() < right.x()
            assert character.y() + character.height() < actions.y()
            for panel in (left, right, actions, item('workbenchFootnote')):
                inside(window.contentItem(), panel)
            for name in ('workbenchEmpty', 'choosePhoto', 'chooseVideo', 'queueEntry'):
                inside(left, item(name))
            for name in ('onboardingToggle', 'firstSteps', 'onboardingPrivacy', 'resultsEntry'):
                inside(right, item(name))
            assert len(items('firstStepExplanation')) == 3
            for explanation in items('firstStepExplanation'):
                inside(right, explanation)
                assert not explanation.property('truncated')
            checks.append(f'layout {width}x{height}')
            if height != 790:
                capture(f'welcome-{width}')
        click('onboardingPrivacy')
        assert settings.property('visible') and settings.property('section') == 1
        click('dialogConfirm')
        checks.append('privacy before import')
        click('onboardingToggle')
        assert controller.onboardingDismissed and not items('firstSteps')
        assert item('choosePhoto').isEnabled() and not item('resultsEntry').isEnabled()
        checks.append('dismiss hints')
        if native:
            click('guideEntry')
        else:
            QTest.keyClick(window, Qt.Key_F1)
        wait(lambda: guide.property('visible'))
        capture('guide')
        click('guideShortcuts')
        assert settings.property('visible') and settings.property('section') == 3
        click('dialogConfirm')
        checks.append('guide to shortcuts')
    with window_session(root, native) as (controller, window):
        window.resize(1080, 720)
        QTest.qWait(140)
        assert controller.onboardingDismissed and not items('firstSteps')
        checks.append('dismissal survives restart')
        click('guideEntry')
        click('guideShowSteps')
        assert not controller.onboardingDismissed and items('firstSteps')
        checks.append('restore hints')
        path = root / ('示例' * 26 + '.png')
        image = QImage(640, 400, QImage.Format_RGB32)
        image.fill(Qt.darkCyan)
        assert image.save(str(path))
        with patch.object(QFileDialog, 'getOpenFileNames', return_value=([str(path)], '')):
            click('choosePhoto')
        wait(lambda: window.property('mediaImageReady') and controller.preflight.summary)
        assert not items('firstSteps') and not items('workbenchEmpty')
        assert item('startDetection').isEnabled() and not item('resultsEntry').isEnabled()
        assert controller.historyCount == 1
        checks.append('first import returns to summary')
        # Inject a no-face result to exercise navigation without running a classifier.
        stat = path.stat()
        controller._on_result(dict(media_type='image', faces=0, decision='no_face',
                                   source_signature=dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns)))
        wait(lambda: item('resultsEntry').isEnabled())
        assert window.property('activePage') == 'workspace'
        assert '补标' in item('photoQualityHint').property('text')
        capture('no-face')
        inside(item('workbenchSummary'), item('resultsEntry'))
        checks.append('no-face review action')
        click('clearMedia')
        assert not items('firstSteps') and items('workbenchEmpty')
        click('onboardingToggle')
        assert items('firstSteps')
        checks.append('clear and reopen inline help')
    with window_session(root, native) as (controller, window):
        assert not controller.onboardingDismissed and controller.historyCount == 1
        assert not items('firstSteps')
        checks.append('returning workspace')
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native', action='store_true', help='使用 Windows Direct3D 11 隐形测试窗口检查角色布局')
    args = parser.parse_args()
    if args.native:
        if sys.platform != 'win32':
            parser.error('仅 Windows 支持 --native。')
        os.environ['QT_QPA_PLATFORM'] = 'windows'
        os.environ.pop('QT_QUICK_BACKEND', None)
        os.environ['QSG_RHI_BACKEND'] = 'd3d11'
        os.environ['QSG_RHI_PREFER_SOFTWARE_RENDERER'] = '1'
    else:
        os.environ['QT_QPA_PLATFORM'] = 'offscreen'
        os.environ['QT_QUICK_BACKEND'] = 'software'
    output = ROOT / 'outputs/phase8/onboarding' / ('native' if args.native else 'offscreen')
    output.mkdir(parents=True, exist_ok=True)
    warnings = []
    qInstallMessageHandler(lambda _, ctx, msg: warnings.append(msg) if '.qml:' in msg else None)
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    if not args.native:
        for name in ('msyh.ttc', 'msyhbd.ttc', 'simsun.ttc', 'arial.ttf'):
            font = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / name
            if font.is_file():
                QFontDatabase.addApplicationFont(str(font))
    app.setFont(QFont('Microsoft YaHei UI', 10))
    QQuickStyle.setStyle('Basic')
    with tempfile.TemporaryDirectory() as folder:
        checks = check_ui(Path(folder), args.native, output)
    assert not warnings, warnings[:4]
    report = dict(passed=True, temporary=True, synthetic=True, native=args.native, checks=checks)
    (output / 'report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('OK', len(checks))
    app.quit()


if __name__ == '__main__':
    main()
