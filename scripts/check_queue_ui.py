"""Exercise batch controls, actual drop events, preview and inference in an isolated Qt window."""
import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile
import time

from PySide6.QtCore import QMimeData, QObject, QPointF, QSettings, QUrl, Qt, qInstallMessageHandler
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QFont, QImage
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from faceguard.app import AppController, UI_DIRECTORY
from check_official_detection_ui import write_sample_video


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--photo', required=True, type=Path)
    parser.add_argument('--reduced-motion', action='store_true')
    parser.add_argument('--output', type=Path, default=ROOT/'outputs/phase56/queue')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    app.setFont(QFont('Microsoft YaHei UI',10))
    QQuickStyle.setStyle('Basic')
    messages = []
    qInstallMessageHandler(lambda kind,context,msg:messages.append(msg))
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        broken = tmp / '待替换的照片.jpg'
        broken.write_bytes(b'invalid')
        video = write_sample_video(args.photo, tmp)
        settings = QSettings(str(tmp/'prefs.ini'), QSettings.IniFormat)
        settings.setValue('reducedMotion',args.reduced_motion)
        ctrl = AppController(settings, tmp/'test.sqlite3')
        queue = ctrl.taskQueue
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty('controller',ctrl)
        engine.load(QUrl.fromLocalFile(str(UI_DIRECTORY/'Main.qml')))
        assert engine.rootObjects(), messages
        window = ctrl.window = engine.rootObjects()[0]
        popup = window.findChild(QObject,'taskQueueDialog')
        quality = window.findChild(QObject,'qualityDialog')
        character = window.findChild(QObject,'ditingCharacter')

        def wait(fn, name, seconds=60):
            deadline = time.monotonic()+seconds
            while time.monotonic()<deadline and not fn():
                QTest.qWait(40)
                time.sleep(.02)
            assert fn(), (name,ctrl.progressText,ctrl.errorText,queue.summary,messages[-8:])

        def visible(root, name):
            if root.objectName()==name and root.isVisible():
                yield root
            for kid in root.childItems():
                yield from visible(kid,name)

        def click(name, index=0):
            wait(lambda:len(list(visible(window.contentItem(),name)))>index, name,5)
            item = list(visible(window.contentItem(),name))[index]
            assert item.isEnabled(),name
            p = item.mapToScene(QPointF(item.width()/2,item.height()/2)).toPoint()
            QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,p)
            QTest.qWait(80)

        def capture(name):
            QTest.qWait(200)
            assert window.grabWindow().scaledToWidth(window.width(),Qt.SmoothTransformation).save(str(args.output/(name+'.png')))
            print(name, queue.summary,flush=True)

        def drag(paths):
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(p.resolve())) for p in paths])
            pos = QPointF(130,305)
            for e,point in [(QDragEnterEvent,pos.toPoint()),(QDragMoveEvent,pos.toPoint()),(QDropEvent,pos)]:
                event=e(point,Qt.CopyAction,mime,Qt.LeftButton,Qt.NoModifier)
                app.sendEvent(window,event)
                assert event.isAccepted(), (e,queue.count,messages[-5:])

        try:
            window.resize(1080,720)
            QTest.qWait(500)
            drag([args.photo,broken,video,args.photo])
            wait(lambda:popup.property('visible'),'open queue',4)
            assert queue.count==3 and ctrl.historyCount==0
            capture('01-mixed-drop')
            click('queueOpen')
            wait(lambda:not popup.property('visible') and bool(ctrl.preflight.details),'photo preflight')
            assert ctrl.historyCount==0
            capture('02-photo')
            click('qualityDetails')
            wait(lambda:quality.property('visible'),'quality dialog')
            capture('03-quality')
            click('dialogConfirm')
            wait(lambda:not quality.property('visible'),'close preflight')
            click('queueEntry')
            click('queueRun')
            wait(lambda:not popup.property('visible'),'start queue')
            assert character.property('motion')=='listening'
            if args.reduced_motion:
                assert character.property('listening')==0
            click('pauseDetection')
            wait(lambda:ctrl.paused,'pause at checkpoint',90)
            assert queue.running and not ctrl.hasResult
            wait(lambda:character.property('listening')<.01,'paused pose',5)
            assert character.property('motion')!='listening'
            capture('04-paused')
            click('pauseDetection')
            assert character.property('motion')=='listening'
            wait(lambda:not ctrl.busy,'mixed queue',150)
            wait(lambda:character.property('listening')<.01,'idle pose',5)
            assert [r['state'] for r in queue.rows]==['completed','failed','completed'], queue.rows
            assert window.property('activePage')=='workspace' and ctrl.hasResult
            assert ctrl.mediaKind=='video' and ctrl.historyCount==2
            wait(lambda:bool(ctrl.preflight.details),'video preflight')
            capture('05-video-result')
            click('qualityDetails')
            capture('06-video-quality')
            click('dialogConfirm')
            wait(lambda:not quality.property('visible'),'close video preflight')
            QTest.keyClick(window,Qt.Key_B,Qt.ControlModifier)
            wait(lambda:popup.property('visible'),'keyboard access')
            capture('07-failure')
            shutil.copyfile(args.photo,broken)
            click('queueRetry')
            wait(lambda:not ctrl.busy and queue.completed==3,'retry')
            assert ctrl.historyCount==3
            capture('08-recovered')
            click('queueOpen',0)
            wait(lambda:ctrl.hasResult and not popup.property('visible'),'load batch')
            assert ctrl.fileName==args.photo.name and ctrl._batch_id==queue.rows[0]['batch']
            window.resize(1380,860)
            capture('09-reopened')
            click('queueEntry')
            click('queueClear')
            assert queue.count==0 and ctrl.historyCount==3
            capture('10-empty')
            click('queueBack')
            wait(lambda:not popup.property('visible'),'exit queue')
            assert ctrl.load_file(broken, record_history=False)
            image = window.findChild(QObject, 'mediaImage')

            def aspect_ratio():
                return image.property('paintedWidth') / max(1, image.property('paintedHeight'))

            wait(lambda:window.property('mediaImageReady'), 'first preview')
            replacement = QImage(320, 180, QImage.Format_RGB32)
            replacement.fill(Qt.darkCyan)
            assert replacement.save(str(broken))
            ctrl.startDetection()
            wait(lambda:not ctrl.busy,'detect replaced source')
            assert '变化' in ctrl.errorText and not ctrl.hasResult
            assert ctrl.load_file(broken, record_history=False)
            wait(lambda:window.property('mediaImageReady'), 'reloaded preview')
            capture('11-new-source')
            assert abs(aspect_ratio()-16/9)<.02, (aspect_ratio(),image.property('sourceSize'))
            errors = [s for s in messages if any(term in s for term in
                    ('.qml:', 'ReferenceError','TypeError','Cannot assign','Binding loop','Unable to assign','recursive rearrange'))]
            assert not errors,errors[:10]
            result = dict(temporary_history=True, histories=ctrl.historyCount, messages=messages,
                          reduced_motion=args.reduced_motion,
                          checks=['real mixed drop','deduplication','no preview history','photo preflight',
                                  'pause and resume','failure isolation','video preflight','shortcut','single retry',
                                  'workspace after completion','reopen exact batch','clear list preserves history',
                                  'replaced source rejected','new preview dimensions','character follows queue state'])
            (args.output/'result.json').write_text(json.dumps(result,indent=2),encoding='utf8')
            print('OK',len(result['checks']))
        finally:
            ctrl.shutdown()
            window.close()
            engine.deleteLater()
            QTest.qWait(250)


if __name__=='__main__':
    main()
