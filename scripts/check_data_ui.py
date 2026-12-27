"""Exercise the official window using only synthetic records and temporary paths."""
import json
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch

from PySide6.QtCore import QObject, QPointF, QSettings, Qt, QUrl, qInstallMessageHandler
from PySide6.QtGui import QFont, QImage
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from faceguard.app import AppController, UI_DIRECTORY


def seed(ctrl, path, i):
    history = ctrl.history
    stat = path.stat()
    rid = history.add(path, 'image', 'PNG')
    face = dict(face_id=1, score=.91, threshold=.83, bbox=[10,10,60,60], detected_bbox=[14,13,50,53],
                decision='suspected_generation')
    data = dict(path=str(path), media_type='image', faces=1, task='photo_dual',
                source_signature=dict(size=stat.st_size,mtime_ns=stat.st_mtime_ns),
                results=dict(generation=dict(decision='suspected_generation',face_results=[face])))
    if i == 0:
        history.set_result(rid, data)
        history.set_category(rid,'转发照片')
        history.set_favorite(rid,True)
    batch = history.set_result(rid, data, new_batch=True)
    history.set_reviews(rid, batch, [dict(id='example'+str(i), title='人脸 #1', status='pending',
                        opinion='疑似误报', kind='feedback', task='generation', frame=-1,
                        detail=0, reason='测试用复核意见', case=dict(scene='暗光', source='示例'))])
    ctrl.historyChanged.emit()


