"""Exercise the production live view using a moving local test clip, never a camera."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image, ImageOps
from PySide6.QtCore import QObject, QPointF, QSettings, Qt, QUrl, qInstallMessageHandler
from PySide6.QtGui import QFont
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from faceguard.app import AppController, UI_DIRECTORY
from faceguard.live_faces import _locate
from faceguard.model_registry import checked_resource


def write_fixtures(photo, folder):
    with Image.open(photo) as source:
        image = ImageOps.exif_transpose(source).convert('RGB')
        image.thumbnail((470, 440))
        portrait = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
    canvas = np.full((480, 800, 3), 210, np.uint8)
    video = folder / 'moving-portrait.avi'
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*'MJPG'), 20, (800, 480))
    try:
        assert writer.isOpened()
        for i in range(200):
            x = int(15 + (770 - image.width) * (1 - np.cos(i * np.pi / 46)) / 2)
            canvas.fill(210)
            canvas[20:20 + image.height, x:x + image.width] = portrait
            writer.write(canvas)
    finally:
        writer.release()
    small = folder / 'small-portrait.png'
    scaled = cv2.resize(portrait, None, fx=.3, fy=.3, interpolation=cv2.INTER_AREA)
    assert cv2.imwrite(str(small), scaled)
    return video, small


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--photo', type=Path, required=True)
    args = parser.parse_args()
    output = ROOT / 'outputs/live-ui'
    output.mkdir(parents=True, exist_ok=True)
    messages = []
    qInstallMessageHandler(lambda kind, ctx, message: messages.append(message))
    app = QApplication([])
    app.setFont(QFont('Microsoft YaHei UI', 10))
    QQuickStyle.setStyle('Basic')
    with tempfile.TemporaryDirectory() as folder_name:
        folder = Path(folder_name)
        video, small = write_fixtures(args.photo, folder)
        controller = AppController(QSettings(str(folder / 'preferences.ini'), QSettings.IniFormat))
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty('controller', controller)
        engine.load(QUrl.fromLocalFile(str(UI_DIRECTORY / 'Main.qml')))
        assert engine.rootObjects(), messages
        window = engine.rootObjects()[0]
        window.resize(1080, 720)
        controller.window = window
        live = controller.liveFaces
        dialog = window.findChild(QObject, 'livePreview')

        def wait(check, timeout=12):
            end = time.monotonic() + timeout
            while not check() and time.monotonic() < end:
                QTest.qWait(40)
                time.sleep(.01)
            assert check(), (messages[-10:], live.status, dialog.property('notice'))

        def click(name):
            item = window.findChild(QQuickItem, name)
            assert item and item.isVisible() and item.isEnabled(), name
            point = item.mapToScene(QPointF(item.width()/2, item.height()/2)).toPoint()
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)

        def capture(name):
            assert window.grabWindow().save(str(output / (name + '.png')))

        try:
            QTest.qWait(700)
            click('liveEntry')
            wait(lambda: dialog.property('opened'))
            assert not live.active and not window.findChild(QObject, 'liveCamera')
            capture('01-camera-off')
            QTest.keyClick(window, Qt.Key_Escape)
            wait(lambda: not dialog.property('visible'))
            assert controller.load_file(small)
            wait(lambda: bool(controller.photoMarkers))
            assert controller.photoQualityHint and not controller.hasResult
            capture('02-advice')
            assert controller.load_file(video)
            count = controller.historyCount
            click('liveEntry')
            wait(lambda: dialog.property('opened'))
            picker = window.findChild(QQuickItem, 'liveSourcePicker')
            assert dialog.property('fileMode') and 'moving-portrait' in picker.property('currentText')
            assert not live.active and not controller.photoQualityHint
            click('toggleLive')
            wait(lambda: bool(live.markers))
            assert not window.findChild(QObject, 'liveCamera')
            start = live.markers[0]['x']
            click('livePoints')
            wait(lambda: live.markers and abs(live.markers[0]['x'] - start) > .15)
            assert len(live.markers[0]['points']) == 5
            capture('03-local-live')
            # Independently run YuNet over the frames actually sent to the visible surface.
            detector = cv2.FaceDetectorYN.create(str(checked_resource('yunet.onnx')), '', (320, 320), .8, .3, 5000)
            stamps = []
            for _ in range(3):
                wait(lambda: live.markers and live._display.videoFrame().startTime() not in stamps)
                displayed = live._display.videoFrame()
                expected, _ = _locate(displayed, detector)
                assert expected == live.markers
                stamps.append(displayed.startTime())
            click('toggleLive')
            wait(lambda: not live.active and not live.markers)
            assert dialog.property('fileMode')
            with patch('faceguard.live_faces.checked_resource', side_effect=OSError('missing resource')):
                click('toggleLive')
                wait(lambda: '模型不可用' in dialog.property('notice') and not live.active)
                assert not live.markers and not dialog.property('running')
            click('toggleLive')
            wait(lambda: bool(live.markers))
            window.showMinimized()
            wait(lambda: not dialog.property('visible') and not live.active)
            assert not live.markers and controller.historyCount == count
            assert not controller.hasResult and 'torch' not in sys.modules
            errors = [m for m in messages if '.qml:' in m or 'TypeError' in m or 'ReferenceError' in m]
            assert not errors, errors
            report = dict(passed=True, camera_opened=False, history_unchanged=True, paired_frames_us=stamps,
                          sample='moving portrait fixture', threshold_motion=.15,
                          checks=['camera opt-in', 'small face advice', 'local live movement and landmarks',
                                  'stop and restart', 'unavailable detector releases stream',
                                  'minimize releases stream', 'no torch'], messages=messages)
            (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            print(json.dumps(report, ensure_ascii=True))
        finally:
            controller.clearFile()
            controller.shutdown()
            window.close()
            engine.deleteLater()
            QTest.qWait(250)
    app.quit()


if __name__ == '__main__':
    main()
