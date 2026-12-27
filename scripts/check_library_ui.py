"""Check the history screen with a temporary database and absent originals."""
import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

os.environ['QT_QPA_PLATFORM'] = 'windows' if os.name == 'nt' else 'offscreen'
os.environ['QSG_RHI_PREFER_SOFTWARE_RENDERER'] = '1'
os.environ['QT_SCALE_FACTOR_ROUNDING_POLICY'] = 'Floor'

from PySide6.QtCore import QObject, QPointF, QSettings, Qt, QUrl
from PySide6.QtGui import QFont, QImage
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.app import AppController, UI_DIRECTORY


def seed(store, root):
    def face(i, score, task):
        return dict(face_id=i, score=score, threshold=.75, bbox=[10, 20, 100, 130],
                    detected_bbox=[20, 30, 54, 64], quality=dict(issues=['人脸偏小']),
                    decision='suspected_' + task if score >= .75 else 'no_' + task + '_detected')
    path = root / 'absent' / '合照示例.jpg'
    moved = root / '新位置.jpg'
    image = QImage(160, 120, QImage.Format_RGB32)
    image.fill('#416654')
    assert image.save(str(moved))
    stat = moved.stat()
    record = store.add(path, 'image', 'JPG')
    for version in ('d', 'e'):
        result = dict(media_type='image', faces=2, source_signature=dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns),
                      results={t: dict(decision='multiple_face_results', model_sha256=version*64,
                                       face_results=[face(1, .32, t), face(2, .84, t)])
                               for t in ('generation', 'manipulation')})
        batch = store.set_result(record, result, new_batch=True)
    store.set_reviews(record, batch, [dict(id='test', status='verified', title='核对人脸框')])
    other = store.add(root / '片段示例.mp4', 'video', 'MP4')
    store.set_result(other, dict(media_type='video', sampled_frames=2, face_frames=1, fps=25,
                     observations=[dict(frame_index=0, seconds=0, faces=[]),
                                   dict(frame_index=25, seconds=1, faces=[face(1, .77, 'manipulation')])],
                     legacy_baseline=dict(score=.51, threshold=.73, decision='no_manipulation_detected'),
                     temporal_review=dict(score=.82, threshold=.91, decision='no_review_alerts')))
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    output = parser.parse_args().output
    app = QApplication([])
    app.setFont(QFont('Microsoft YaHei UI', 10))
    QQuickStyle.setStyle('Basic')
    with tempfile.TemporaryDirectory(prefix='faceguard-library-') as folder, ExitStack() as cleanup:
        root = Path(folder)
        c = AppController(QSettings(str(root/'test.ini'), QSettings.IniFormat), root/'history.sqlite3')
        c._reduced = True
        record = seed(c.history, root)
        c.historyChanged.emit()
        engine = QQmlApplicationEngine()
        errors = []
        engine.warnings.connect(lambda messages: errors.extend(e.toString() for e in messages))
        engine.rootContext().setContextProperty('controller', c)
        engine.loadData(b'''
            import QtQuick
            import QtQuick.Controls
            Window {
                visible: false; width: 1080; height: 720; color: "#f5f3ed"
                HistoryPage { x: 32; y: 108; width: parent.width-64; height: parent.height-145 }
            }
        ''', QUrl.fromLocalFile(str(UI_DIRECTORY/'LibraryHarness.qml')))
        assert engine.rootObjects(), errors
        win = engine.rootObjects()[0]
        win.create()

        def stop():
            c.shutdown()
            win.close()
            engine.deleteLater()
            QTest.qWait(100)

        cleanup.callback(stop)

        def settle():
            QTest.qWait(60)
            win.grabWindow()

        def items(name, parent=None):
            for child in (parent or win.contentItem()).childItems():
                if child.isVisible():
                    if child.objectName() == name:
                        yield child
                    yield from items(name, child)

        def click(name, n=0):
            controls = list(items(name))
            assert len(controls) > n, (name, errors)
            target = controls[n]
            assert target.isEnabled(), name
            point = target.mapToScene(QPointF(target.width()/2, target.height()/2)).toPoint()
            assert 0 < point.x() < win.width() and 0 < point.y() < win.height(), (name, point)
            QTest.mouseClick(win, Qt.LeftButton, Qt.NoModifier, point)
            settle()

        def capture(name):
            if output:
                output.mkdir(exist_ok=True, parents=True)
                assert win.grabWindow().save(str(output/(name + '.png')))

        settle()
        page = win.findChild(QQuickItem, 'historyPage')
        c.localData.workspaceReset.connect(lambda: page.resetFilters())
        page.focusSearch()
        assert win.findChild(QObject, 'historySearch').property('activeFocus')
        page.setProperty('query', '合照')
        settle()
        assert len(c.library.rows) == 2
        click('historyFavorite')
        click('historyOrganize')
        win.findChild(QObject, 'historyCategoryText').setProperty('text', '合照')
        click('dialogConfirm')
        assert c.history.get(record)['category'] == '合照'
        page.resetFilters()
        settle()
        click('historyFavorites')
        assert len(c.library.rows) == 2
        click('historyPick')
        click('historyPick', 1)
        assert len(c.library.selected) == 2
        capture('favorites')
        click('historyCompare')
        assert c.library.comparison['diff']['available']
        capture('ambiguous-positions')
        click('comparisonDual')
        assert len(list(items('comparisonSide'))) == 2
        click('comparisonNextAlert')
        assert next(items('comparisonPosition')).property('currentIndex') == 1
        capture('same-file')
        click('dialogConfirm')
        assert not c.library.comparison
        page.resetFilters()
        settle()
        click('historyPick')
        click('historyPick', 1)
        click('historyCompare')
        capture('video-and-photo')
        assert '媒体类型不同' in c.library.comparison['model']
        assert c.localData.switchMode()
        settle()
        assert not c.library.rows and not c.library.comparison and not c.library.selected
        assert not win.findChild(QObject, 'batchComparison').property('visible')
        assert c.localData.switchMode()
        settle()
        assert len(c.library.rows) == 3
        click('historyReviewFilter_verified')
        assert len(c.library.rows) == 1 and len(list(items('historyOpenReview'))) == 1
        click('historyOrganize')
        with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(root/'test.ini'), '')):
            click('historyRelink')
        assert win.findChild(QObject, 'historyOrganizeDialog').property('error')
        with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(root/'新位置.jpg'), '')):
            click('historyRelink')
        assert c.history.get(record)['file_name'] == '新位置.jpg' and page.property('feedback')
        click('historyDelete')
        click('dialogCancel')
        assert c.historyCount == 3
        click('historyDelete')
        click('dialogConfirm')
        assert c.historyCount == 1
        assert not errors, errors
    app.quit()
    print('History UI passed: search, favorites, category edit, absent originals, two batches, '
          'mixed media, independent face selection, temporary mode, opinion filter, '
          'failed and successful relink, cancel and confirm deletion.')


if __name__ == '__main__':
    main()
