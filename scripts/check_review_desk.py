"""Use local weights and a temporary photo collage and film. No camera, no personal history."""
import argparse
import copy
import csv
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
from PySide6.QtPdf import QPdfDocument
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from faceguard.app import AppController, UI_DIRECTORY


def fixtures(source, folder):
    with Image.open(source) as img:
        portrait = ImageOps.fit(ImageOps.exif_transpose(img).convert('RGB'), (512, 600))
    photo = folder / 'group.png'
    collage = Image.new('RGB', (1800, 960), (218, 221, 214))
    for x in (45, 1105):
        collage.paste(portrait.resize((650, 762)), (x, 99))
    # Two large copies plus a distant, low-resolution one between them.
    collage.paste(portrait.resize((49, 58)), (876, 450))
    collage.save(photo)
    video = folder / 'interview.avi'
    frame = cv2.cvtColor(np.asarray(portrait), cv2.COLOR_RGB2BGR)
    empty = np.full_like(frame, 192)
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*'MJPG'), 24, (512, 600))
    try:
        assert writer.isOpened()
        for i in range(96):
            writer.write(empty if 24 <= i < 48 else frame)
    finally:
        writer.release()
    return photo, video


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--photo', type=Path, required=True)
    args = parser.parse_args()
    output = ROOT / 'outputs/review-desk'
    output.mkdir(parents=True, exist_ok=True)
    messages = []
    qInstallMessageHandler(lambda kind, ctx, msg: messages.append(msg))
    app = QApplication([])
    app.setFont(QFont('Microsoft YaHei UI', 10))
    QQuickStyle.setStyle('Basic')
    with tempfile.TemporaryDirectory() as folder_name:
        folder = Path(folder_name)
        photo, video = fixtures(args.photo, folder)
        # Import before testing to keep the GUI event loop responsive on the first run.
        import torch
        torch.set_num_threads(2)
        c = AppController(QSettings(str(folder/'prefs.ini'), QSettings.Format.IniFormat))
        r = c.review
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty('controller', c)
        engine.load(QUrl.fromLocalFile(str(UI_DIRECTORY/'Main.qml')))
        assert engine.rootObjects(), messages
        w = engine.rootObjects()[0]
        c.window = w
        def wait(condition, timeout=12):
            end = time.monotonic()+timeout
            while not condition() and time.monotonic()<end:
                QTest.qWait(15)
                time.sleep(.012)
            assert condition(), (r.message, c.errorText, messages[-6:])

        def items(name, parent=None):
            parent = parent or w.contentItem()
            if parent.objectName()==name and parent.isVisible():
                yield parent
            for child in parent.childItems():
                yield from items(name, child)

        def item(name):
            found = next(items(name), None)
            assert found is not None, (name, w.property('activePage'), r.message, messages[-4:])
            return found

        def click(target, x=.5, y=.5):
            b = item(target) if isinstance(target,str) else target
            assert b.isEnabled() and b.width()>0 and b.height()>0, (b.objectName(),r.message)
            pt = b.mapToScene(QPointF(x*b.width(), y*b.height())).toPoint()
            assert 0<=pt.x()<w.width() and 0<=pt.y()<w.height(), (target,pt)
            QTest.mouseClick(w, Qt.LeftButton, Qt.NoModifier, pt)
            QTest.qWait(140)

        def snap(name):
            QTest.qWait(180)
            print(name,flush=True)
            assert w.grabWindow().save(str(output/(name+'.png')))

        def detect(path=None):
            if path:
                assert c.load_file(path)
            click('startDetection')
            wait(lambda: not c.busy,100)
            assert c.hasResult and not c.partialResult,c.errorText
            click('resultsEntry')
            wait(lambda: not c._preview_workers,80)
            assert w.property('activePage')=='results'

        def ready():
            wait(lambda:r.ready and item('reviewCanvas').property('ready'))
            QTest.qWait(130)

        def drag(area):
            click('drawFace')
            draw = item('drawReviewRect')
            def point(x,y):
                return draw.mapToScene(QPointF(draw.width()*x,draw.height()*y)).toPoint()
            a,b=point(*area[:2]),point(*area[2:])
            QTest.mousePress(w,Qt.LeftButton,Qt.NoModifier,a)
            QTest.mouseMove(w,b,50)
            QTest.mouseRelease(w,Qt.LeftButton,Qt.NoModifier,b)
            QTest.qWait(80)
            assert item('reviewCanvas').property('hasDraft')

        def set_range(a,b):
            click('pickReviewInterval')
            item('reviewFrom').setProperty('text',str(a))
            item('reviewTo').setProperty('text',str(b))
            QTest.qWait(80)

        def save_export(name, button='reportSave'):
            destination = output/name
            with patch('PySide6.QtWidgets.QFileDialog.getSaveFileName', return_value=(str(destination), '')) as dialog:
                click(button)
                assert dialog.called, (name, c.report.message, c.cases.message)
            wait(lambda:not c.report.busy)
            assert not c.report.error and destination.is_file(), (destination, c.report.message)
            if destination.suffix == '.pdf':
                file = QPdfDocument()
                assert file.load(str(destination)) == QPdfDocument.Error.None_
                text = ''.join(file.getAllText(p).text() for p in range(file.pageCount()))
                file.close()
            else:
                text = destination.read_text(encoding='utf-8-sig')
            assert str(folder) not in text and 'group.png' not in text and 'interview.avi' not in text
            return text

        try:
            QTest.qWait(500)
            detect(photo)
            assert len(r.photoGroups)==2, 'Use the documented test portrait for this small-face fixture.'
            original=copy.deepcopy(c._result)
            click('enterReview')
            ready()
            snap('01-face-list')
            assert len(list(items('faceMarker')))==2
            choice=next(it for it in items('reviewPhotoTask') if it.property('detail')==3)
            click(choice)
            assert r.record['task']=='manipulation' and r.record['face_id']==2
            click('writeReview')
            item('reviewOpinion').setProperty('currentIndex',2)
            item('reviewReason').setProperty('text','检查框边缘与原图')
            snap('02-feedback')
            click('saveReview')
            wait(lambda:len(r.notes)==1)
            assert r.note['opinion']=='框偏了'
            click('undoReview')
            assert not r.notes
            click('reviewGroupsTab')
            click('zoomReviewIn')
            for detail in (0,3):
                click(next(it for it in items('reviewPhotoTask') if it.property('detail')==detail))
                marker=next(it for it in items('faceMarker') if it.property('detailIndex')==detail)
                center=marker.mapToItem(item('reviewCanvas'),QPointF(marker.width()/2,marker.height()/2))
                assert item('reviewCanvas').contains(center),center
            started=time.perf_counter()
            drag((.46,.44,.54,.56))
            snap('03-region')
            click('saveManualBox')
            item('reviewReason').setProperty('text','原图中间还有一张小脸')
            click('saveReview')
            wait(lambda:len(r.notes)==1)
            scripted_save_ms=round((time.perf_counter()-started)*1000)
            assert len(r.regions)==1 and r.record=={}
            assert abs(r.regions[0]['x']-.46)<.01 and abs(r.regions[0]['h']-.12)<.01,r.regions
            first_note=r.focusId
            original_box=r.note['rect'].copy()
            click('editReview')
            item('reviewStatus').setProperty('currentIndex',1)
            click('saveReview')
            assert r.note['status']=='verified',r.note
            snap('04-manual')
            click('recheckNote')
            wait(lambda:not r.busy,60)
            assert not r.error and r.note['kind']=='region',r.message
            localized=len(r.markers)
            assert localized==1,r.markers
            snap('05-local-check')
            assert original==c._result
            click('reviewToWorkspace')
            detect()
            assert c.historyCount==2
            click('historyEntry')
            click('historyReviewFilter_verified')
            snap('06-batches')
            click('historyOpenReview')
            ready()
            assert r.focusId==first_note and len(r.regions)==1 and w.property('activePage')=='review'
            assert r.note['rect']==original_box and r.note['status']=='verified'
            snap('07-restored')
            comparison = w.findChild(QObject,'sourceComparison')
            comparison.compare(QUrl.fromLocalFile(str(args.photo.resolve())))
            wait(lambda: comparison.property('visible'))
            click('sourceZoomIn')
            assert comparison.property('zoom')==1.5 and not comparison.property('failure')
            snap('20-reference-photo')
            QTest.keyClick(w,Qt.Key_Escape)
            wait(lambda:not comparison.property('visible'))
            assert comparison.property('reference').isEmpty()
            click('removeReview')
            assert len(r.notes)==1 and not r.regions
            click('undoReview')
            assert r.focusId==first_note and r.note['rect']==original_box
            click('manageCase')
            assert w.property('activePage')=='cases'
            assert len(c.cases.rows)==2
            item('caseGroup').setProperty('text','DEMO-01')
            item('caseSource').setProperty('text','本地人像拼图')
            item('caseScene').setProperty('text','合影、小脸、缩放')
            item('caseStage').setProperty('currentIndex',1)
            click('caseSave')
            assert not c.cases.error,c.cases.message
            assert r.note['case']['group']=='DEMO-01'
            assert not r.note['case']['allowTrain'] and not r.note['case']['allowEval']
            click('caseSearch')
            item('caseSearch').setProperty('text','DEMO-01')
            QTest.keyClick(w,Qt.Key_Return)
            QTest.qWait(150)
            assert len(c.cases.rows)==1
            snap('13-case-list')
            code=c.cases.rows[0]['code']
            exported=save_export('cases.csv','caseExport')
            assert len(list(csv.reader(exported.splitlines())))==2 and code in exported
            click('caseOpen')
            ready()
            assert r.focusId==first_note and r.note['case']['source']=='本地人像拼图'
            click('reviewReport')
            assert w.property('activePage')=='report', c.errorText
            item('reportAlias').setProperty('text','合影复查样例')
            click('reportRow')
            snap('14-photo-report')
            click('reportTxt')
            plain=save_export('photo-default.txt')
            assert 'P001' in plain and '阈值' in plain and code not in plain and '人工复核附录' not in plain
            click('reportPdf')
            click('reportIllustrate')
            click('reportNotes')
            click('reportRow')
            click('reportIllustrate')
            assert item('includeReportNotes').property('checked') and item('protectReportFaces').property('checked')
            snap('15-photo-notes')
            click('reportPreview')
            wait(lambda:not c.report.busy)
            assert not c.report.error and c.report.pageCount>=4,c.report.message
            click('nextPdf')
            assert c.report.page==2
            click('pdfZoom')
            snap('16-pdf-preview')
            click('closePdf')
            wait(lambda:c.report.pageCount==0)
            file_text=save_export('photo-review.pdf')
            assert all(word in file_text for word in ['合影复查样例','P001','附图','R001',code,'阈值']),file_text[:520]
            click('reportLocate')
            ready()
            assert r.focusId==first_note
            click('reviewToWorkspace')
            w.resize(1080,720)
            detect(video)
            original=copy.deepcopy(c._result)
            samples=c.videoTimeline['samples']
            target=next(s for s in samples if not s['count'])
            track=item('timelineTrack')
            click(track,(5+target['position']*(track.width()-10))/track.width())
            ready()
            assert r.reviewFrame==target['frame'] and not r.markers
            snap('08-no-face-frame')
            click('randomVideoCheck')
            ready()
            assert r.record and not r.record['attention']
            active_group=item('videoReviewList').property('activeKey')
            click('markCurrentGroup')
            assert r.readReviewKeys==[active_group]
            snap('09-sampling')
            unseen=next(i for i in range(96) if i not in {s['frame'] for s in samples})
            set_range(round(unseen/24,5),3.98)
            click('reviewSeek')
            ready()
            assert r.reviewFrame==unseen and '未在此帧采样' in r.selectionText
            set_range(.25,.95)
            snap('10-interval')
            click('reviewMarkRange')
            click('saveReview')
            ready()
            assert r.note['kind']=='interval'
            click('recheckNote')
            click('recheckRange')
            wait(lambda:not r.busy,100)
            ready()
            assert r.supplement['added_frames']>0 and original==c._result
            snap('11-supplement')
            key=r.focusId
            added=r.supplement['added_frames']
            added_frame=r.reviewFrame
            assert r.addedFrame
            click('reviewReplay')
            wait(lambda:w.findChild(QObject,'deskClipReview').property('ready'))
            QTest.keyClick(w,Qt.Key_Escape)
            QTest.qWait(200)
            assert c.reopenBatch(c._history_id,c._batch_id,key)
            ready()
            assert r.readReviewKeys and r.supplement['added_frames']==added
            assert r.focusId==key and r.reviewFrame==added_frame and r.addedFrame
            snap('12-reopened')
            comparison.compare(QUrl.fromLocalFile(str(video)))
            wait(lambda:comparison.property('playable'))
            click('sourceToggle')
            wait(lambda:comparison.property('playing'))
            click('sourceAlign')
            assert not comparison.property('playing')
            snap('21-reference-clip')
            QTest.keyClick(w,Qt.Key_Escape)
            wait(lambda:not comparison.property('visible'))
            assert comparison.property('reference').isEmpty()
            notes_before=r.notes
            result_before=copy.deepcopy(c._result)
            assert r.recheck({},0.,4.)
            assert not item('historyEntry').isEnabled() and not item('settingsEntry').isEnabled()
            click('cancelReviewCheck')
            wait(lambda:not r.busy,30)
            assert r.notes==notes_before and c._result==result_before and '已取消' in r.message,r.message
            assert item('historyEntry').isEnabled() and item('settingsEntry').isEnabled()
            click('reviewReport')
            item('reportAlias').setProperty('text','访谈视频复查样例')
            click('includeReportNotes')
            click('reportIllustrate')
            snap('17-video-report')
            click('reportPreview')
            wait(lambda:not c.report.busy)
            assert not c.report.error and c.report.pageCount>=3,c.report.message
            click('closePdf')
            wait(lambda:c.report.pageCount==0)
            video_text=save_export('video-review.pdf')
            assert all(tag in video_text for tag in ['V001','R002','新增','阈值','附图']),video_text[:520]
            click('reportTxt')
            video_txt=save_export('video-review.txt')
            assert '帧 24' in video_txt and 'V001' in video_txt and '新增 7 帧' in video_txt
            assert result_before==c._result
            click('reportNotes')
            click('reportRow')
            click('reportCase')
            assert w.property('activePage')=='cases' and len(c.cases.rows)==4
            snap('18-small-cases')
            click('caseBack')
            assert w.property('activePage')=='report'
            click('casesEntry')
            # Enable evaluation only for this temporary, isolated collage fixture.
            for case in list(c.cases.rows):
                if case['kind']=='image':
                    assert c.cases.save(case['id'],dict(pool='candidate',group='DEMO-01',
                        source='示例拼图测试，每个同源组取一张',allowEval=True))
            assert c.cases.blindCount==1
            click('caseBlindStart')
            wait(lambda:next(items('caseBlindPhoto'),None) is not None)
            assert not list(items('caseEditor'))
            item('caseBlindChoice').setProperty('currentIndex',len(c.cases.blindChoices)-1)
            item('caseBlindReason').setProperty('text','合成样例，仅用于复查界面检查')
            snap('19-second-opinion')
            click('caseBlindSave')
            wait(lambda:not c.cases.blindTotal)
            assert sum(bool(row['secondOpinion']) for row in c.cases.rows)==1
            assert not any(row['allowTrain'] for row in c.cases.rows)
            wait(lambda:not item('casePage').property('blindActive'))
            for case in list(c.cases.rows):
                if case['kind']=='video':
                    assert c.cases.save(case['id'],dict(pool='candidate',group='DEMO-02',
                        source='测试片，按原片抽样',allowEval=True))
            assert c.cases.blindCount==1
            click('caseBlindStart')
            wait(lambda:item('caseBlindPlay').isEnabled())
            click('caseBlindPlay')
            wait(lambda:w.findChild(QObject,'caseBlind').property('reviewed'))
            snap('22-blind-clip')
            click('caseBlindClose')
            wait(lambda:not c.cases.blindTotal)
            assert c.cases.blindCount==1 and sum(bool(row['secondOpinion']) for row in c.cases.rows)==1
            errors=[m for m in messages if '.qml:' in m or 'TypeError' in m or 'ReferenceError' in m]
            assert not errors,errors
            report=dict(passed=True,scope='temporary collage and repeated portrait with empty frames',
                        detected_faces=2,manual=1,local_check_faces=localized,original_frames=len(samples),
                        added_frames=added,reviewed_frame=target['frame'],original_unchanged=True,
                        scripted_save_ms=scripted_save_ms,reopened_positions=2,attempted_positions=2,
                        checks=['grouped faces','feedback and undo','zoomed rectangle geometry','edit verification',
                                'isolated region recheck','two batches and filtered reopen','empty timeline point',
                                'random check and read','unsampled seek','interval note and recheck','clip playback',
                                'supplement reopen','1080x720','zoomed face switching','remove and restore',
                                'cancel recheck without saving','case metadata and default permissions',
                                'case search and filtered CSV','reopen exact case','default privacy',
                                'illustrated PDF pagination and preview','report to review location',
                                'video PDF and TXT cross-reference','small case library and return',
                                'concealed second review and source de-duplication','blind video playback and cancel',
                                'comparison photo zoom and release','reference video playback and alignment'],messages=messages)
            (output/'report.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
            print(json.dumps(report,ensure_ascii=True))
        except Exception:
            snap('failure')
            print('Last warnings:',messages[-10:],flush=True)
            raise
        finally:
            c.shutdown()
            w.close()
            engine.deleteLater()
            QTest.qWait(250)
    app.quit()


if __name__=='__main__':
    main()
