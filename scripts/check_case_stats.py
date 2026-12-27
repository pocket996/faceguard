"""Exercise the real case library using synthetic notes and two isolated history stores."""
import json
import os
from pathlib import Path
import sys
import tempfile

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['QT_QUICK_BACKEND'] = 'software'
os.environ['QML_DISABLE_DISK_CACHE'] = '1'

from PySide6.QtCore import QPointF, QSettings, Qt, QUrl, qInstallMessageHandler
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.check_field_cases import visible
from faceguard.app import AppController, UI_DIRECTORY

OUTPUT = ROOT / 'outputs/case-stats-tests'


def seed(history, root):
    scenes = ['侧脸、逆光', '合影、多人', '聊天压缩，同源对照', '侧脸、遮挡', '夜间、低清', '近景']
    issues = ['false_positive', 'false_positive', 'false_negative', 'false_negative',
              'uncertain', 'missed_face', 'request']
    for i in range(24):
        kind, suffix = ('image', 'jpg') if i < 18 else ('video', 'mp4')
        record = history.add(root / f'demo{i:02d}.{suffix}', kind, '')
        batch = history.set_result(record, dict(media_type=kind, decision='no_face'))
        notes = []
        for j in range(1 + i % 4):
            n = i + j
            issue = issues[n % len(issues)]
            status = ('pending', 'pending', 'pending', 'verified', 'insufficient')[n % 5]
            task = 'location' if issue == 'missed_face' else 'manipulation' if i >= 18 else 'generation'
            notes.append(dict(id=f'{i}_{j}', title='样例意见', status=status, kind='feedback',
                              opinion='示例', task=task, reason='来自合成数据', detail=-1, frame=-1,
                              case=dict(scene=scenes[n % len(scenes)], group=f'group{i//3}', issue=issue)))
        history.set_reviews(record, batch, notes)


def exercise(window, controller):
    def items(name):
        return list(visible(window.contentItem(), name))

    def item(name):
        found = items(name)
        assert found, name
        return found[0]

    def click(name):
        button = item(name)
        assert button.isEnabled(), name
        point = button.mapToScene(QPointF(button.width()/2, button.height()/2)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(120)

    def snap(name):
        QTest.qWait(160)
        assert window.grabWindow().save(str(OUTPUT / (name + '.png')))

    library = controller.cases
    QTest.qWait(280)
    click('casesEntry')
    page = item('casePage')
    click('caseStatsToggle')
    assert [int(item('caseCount_' + k).property('text')) for k in ('notes', 'files', 'families')] == [60, 24, 8]
    snap('chart')
    window.resize(1080, 720)
    QTest.qWait(160)
    click('caseStatusCount_verified')
    assert len(library.rows) == 12 and all(r['status'] == 'verified' for r in library.rows)
    click('caseStatusSegment_verified')
    assert len(library.rows) == 60
    click('caseChartBar')
    assert len(library.rows) == 18 and item('caseFilterIssue').property('key') == 'false_negative'
    click('caseDimension_task')
    click('caseChartBar')
    assert len(library.rows) < 18 and item('caseFilterTask').property('key')
    click('caseClearFilters')
    click('caseDimension_sceneTag')
    click('caseChartBar')
    count = len(library.rows)
    assert 1 < count < 60
    click('caseDimension_family')
    click('caseChartBar')
    assert len(library.rows) < count and library.statistics['families'] == 1
    click('caseFilterMore')
    snap('compact')
    click('caseChip_family')
    assert len(library.rows) == count
    click('caseChip_sceneTag')
    assert len(library.rows) == 60
    click('caseDimension_kind')
    click('caseChartBar')
    assert len(library.rows) < 60 and item('caseFilterKind').property('key')
    click('caseClearFilters')
    click('caseRow')
    assert not items('caseStatistics') and items('caseEditor')
    item('caseGroup').setProperty('text', 'unsaved')
    assert page.property('dirty') and not item('caseStatsToggle').isEnabled()
    library.refresh()
    assert item('caseGroup').property('text') == 'unsaved'
    click('caseSave')
    assert not page.property('dirty') and not library.error
    click('caseSearch')
    item('caseSearch').setProperty('text', 'demo23')
    QTest.keyClick(window, Qt.Key_Return)
    QTest.qWait(160)
    assert len(library.rows) == 4
    QTest.keyClick(window, Qt.Key_F, Qt.ControlModifier)
    QTest.qWait(100)
    assert item('caseSearch').property('selectedText') == 'demo23'
    item('caseScene').setProperty('text', 'stale')
    assert page.property('dirty')
    assert controller.localData.switchMode()
    QTest.qWait(160)
    assert not page.property('currentId') and not page.property('dirty') and not page.property('filtered')
    assert not library.message and not library.total and not page.property('editor')
    click('casesEntry')
    click('caseStatsToggle')
    assert library.statistics['notes'] == 0
    snap('empty')
    assert controller.localData.switchMode()
    assert library.total == 60 and not page.property('currentId')


def main():
    warnings = []
    qInstallMessageHandler(lambda _, context, text: warnings.append(text) if 'Case' in text else None)
    app = QApplication([])
    for font in ('msyh.ttc', 'msyhbd.ttc', 'simsun.ttc', 'arial.ttf'):
        path = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / font
        if path.is_file():
            QFontDatabase.addApplicationFont(str(path))
    app.setFont(QFont('Microsoft YaHei UI', 10))
    QQuickStyle.setStyle('Basic')
    OUTPUT.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        settings = QSettings(str(root / 'prefs.ini'), QSettings.Format.IniFormat)
        settings.setValue('reducedMotion', True)
        controller = AppController(settings, history_path=root / 'synthetic.sqlite3')
        engine = QQmlApplicationEngine()
        try:
            seed(controller.history, root)
            controller.cases.refresh()
            engine.rootContext().setContextProperty('controller', controller)
            engine.load(QUrl.fromLocalFile(str(UI_DIRECTORY / 'Main.qml')))
            assert engine.rootObjects(), warnings
            controller.window = engine.rootObjects()[0]
            exercise(controller.window, controller)
            assert not warnings, warnings
        finally:
            controller.shutdown()
            if controller.window:
                controller.window.close()
            engine.deleteLater()
            QTest.qWait(200)
    app.quit()
    print(json.dumps(dict(passed=True, synthetic=True, opinions=60, files=24, families=8)))


if __name__ == '__main__':
    main()
