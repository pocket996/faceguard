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
from scripts.check_field_cases import visible, wait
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


def seed_round(history, root):
    from PIL import Image, ImageDraw
    path = root / '观察样片.png'
    photo = Image.new('RGB', (600, 360), '#dee7dd')
    draw = ImageDraw.Draw(photo)
    for x in (100, 300, 500):
        draw.ellipse((x-53, 110, x+53, 216), fill='#416853')
        draw.arc((x-23, 142, x+23, 188), 20, 160, fill='#f9efc3', width=4)
        for dx in (-18, 18):
            draw.ellipse((x+dx-4, 147, x+dx+4, 155), fill='#f9efc3')
    photo.save(path)
    stat = path.stat()
    record = history.add(path, 'image', 'PNG')
    batch = history.set_result(record, dict(media_type='image', decision='no_face',
        source_signature=dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns)))
    notes = [dict(id=str(i), kind='feedback', title=f'人脸 #{i+1} · 疑似误报', status='pending',
                  opinion='疑似误报', task='generation', detail=-1, frame=-1,
                  detected_bbox=[40 + 200*i, 103, 120, 120], case=dict(scene='合成样片'))
             for i in range(3)]
    notes[1].update(rect=dict(x=.4, y=.29, w=.2, h=.33), kind='manual')
    history.set_reviews(record, batch, notes)
    return path


def controls(window):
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

    return items, item, click, snap


def exercise(window, controller, root):
    items, item, click, snap = controls(window)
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

    # Exercise the production editor and shortcuts at the smallest supported window size.
    path = seed_round(controller.history, root)
    click('casesEntry')
    click('caseSearch')
    item('caseSearch').setProperty('text', '观察样片')
    QTest.keyClick(window, Qt.Key_Return)
    QTest.qWait(100)
    keys = [r['id'] for r in library.rows]
    assert len(keys) == 3 and library.preview.url.isEmpty()
    click('caseRoundStart')
    assert page.property('reviewing') and page.property('currentId') == keys[0]
    assert not items('caseBlindStart') and not items('caseSearch')
    click('caseEvidenceToggle')
    wait(lambda: item('caseEvidence').property('ready'), 'detected_preview')
    assert not library.preview.manual
    snap('round-compact')
    click('caseEvidenceZoom')
    assert item('caseEvidence').property('zoomed')
    item('caseStatus').setProperty('currentIndex', 1)
    assert not item('caseSave').isEnabled() and not item('caseSkip').isEnabled()
    item('caseReason').setProperty('text', '人工核对合成样片')
    assert item('caseSave').isEnabled()
    controller.trayRequested.emit('workspace')
    QTest.qWait(100)
    click('dialogCancel')
    assert page.property('dirty') and window.property('activePage') == 'cases'
    assert not window.close()
    QTest.qWait(100)
    click('dialogCancel')
    assert page.property('dirty') and window.isVisible()
    click('caseBack')
    click('dialogCancel')
    assert page.property('dirty') and page.property('currentId') == keys[0]
    QTest.keyClick(window, Qt.Key_Return, Qt.ControlModifier)
    wait(lambda: page.property('currentId') == keys[1], 'save_and_advance')
    wait(lambda: item('caseEvidence').property('ready') and library.preview.manual, 'manual_preview')
    assert not item('caseEvidence').property('zoomed') and not page.property('dirty')
    assert library.roundInfo['verified'] == 1
    window.resize(1380, 860)
    snap('round')
    path.write_bytes(b'new version')
    click('caseSkip')
    wait(lambda: not library.preview.loading, 'changed_source')
    assert page.property('currentId') == keys[2] and library.preview.url.isEmpty()
    assert items('caseEvidenceRetry') and '版本' in item('caseEvidenceMessage').property('text')
    item('caseStatus').setProperty('currentIndex', 2)
    click('caseSave')
    assert not page.property('currentId') and items('caseRoundSummary')
    assert library.roundInfo['skipped'] == 1 and library.roundInfo['insufficient'] == 1
    snap('round-done')
    click('caseRevisitSkipped')
    assert page.property('currentId') == keys[1] and not library.roundInfo['skipped']
    click('caseSkip')
    click('caseBack')
    assert item('caseSearch').property('text') == '观察样片' and not page.property('reviewing')
    click('caseRoundStart')
    assert page.property('currentId') == keys[1] and library.roundInfo['total'] == 1
    item('caseReason').setProperty('text', '尚未保存的意见')
    row = library.roundInfo['rows'][0]
    record = controller.history.get(row['recordId'], row['batchId'])
    record['reviews'][1]['reason'] = '来自另一窗口'
    controller.history.set_reviews(row['recordId'], row['batchId'], record['reviews'])
    click('caseSave')
    assert not item('caseSave').isEnabled() and item('caseReason').property('text') == '尚未保存的意见'
    click('caseReset')
    click('dialogConfirm')
    assert not page.property('dirty') and item('caseReason').property('text') == '来自另一窗口'
    assert controller.localData.switchMode()
    QTest.qWait(120)
    assert not library.roundInfo['active'] and not page.property('currentId') and library.preview.url.isEmpty()


def run_window(root, prepare, scenario):
    warnings = []
    qInstallMessageHandler(lambda _, context, text: warnings.append(text) if 'Case' in text or 'Main.qml' in text else None)
    app = QApplication([])
    for font in ('msyh.ttc', 'msyhbd.ttc', 'simsun.ttc', 'arial.ttf'):
        path = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts' / font
        if path.is_file():
            QFontDatabase.addApplicationFont(str(path))
    app.setFont(QFont('Microsoft YaHei UI', 10))
    QQuickStyle.setStyle('Basic')
    OUTPUT.mkdir(parents=True, exist_ok=True)
    settings = QSettings(str(root / 'prefs.ini'), QSettings.Format.IniFormat)
    settings.setValue('reducedMotion', True)
    controller = AppController(settings, history_path=root / 'synthetic.sqlite3')
    engine = QQmlApplicationEngine()
    try:
        if prepare:
            prepare(controller.history, root)
            controller.cases.refresh()
        engine.rootContext().setContextProperty('controller', controller)
        engine.load(QUrl.fromLocalFile(str(UI_DIRECTORY / 'Main.qml')))
        assert engine.rootObjects(), warnings
        controller.window = engine.rootObjects()[0]
        scenario(controller.window, controller, root)
        assert not warnings, warnings
    except Exception:
        if warnings:
            print(warnings, file=sys.stderr)
        raise
    finally:
        controller.shutdown()
        if controller.window:
            controller.window.close()
        engine.deleteLater()
        QTest.qWait(200)
    app.quit()


def main():
    with tempfile.TemporaryDirectory() as folder:
        run_window(Path(folder), seed, exercise)
    print(json.dumps(dict(passed=True, synthetic=True, opinions=60, files=24, families=8, round_opinions=3)))


if __name__ == '__main__':
    main()
