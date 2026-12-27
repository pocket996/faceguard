"""Exercise the results UI with scripted scores and an actual temporary test video.

No model inference or accuracy measurement. Use a private, disposable app history.
"""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

os.environ['QT_QPA_PLATFORM'] = 'windows' if os.name == 'nt' else 'offscreen'
os.environ['QSG_RHI_PREFER_SOFTWARE_RENDERER'] = '1'
os.environ['QT_FFMPEG_DECODING_HW_DEVICE_TYPES'] = ''
os.environ['QT_SCALE_FACTOR_ROUNDING_POLICY'] = 'Floor'

from PySide6.QtCore import QObject, QPointF, QSettings, Qt, QUrl, Slot
from PySide6.QtGui import QFont, QImage
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.app import AppController, UI_DIRECTORY
from faceguard.detection import detail_records


def face(score):
    return dict(score=score, threshold=.6, face_id=1, track_id=1, bbox=[40, 20, 80, 60],
                detected_bbox=[40, 20, 80, 60],
                decision='suspected_manipulation' if score >= .6 else 'no_manipulation_detected')


class Fixture(AppController):
    def result_text(self):
        return 'UI fixture'

    @Slot(int)
    def selectDetail(self, index):
        self._selected_detail = index
        self._selected_record = detail_records(self._result)[index]
        self._detail_text = self._selected_record['title']
        self.changed.emit()

    def load_fixture(self, path):
        self._url = QUrl.fromLocalFile(str(path))
        self._name = path.name
        stat = path.stat()
        self._frame_size = (160, 100)
        self._frame_url = QUrl.fromLocalFile(str(path.with_name('base.png')))
        self._heatmap_url = QUrl.fromLocalFile(str(path.with_name('overlay.png')))
        if path.suffix == '.mp4':
            self._kind = 'video'
            scores = [.04, .3, None, .8, .96, .1, None, .35, .74, .49, .1]
            observations = [dict(frame_index=i*15, seconds=i*.6, detected_faces=int(i != 2),
                                 faces=[] if s is None else [face(s)]) for i, s in enumerate(scores)]
            self._result = dict(media_type='video', observations=observations, sampled_frames=len(scores),
                                face_frames=9, unanalysed_faces=1, faces=9,
                                legacy_baseline=dict(decision='no_manipulation_detected'),
                                temporal_review=dict(decision='review_alerts'),
                                review_windows=[dict(start_seconds=1.55, end_seconds=2.65,
                                                     evidence_frames=[45, 60], track_ids=[1])])
        else:
            self._kind = 'image'
            self._result = dict(media_type='image', face_results=[face(.3)], faces=1)
        self._result['source_signature'] = dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns)
        self.selectDetail(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='Optional screenshots of the UI fixture')
    output = parser.parse_args().output
    app = QApplication([])
    app.setFont(QFont('Microsoft YaHei UI', 10))
    QQuickStyle.setStyle('Basic')
    with tempfile.TemporaryDirectory(prefix='faceguard-risk-') as directory, ExitStack() as cleanup:
        temp = Path(directory)
        video = temp / 'motion.mp4'
        for name, color in [('base.png', '#cecec2'), ('overlay.png', '#d2744e')]:
            image = QImage(160, 100, QImage.Format_RGB32)
            image.fill(color)
            assert image.save(str(temp / name))
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=25:duration=7',
                        '-c:v', 'mpeg4', '-q:v', '2', '-g', '10', '-an', str(video)], check=True, timeout=15)
        c = Fixture(QSettings(str(temp / 'prefs.ini'), QSettings.IniFormat), temp / 'history.sqlite3')
        c.load_fixture(temp / 'base.png')
        engine = QQmlApplicationEngine()
        warnings = []
        engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
        engine.rootContext().setContextProperty('controller', c)
        engine.loadData(b'''
            import QtQuick
            import QtQuick.Controls
            Window {
                visible: false; width: 1080; height: 720; color: "#f5f3ed"
                ResultPage { x: 32; y: 108; width: parent.width-64; height: parent.height-145 }
            }
        ''', QUrl.fromLocalFile(str(UI_DIRECTORY / 'RiskHarness.qml')))
        assert engine.rootObjects(), warnings
        win = engine.rootObjects()[0]
        win.create()
        win.grabWindow()
        player = win.findChild(QObject, 'clipReview')

        def shutdown():
            player.close()
            c.shutdown()
            win.close()
            engine.deleteLater()
            QTest.qWait(120)

        cleanup.callback(shutdown)

        def wait(predicate):
            until = time.monotonic() + 5
            while not predicate() and time.monotonic() < until:
                QTest.qWait(20)
            assert predicate(), (warnings, player.property('errorText'))

        def visible(name, node=None):
            for child in (node or win.contentItem()).childItems():
                if child.isVisible():
                    if child.objectName() == name:
                        yield child
                    yield from visible(name, child)

        def item(name):
            value = next(visible(name), None)
            assert value and value.width() > 0 and value.height() > 0, (name, warnings)
            return value

        def pos(value):
            center = value.mapToScene(QPointF(value.width()/2, value.height()/2)).toPoint()
            assert 0 <= center.x() < win.width() and 0 <= center.y() < win.height()
            return center

        def click(name):
            QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, pos(item(name)))
            QTest.qWait(60)

        def capture(name):
            if output:
                output.mkdir(parents=True, exist_ok=True)
                assert win.grabWindow().save(str(output / (name + '.png')))

        page = item('resultPage')
        page.setProperty('viewMode', 2)
        page.setProperty('zoom', 1.5)
        wait(lambda: page.property('heatmapReady') and len(list(visible('resultViewport'))) == 2)
        win.grabWindow()
        QTest.qWait(150)
        for keyboard in (False, True):
            hold = item('holdOriginal')
            assert item('heatmapOverlay') and item('faceMarker')
            viewport = item('resultViewport')
            geometry = (viewport.property('contentX'), viewport.width(), viewport.height())
            if keyboard:
                hold.forceActiveFocus()
                QTest.keyPress(win, Qt.Key_Space)
            else:
                QTest.mousePress(win, Qt.LeftButton, Qt.NoModifier, pos(hold))
            QTest.qWait(60)
            assert page.property('inspectingOriginal')
            assert not list(visible('heatmapOverlay')) and not list(visible('faceMarker'))
            assert (viewport.property('contentX'), viewport.width(), viewport.height()) == geometry
            capture('photo-held')
            if keyboard:
                QTest.keyRelease(win, Qt.Key_Space)
            else:
                QTest.mouseRelease(win, Qt.LeftButton, Qt.NoModifier, pos(hold))
            assert item('heatmapOverlay') and item('faceMarker')
            assert page.property('zoom') == 1.5 and page.property('viewMode') == 2
        QTest.qWait(160)
        capture('photo-comparison')
        page.setProperty('zoom', 1)
        page.setProperty('viewMode', 0)
        c.load_fixture(video)
        win.grabWindow()
        QTest.qWait(180)
        marks = list(visible('riskMark'))
        assert len(marks) == 11 and sum(not m.property('hasScore') for m in marks) == 2
        assert max(marks, key=lambda m: m.height()).property('score') == .96
        capture('video-compact')
        click('highlightEntry')
        assert c.selectedDetailIndex == 3
        track = item('timelineTrack')
        track.forceActiveFocus()
        QTest.keyClick(win, Qt.Key_End)
        assert c.selectedDetailIndex == 8
        QTest.keyClick(win, Qt.Key_Home)
        assert c.selectedDetailIndex == 0
        QTest.keyClick(win, Qt.Key_Up)
        assert c.selectedDetailIndex == 2
        click('playHighlights')
        wait(lambda: player.property('playing') and player.property('centerMs') == 2400)
        assert player.property('startMs') == 1550 and player.property('endMs') == 2650
        QTest.qWait(180)
        capture('video-browse')
        click('clipNext')
        wait(lambda: player.property('playing') and player.property('centerMs') == 4800)
        assert player.property('startMs') == 2800 and not item('clipNext').isEnabled()
        click('clipPrevious')
        wait(lambda: player.property('playing') and player.property('centerMs') == 2400)
        assert c.selectedDetailIndex == 2
        click('clipLocate')
        wait(lambda: not player.property('visible') and not player.property('ready'))
        assert c.selectedDetailIndex == 3
        win.resize(1380, 860)
        QTest.qWait(120)
        capture('video-normal')
        assert not warnings, warnings
    app.quit()
    print('UI checks passed: temporary photo comparison, risk bars, keyboard, highlights, '
          'real video range switches, explicit return to detail. No inference.')


if __name__ == '__main__':
    main()
