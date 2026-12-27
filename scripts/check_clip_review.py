"""Exercise the real QML clip player offscreen with a temporary FFmpeg test pattern."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

# Qt's raster backend can decode video but cannot render VideoOutput. On Windows
# grab a hidden native window with software RHI so the frame itself can be checked.
os.environ['QT_QPA_PLATFORM'] = 'windows' if os.name == 'nt' else 'offscreen'
os.environ['QSG_RHI_PREFER_SOFTWARE_RENDERER'] = '1'
os.environ['QT_SCALE_FACTOR_ROUNDING_POLICY'] = 'Floor'
os.environ['QT_FFMPEG_DECODING_HW_DEVICE_TYPES'] = ''

from PySide6.QtCore import QObject, QPointF, Property, Qt, QUrl
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

UI = Path(__file__).resolve().parents[1] / 'src/faceguard/ui'


class Settings(QObject):
    reducedMotion = Property(bool, lambda self: True, constant=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='Optionally save normal and compact screenshots')
    args = parser.parse_args()
    if not shutil.which('ffmpeg'):
        parser.error('FFmpeg is required to create the temporary motion fixture.')
    app = QGuiApplication([])
    app.setFont(QFont('Microsoft YaHei UI', 10))
    QQuickStyle.setStyle('Basic')
    settings = Settings()
    engine = QQmlApplicationEngine()
    warnings = []
    engine.warnings.connect(lambda batch: warnings.extend(error.toString() for error in batch))
    engine.rootContext().setContextProperty('controller', settings)
    engine.loadData(b'''
        import QtQuick
        import QtQuick.Controls
        Window {
            id: host
            visible: false
            width: 1380; height: 860
            property url fixture
            ClipReview {
                id: clipReview
                onBrowseRequested: function(index) {
                    const target = highlights[index]
                    review(host.fixture, target.center, target.start, target.end)
                    highlightIndex = index
                }
            }
        }
    ''', QUrl.fromLocalFile(str(UI / 'ClipHarness.qml')))
    assert engine.rootObjects(), warnings
    window = engine.rootObjects()[0]
    window.resize(1380, 860)
    window.create()
    window.grabWindow()
    dialog = window.findChild(QObject, 'clipReview')

    def wait(predicate, seconds=5):
        deadline = time.monotonic() + seconds
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(20)
        assert predicate(), (dialog.property('errorText'), warnings)

    def control(name):
        item = window.findChild(QQuickItem, name)
        assert item and item.isVisible() and item.isEnabled(), name
        return item

    def point(item, fraction=.5):
        return item.mapToScene(QPointF(item.width() * fraction, item.height() / 2)).toPoint()

    def click(name):
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point(control(name)))

    def inspect_layout(name):
        QTest.qWait(120)
        capture = window.grabWindow()
        assert dialog.property('width') < window.width() and dialog.property('height') < window.height()
        controls = ('clipToggle', 'clipStop', 'clipReplay', 'clipSpeedHalf', 'clipSpeedNormal',
                    'clipSpeedFast', 'clipLoop', 'clipCenter')
        previous = 0
        for key in (*controls, 'clipOutput', 'clipScrubber', 'dialogConfirm'):
            item = control(key)
            assert item.width() > 0 and item.height() > 0, key
            top_left = item.mapToScene(QPointF(0, 0))
            bottom_right = item.mapToScene(QPointF(item.width(), item.height()))
            assert 0 <= top_left.x() < bottom_right.x() <= window.width(), key
            assert 0 <= top_left.y() < bottom_right.y() <= window.height(), key
            if key in controls:
                assert top_left.x() >= previous, ('overlapping playback controls', key)
                previous = bottom_right.x()
        if os.name == 'nt':
            output = control('clipOutput')
            colors = {capture.pixelColor(point(output, i / 12)).rgb() for i in range(1, 12)}
            assert len(colors) >= 5, 'The decoded test pattern did not render in VideoOutput'
        if args.output:
            args.output.mkdir(parents=True, exist_ok=True)
            assert capture.save(str(args.output / (name + '.png')))

    def shutdown():
        dialog.close()
        window.close()
        engine.deleteLater()
        QTest.qWait(100)

    with tempfile.TemporaryDirectory(prefix='faceguard-clip-') as temp, ExitStack() as cleanup:
        cleanup.callback(shutdown)
        path = Path(temp) / 'motion.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=640x360:rate=25:duration=7',
                        '-c:v', 'mpeg4', '-q:v', '2', '-g', '10', '-an', str(path)], check=True, timeout=15)
        url = QUrl.fromLocalFile(str(path))
        window.setProperty('fixture', url)

        def review(center, start=-1, end=-1):
            dialog.review(url, center, start, end)
            wait(lambda: dialog.property('playing') or dialog.property('errorText'))
            assert dialog.property('playing'), dialog.property('errorText')
            player = window.findChild(QMediaPlayer, 'clipPlayer')
            assert player and not player.audioOutput()
            return player

        def check_release():
            wait(lambda: not dialog.property('visible') and not window.findChild(QMediaPlayer, 'clipPlayer'))
            assert not dialog.property('ready')
            assert not dialog.property('loopClip') and dialog.property('playbackRate') == 1

        def check_loop(player, start, end):
            positions, displayed = [], []
            def capture(position):
                positions.append(position)
                displayed.append(dialog.property('currentMs'))
            player.positionChanged.connect(capture)
            try:
                wait(lambda: sum(a - b > (end - start) / 2 for a, b in zip(positions, positions[1:])) >= 2)
                wait(lambda: dialog.property('playing') and start < player.position() < end)
                assert all(start <= ms <= end for ms in displayed), displayed
                assert min(positions) >= start and max(positions) <= end + 150, positions
            finally:
                player.positionChanged.disconnect(capture)

        player = review(3)
        assert (dialog.property('startMs'), dialog.property('endMs')) == (1000, 5000)
        sink = player.videoSink()
        wait(lambda: 1200 <= player.position() < 2300 and sink.videoFrame().isValid())
        first = sink.videoFrame().startTime()
        wait(lambda: sink.videoFrame().startTime() > first)
        click('clipToggle')
        wait(lambda: player.playbackState() == QMediaPlayer.PausedState)
        paused = player.position()
        QTest.qWait(150)
        assert abs(player.position() - paused) < 50
        click('clipCenter')
        wait(lambda: abs(player.position() - 3000) <= 50)
        wait(lambda: abs(sink.videoFrame().startTime() / 1000 - 3000) <= 80)
        inspect_layout('clip-normal')
        slider = control('clipScrubber')
        QTest.mousePress(window, Qt.LeftButton, Qt.NoModifier, point(slider))
        QTest.mouseMove(window, point(slider, .75), 100)
        QTest.mouseRelease(window, Qt.LeftButton, Qt.NoModifier, point(slider, .75))
        wait(lambda: abs(player.position() - 4000) < 150)
        assert not dialog.property('playing')
        click('clipToggle')
        wait(lambda: dialog.property('atEnd') and not dialog.property('playing'))
        assert 5000 <= player.position() <= 5200
        click('clipReplay')
        wait(lambda: dialog.property('playing') and 1000 <= player.position() < 1600)
        click('dialogConfirm')
        check_release()
        window.resize(1080, 720)
        player = review(4.25, 4, 4.8)
        assert (dialog.property('startMs'), dialog.property('endMs')) == (4000, 4800)
        wait(lambda: 4000 <= player.position() < 4700)
        inspect_layout('clip-compact')
        wait(lambda: dialog.property('atEnd') and not dialog.property('playing'))
        assert 4800 <= player.position() <= 5000
        QTest.keyClick(window, Qt.Key_Escape)
        check_release()
        player = review(.1)
        assert dialog.property('startMs') == 0
        player = review(6.8)
        assert dialog.property('endMs') == 7000
        wait(lambda: dialog.property('atEnd') and not dialog.property('playing'))
        click('clipReplay')
        wait(lambda: dialog.property('playing') and 4800 <= player.position() < 5500)
        click('dialogClose')
        check_release()

        # Exercise a bounded range and a range ending at the file's true end.
        caption = '场景 1 / 2 · 未分类画面'
        dialog.setProperty('highlights', [
            dict(detail=-1, caption=caption, center=2., start=1.5, end=2.5),
            dict(detail=0, label='00:06.60', kind='window', center=6.6, start=6., end=7.)])
        located = []
        dialog.locateRequested.connect(located.append)
        player = review(2, 1.5, 2.5)
        dialog.setProperty('highlightIndex', 0)
        wait(lambda: player.videoSink().videoFrame().isValid())
        window.grabWindow()  # Force layout of the newly visible highlight controls.
        click('clipToggle')
        wait(lambda: player.playbackState() == QMediaPlayer.PausedState)
        assert control('clipCaption').property('text') == caption
        unavailable = window.findChild(QQuickItem, 'clipLocate')
        assert unavailable.isVisible() and not unavailable.isEnabled()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point(unavailable))
        assert not located and not dialog.property('playing'), (located, point(unavailable), dialog.property('playRequested'))
        for key, rate in (('clipSpeedHalf', .5), ('clipSpeedNormal', 1.), ('clipSpeedFast', 1.5)):
            click(key)
            wait(lambda: player.playbackRate() == rate)
            assert not dialog.property('playing'), (key, dialog.property('playRequested'))
        click('clipLoop')
        assert dialog.property('loopClip')
        inspect_layout('clip-highlight')
        click('clipReplay')
        check_loop(player, 1500, 2500)
        click('clipStop')
        wait(lambda: not dialog.property('playing') and player.position() == 1500)
        QTest.qWait(200)
        assert not dialog.property('playing') and player.position() == 1500
        click('clipToggle')
        wait(lambda: dialog.property('playing'))
        click('clipNext')
        wait(lambda: dialog.property('highlightIndex') == 1 and dialog.property('playing'))
        player = window.findChild(QMediaPlayer, 'clipPlayer')
        assert player.playbackRate() == 1.5 and dialog.property('loopClip')
        assert control('clipCaption').property('text').startswith('速览 2 / 2')
        click('clipLocate')
        assert located == [0]
        check_loop(player, 6000, 7000)
        click('clipLoop')
        assert not dialog.property('loopClip')
        wait(lambda: dialog.property('atEnd') and not dialog.property('playing'))
        click('clipPrevious')
        wait(lambda: dialog.property('highlightIndex') == 0 and dialog.property('playing'))
        click('clipLoop')
        click('dialogClose')
        check_release()
        dialog.review(QUrl.fromLocalFile(str(path.with_suffix('.missing'))), 2, -1, -1)
        wait(lambda: bool(dialog.property('errorText')))
        assert not dialog.property('ready')
        click('dialogClose')
        check_release()
        assert not warnings, warnings
    app.quit()
    print('Clip review passed: dynamic fixture, timestamps, pause, drag, replay, stop, speeds, '
          'looping at both endpoints, navigation, release, missing file, 1380x860 and 1080x720.')


if __name__ == '__main__':
    main()