def main():
    output = ROOT/'outputs/phase7/data'
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    app.setFont(QFont('Microsoft YaHei UI',10))
    QQuickStyle.setStyle('Basic')
    messages, checks = [], []
    qInstallMessageHandler(lambda kind, ctx, msg:messages.append(msg))
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory).resolve()
        settings = QSettings(str(tmp/'prefs.ini'),QSettings.IniFormat)
        settings.setValue('reducedMotion',True)
        ctrl = AppController(settings, tmp/'sample.sqlite3')
        vault = ctrl.localData
        image = QImage(320,210,QImage.Format_RGB32)
        image.fill(Qt.darkCyan)
        src = tmp/'测试照片.png'
        assert image.save(str(src))
        seed(ctrl,src,0)
        moved = tmp/'原片新位置.png'
        src.rename(moved)
        seed(ctrl,moved,1)
        initial = ctrl.history.list()
        assert ctrl.historyCount == 3 and ctrl.cases.total == 2
        backup = tmp/'我的备份.fgbackup'
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty('controller',ctrl)
        engine.load(QUrl.fromLocalFile(str(UI_DIRECTORY/'Main.qml')))
        assert engine.rootObjects(),messages
        win = ctrl.window = engine.rootObjects()[0]
        panel = win.findChild(QObject,'settingsDialog')
        restore = win.findChild(QObject,'restorePrompt')

        def wait(fn, timeout=12):
            deadline=time.monotonic()+timeout
            while not fn() and time.monotonic()<deadline:
                QTest.qWait(30)
                time.sleep(.01)
            assert fn(), (vault.message,ctrl.errorText,win.property('activePage'),messages[-6:])

        def items(parent,name):
            if parent.objectName()==name and parent.isVisible():
                yield parent
            for child in parent.childItems():
                yield from items(child,name)

        def click(name, dialog=None):
            QTest.qWait(120)
            if dialog:
                parent=win.findChild(QObject,dialog)
                assert parent.property('visible'),dialog
                item=next((i for i in parent.findChildren(QObject,name) if i.isVisible()),None)
            else:
                item=next(items(win.contentItem(),name),None)
            assert item and item.isEnabled() and item.isVisible(),(name,messages[-5:])
            point=item.mapToScene(QPointF(item.width()/2,item.height()/2))
            assert 0<point.y()<win.height() and 0<point.x()<win.width(),(name,point)
            QTest.mouseClick(win,Qt.LeftButton,Qt.NoModifier,point.toPoint())
            QTest.qWait(110)

        def key(k):
            QTest.keyClick(win,k,Qt.ControlModifier)
            QTest.qWait(160)

        def capture(name):
            QTest.qWait(170)
            assert win.grabWindow().scaledToWidth(win.width(),Qt.SmoothTransformation).save(str(output/(name+'.png')))
            print(name,flush=True)

        try:
            win.resize(1080,720)
            QTest.qWait(700)
            key(Qt.Key_F)
            assert win.property('activePage')=='history' and win.activeFocusItem().objectName()=='historySearch'
            key(Qt.Key_K)
            assert win.property('activePage')=='cases'
            key(Qt.Key_F)
            assert win.activeFocusItem().objectName()=='caseSearch'
            click('caseStatsToggle')
            key(Qt.Key_Comma)
            wait(lambda:panel.property('visible'))
            key(Qt.Key_H)
            assert win.property('activePage')=='cases'
            checks.append('Ctrl+F, Ctrl+K, Ctrl+, and modal shortcut guard')
            click('settingsKeys')
            capture('01-shortcuts')
            click('settingsBackup')
            with patch('faceguard.local_data.QFileDialog.getSaveFileName',return_value=(str(backup),'')):
                click('makeBackup')
            wait(lambda:not vault.busy)
            assert not vault.error and backup.exists(),vault.message
            capture('02-backup')
            checks.append('backup to a fresh file')
            click('settingsPrivacy')
            click('scanSources')
            wait(lambda:not vault.busy)
            assert len(vault.issues)==1 and vault.checked==2
            capture('03-missing')
            with patch('faceguard.app.QFileDialog.getOpenFileName',return_value=(str(moved),'')):
                click('relinkSource')
            wait(lambda:not vault.busy)
            assert not vault.issues and ctrl.historyCount == 3
            checks.append('scan missing and relink selected original')
            click('switchPrivacy')
            capture('04-switch')
            click('dialogCancel','modePrompt')
            assert not vault.temporary and ctrl.historyCount==3
            click('switchPrivacy')
            click('dialogConfirm','modePrompt')
            assert vault.temporary and not ctrl.cases.total and not ctrl.historyCount
            assert win.property('activePage')=='workspace'
            click('settingsBackup')
            assert not win.findChild(QObject,'makeBackup').isEnabled()
            click('settingsPrivacy')
            click('dialogConfirm','settingsDialog')
            local = ctrl.history
            assert ctrl.load_file(moved)
            assert ctrl.historyCount==1
            ctrl.taskQueue.add_files([moved])
            capture('05-temporary')
            key(Qt.Key_Comma)
            click('settingsPrivacy')
            click('clearView')
            click('dialogConfirm','clearWorkspacePrompt')
            assert not ctrl.fileName and not ctrl.taskQueue.count and ctrl.historyCount==1
            click('switchPrivacy')
            click('dialogConfirm','modePrompt')
            assert not vault.temporary and ctrl.history is not local and ctrl.historyCount==3 and ctrl.cases.total==2
            checks.extend(['cancel switch','temporary isolation','temporary backup disabled',
                           'clear view preserves history','original store resumes'])
            ctrl.clearHistory()
            assert not ctrl.historyCount
            click('settingsBackup')

            def inspect(path):
                with patch('faceguard.local_data.QFileDialog.getOpenFileName',return_value=(str(path),'')):
                    click('readBackup')
                wait(lambda:restore.property('visible'))
                assert not vault.error,vault.message

            inspect(backup)
            capture('06-preview')
            click('dialogCancel','restorePrompt')
            assert not vault.preview and ctrl.historyCount==0
            inspect(backup)
            click('dialogConfirm','restorePrompt')
            wait(lambda:not vault.busy)
            assert not vault.error and ctrl.history.list()==initial and ctrl.cases.total==2,vault.message
            rollback=tmp/vault.lastFile
            assert rollback.is_file() and rollback!=backup
            capture('07-restored')
            inspect(rollback)
            click('dialogConfirm','restorePrompt')
            wait(lambda:not vault.busy)
            assert not vault.error and ctrl.historyCount==0 and ctrl.cases.total==0
            checks.extend(['cancel restore preserves database','restore refreshes cases and history','safety copy restores previous state'])
            win.resize(1380,860)
            click('dialogConfirm','settingsDialog')
            # Native shortcuts need an active window after the settings overlay closes.
            wait(lambda: not panel.property('visible') and win.property('navigationEnabled'))
            if not win.isActive():
                win.requestActivate()
                wait(win.isActive)
            QTest.keyClick(win,Qt.Key_F1)
            wait(lambda:win.findChild(QObject,'guideDialog').property('visible'))
            click('guideShortcuts')
            assert panel.property('visible') and panel.property('section')==3
            checks.append('F1 to shortcut guide')
            warnings=[m for m in messages if any(s in m for s in ('.qml:', 'ReferenceError','TypeError',
                      'Binding loop','Cannot assign','recursive rearrange','Unable to assign'))]
            assert not warnings,warnings[:6]
            (output/'report.json').write_text(json.dumps(dict(checks=checks,messages=messages,temporary=True,
                                file_dialogs='injected temporary paths'),indent=2),encoding='utf8')
            print('OK',len(checks))
        finally:
            ctrl.shutdown()
            win.close()
            engine.deleteLater()
            QTest.qWait(200)


if __name__=='__main__':
    main()
