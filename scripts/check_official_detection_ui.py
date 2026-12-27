"""Exercise the Qt detection workflow. A repeated-photo clip tests UI, not accuracy."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import time
import faulthandler
import copy
from contextlib import ExitStack
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from PySide6.QtCore import QObject, QPointF, QMetaObject, QSettings, Qt, QUrl, qInstallMessageHandler
from PySide6.QtGui import QFont, QImage, QImageReader, QPainter
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from faceguard.app import AppController, UI_DIRECTORY
from faceguard.data_locations import data_location


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--photo', type=Path, help='Local portrait, defaults to the first LFW JPG')
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--video', type=Path, help='Local video with faces, defaults to the first FF++ MP4')
    source.add_argument('--sample-video', action='store_true',
                        help='Encode a temporary two-second video repeating the photo for UI checks only')
    parser.add_argument('--output', type=Path, default=ROOT / 'outputs/heatmaps-check-20261101')
    parser.add_argument('--edge-cases', action='store_true',
                        help='Use a clear single portrait to test a two-copy layout and a blank canvas')
    args = parser.parse_args()
    if args.photo is None:
        args.photo = next(data_location('lfw').rglob('*.jpg'), None)
    if not args.photo or not args.photo.is_file():
        parser.error('No portrait found. Provide --photo PATH to a local photo with a detectable face.')
    if not args.sample_video:
        if args.video is None:
            args.video = next(data_location('ffpp').rglob('*.mp4'), None)
        if not args.video or not args.video.is_file():
            parser.error('No video found. Provide --video PATH or --sample-video.')
    return args


def write_sample_video(photo, directory):
    import cv2
    import numpy as np
    from PIL import Image, ImageOps

    with Image.open(photo) as source:
        image = ImageOps.exif_transpose(source).convert('RGB')
    image.thumbnail((960, 960))
    frame = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
    frame = cv2.copyMakeBorder(frame, 0, image.height % 2, 0, image.width % 2, cv2.BORDER_REPLICATE)
    video = Path(directory) / 'repeated-photo-ui-fixture.avi'
    writer = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*'MJPG'), 12, frame.shape[1::-1])
    try:
        if not writer.isOpened():
            raise RuntimeError('OpenCV could not create an MJPEG video. Provide --video PATH instead.')
        for _ in range(24):
            writer.write(frame)
    finally:
        writer.release()
    return video


def main():
    args = parse_args()
    output = args.output
    output.mkdir(parents=True, exist_ok=True)
    trace = (output / 'thread-traces.txt').open('w', encoding='utf-8')
    faulthandler.dump_traceback_later(25, repeat=True, file=trace)
    messages = []
    qInstallMessageHandler(lambda kind, context, text: messages.append(text))
    app = QApplication([])
    app.setFont(QFont('Microsoft YaHei UI', 10))
    QQuickStyle.setStyle('Basic')
    def wait(predicate, timeout=90):
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            QTest.qWait(50)
            time.sleep(.01)  # Give Python imports/inference in QThread time to acquire the GIL.
        assert predicate(), 'UI timed out: ' + '\n'.join(messages[-10:])
    with tempfile.TemporaryDirectory() as directory, ExitStack() as cleanup:
        photo = args.photo
        video = write_sample_video(photo, directory) if args.sample_video else args.video
        controller = AppController(QSettings(str(Path(directory) / 'prefs.ini'), QSettings.Format.IniFormat),
                                   history_path=Path(directory) / 'history.sqlite3')
        last_stage = [None]
        def log_stage():
            stage = controller.progressText.split(' · ')[0]
            if stage and stage != last_stage[0]:
                print(stage.encode('ascii', errors='backslashreplace').decode(), flush=True)
                last_stage[0] = stage
        controller.changed.connect(log_stage)
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty('controller', controller)
        engine.load(QUrl.fromLocalFile(str(UI_DIRECTORY / 'Main.qml')))
        assert engine.rootObjects(), '\n'.join(messages)
        window = engine.rootObjects()[0]
        controller.window = window
        def close_window():
            controller.shutdown()
            if not controller.busy:
                controller.clearFile()
            window.close()
            engine.deleteLater()
            QTest.qWait(200)
        cleanup.callback(close_window)
        result_page = window.findChild(QObject, 'resultPage')
        entry = window.findChild(QQuickItem, 'resultsEntry')
        start = window.findChild(QQuickItem, 'startDetection')
        QTest.qWait(500)

        def click(item, x=None):
            assert item.isVisible() and item.width() > 0 and item.height() > 0, item.objectName()
            pos = QPointF(item.width() / 2 if x is None else x, item.height() / 2)
            QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(pos).toPoint())

        def check_entry_disabled():
            assert not entry.isEnabled()
            click(entry)
            assert window.property('activePage') == 'workspace'

        def visible_items(parent, name):
            if parent.objectName() == name and parent.isVisible():
                yield parent
            for child in parent.childItems():
                yield from visible_items(child, name)

        def check_boxes(expected):
            boxes = list(visible_items(window.contentItem(), 'faceMarker'))
            assert len(boxes) == len(expected) > 0
            for box in boxes:
                row = next(m for m in expected if m['detail'] == box.property('detailIndex'))
                parent = box.parentItem()
                assert box.width() > 0 and box.height() > 0
                assert abs(box.x() - row['x'] * parent.width()) < .1
                assert abs(box.y() - row['y'] * parent.height()) < .1
                assert abs(box.width() - row['w'] * parent.width()) < .1
                assert abs(box.height() - row['h'] * parent.height()) < .1
            return boxes

        def capture(name):
            QTest.qWait(250)
            assert window.grabWindow().save(str(output / (name + '.png')))

        def check_evidence(name):
            selected = controller.selectedDetailIndex
            expected = controller.resultDetails[selected].get('frame_index', -1)
            click(window.findChild(QQuickItem, 'saveReport'))
            wait(lambda: window.property('activePage') == 'report')
            QTest.qWait(150)
            click(window.findChild(QQuickItem, 'reportEvidence'))
            inspect = window.findChild(QQuickItem, 'evidenceLocate')
            wait(lambda: inspect.isVisible() and inspect.isEnabled(), 15)
            assert controller.report.evidenceDetail == selected
            assert controller.report.evidence['frame'] == expected
            check_boxes(controller.report.evidenceMarkers)
            capture(name)
            heatmap = window.findChild(QQuickItem, 'evidenceHeatmap')
            overlay = window.findChild(QQuickItem, 'evidenceOverlay')
            click(heatmap)
            wait(lambda: overlay.isVisible(), 15)
            assert overlay.property('source') == controller.heatmapUrl
            assert controller.selectedDetailIndex == selected
            capture(name + '-overlay')
            click(heatmap)
            wait(lambda: not overlay.isVisible(), 5)
            click(window.findChild(QQuickItem, 'reportBack'))
            wait(lambda: window.property('activePage') == 'results')
            assert controller.selectedDetailIndex == selected
            assert controller.report.frameUrl.isEmpty()

        check_entry_disabled()
        assert controller.load_file(photo), controller.errorText
        wait(lambda: controller.photoMarkers and window.property('mediaImageReady'))
        assert not controller.hasResult
        check_boxes(controller.photoMarkers)
        capture('00-photo-located')
        check_entry_disabled()
        assert start.isEnabled()
        click(start)
        assert controller.busy
        assert not entry.isEnabled()
        character = window.findChild(QObject, 'ditingCharacter')
        wait(lambda: character.property('listening') > .99 or not controller.busy, timeout=5)
        if controller.busy:
            capture('00-detecting-listening')
        wait(lambda: not controller.busy)
        wait(lambda: character.property('listening') < .01, timeout=5)
        assert controller.hasResult, controller.errorText
        assert not controller._result.get('errors'), controller._result
        assert window.property('activePage') == 'workspace', 'Detection must not navigate away from the workspace'
        capture('00-photo-completed-workspace')
        assert entry.isEnabled()
        click(check_boxes(controller.photoMarkers)[0])
        assert window.property('activePage') == 'results'
        assert controller.resultDetails, 'The supplied photo needs a detectable face.'
        original_result = copy.deepcopy(controller._result)
        assert window.findChild(QObject, 'saveReport').property('enabled')
        controller.selectDetail(0)
        wait(lambda: not controller._preview_workers)
        assert not controller.heatmapUrl.isEmpty(), controller.heatmapStatus
        wait(lambda: result_page.property('heatmapReady'))
        assert not controller.selectedFrameUrl.isEmpty()
        check_boxes(controller.detailMarkers)
        mode = window.findChild(QQuickItem, 'markerMode')
        click(mode)
        QTest.qWait(100)
        assert len(list(visible_items(window.contentItem(), 'faceLandmark'))) == sum(len(m['points']) for m in controller.detailMarkers)
        capture('01-photo-landmarks')
        click(mode)
        assert not list(visible_items(window.contentItem(), 'faceMarker'))
        click(mode)
        result_page.setProperty('zoom', 1.5)
        QTest.qWait(100)
        check_boxes(controller.detailMarkers)
        result_page.setProperty('zoom', 1)
        result_page.setProperty('viewMode', 2)
        capture('01-photo-results')
        check_boxes(controller.detailMarkers)
        for index in range(len(controller.resultDetails)):
            controller.selectDetail(index)
            wait(lambda: not controller._preview_workers)
            assert not controller.heatmapUrl.isEmpty(), controller.heatmapStatus
            capture(f'01-photo-heatmap-{index}')
        # Explanation is separate from prediction: not one existing value changes.
        explained = copy.deepcopy(controller._result)
        for item in explained['results'].values():
            for face in item['face_results']:
                assert face.pop('heatmap')['model_sha256'] == item['model_sha256']
        assert explained == original_result
        summary = window.findChild(QObject, 'resultSummaryScroll').property('contentItem')
        summary.setProperty('contentY', max(0, summary.property('contentHeight') - summary.property('height')))
        capture('01b-readable-photo-detail')
        check_evidence('01c-photo-evidence')
        controller.export_report(output / 'photo-report.json')
        controller.export_report(output / 'photo-report.txt')
        controller.export_report(output / 'photo-report.pdf')
        identifier = controller.historyRecords[0]['id']
        controller.clearFile()
        assert controller.reopenRecord(identifier) and controller.hasResult
        with patch('faceguard.inference.heatmaps.load_detector', side_effect=AssertionError('history must use saved map')):
            controller.selectDetail(0)
            wait(lambda: not controller._preview_workers)
        assert not controller.heatmapUrl.isEmpty(), controller.heatmapStatus
        wait(lambda: result_page.property('heatmapReady'))
        capture('02-restored-results')
        if args.edge_cases:
            # Temporary geometry fixtures. The two positions show the same subject.
            reader = QImageReader(str(photo))
            reader.setAutoTransform(True)
            portrait = reader.read().scaledToHeight(500, Qt.SmoothTransformation)
            canvas = QImage(2 * portrait.width(), 500, QImage.Format_RGB32)
            canvas.fill(Qt.white)
            blank, pair = Path(directory) / 'blank.png', Path(directory) / 'pair.png'
            assert canvas.save(str(blank))
            painter = QPainter(canvas)
            painter.drawImage(0, 0, portrait)
            painter.drawImage(portrait.width(), 0, portrait)
            painter.end()
            assert canvas.save(str(pair))
            assert controller.load_file(pair)
            wait(lambda: len(controller.photoMarkers) == 2)
            controller.startDetection()
            wait(lambda: not controller.busy)
            assert len(controller.resultDetails) == 4
            capture('02-pair-workspace')
            click(check_boxes(controller.photoMarkers)[1])
            wait(lambda: not controller._preview_workers and result_page.property('heatmapReady'))
            assert controller.selectedDetailIndex == 1
            capture('02-pair-selected')
            click(check_boxes(controller.detailMarkers)[0])
            wait(lambda: not controller._preview_workers and result_page.property('heatmapReady'))
            assert controller.selectedDetailIndex == 0
            assert controller.load_file(blank)
            wait(lambda: controller.locationText == '未找到人脸')
            assert not controller.photoMarkers
            controller.startDetection()
            wait(lambda: not controller.busy)
            assert controller.hasResult and not controller.hasFaces and not controller.resultDetails
            assert all(row['state'] == 'unavailable' for row in controller.overviewRows)
            capture('02-no-face')
            click(entry)
            wait(lambda: window.property('activePage') == 'results')
            click(window.findChild(QQuickItem, 'enterReview'))
            wait(lambda: window.property('activePage') == 'review'
                 and window.findChild(QQuickItem, 'reviewCanvas').property('ready'))
            no_face = controller.review
            assert not no_face.photoGroups and not no_face.markers
            assert not {'疑似漏报', '疑似误报'} & set(no_face.choices)
            click(window.findChild(QQuickItem, 'drawFace'))
            assert window.findChild(QQuickItem, 'reviewCanvas').property('drawing')
            capture('02-no-face-review')
            # Qt resolves window shortcuts against the active native window.
            if not window.isActive():
                window.requestActivate()
                wait(window.isActive, timeout=5)
            QTest.keyClick(window, Qt.Key_Escape)
            wait(lambda: not window.findChild(QQuickItem, 'reviewCanvas').property('drawing'))
            click(window.findChild(QQuickItem, 'reviewToWorkspace'))
        assert controller.load_file(video), controller.errorText
        check_entry_disabled()
        controller.startDetection()
        controller.cancelDetection()
        wait(lambda: not controller.busy)
        assert not controller.hasResult
        assert controller.historyRecords[0]['status'] == 'cancelled'
        check_entry_disabled()
        wait(lambda: character.property('listening') < .01, timeout=5)
        controller.startDetection()
        wait(lambda: not controller.busy)
        assert controller.hasResult, controller.errorText
        assert controller._result['sampling'] == 'adaptive_review'
        assert controller._result['observations']
        wait(lambda: character.property('listening') < .01, timeout=5)
        assert window.property('activePage') == 'workspace', 'Video completion must also stay on the workspace'
        assert controller.resultDetails, 'The video needs detectable faces to check the timeline.'
        assert entry.isEnabled()
        click(entry)
        assert window.property('activePage') == 'results'
        controller.selectDetail(0)
        wait(lambda: not controller._preview_workers)
        assert not controller.heatmapUrl.isEmpty(), controller.heatmapStatus
        wait(lambda: result_page.property('heatmapReady'))
        from PIL import Image
        with Image.open(controller.heatmapUrl.toLocalFile()) as overlay, Image.open(controller.selectedFrameUrl.toLocalFile()) as frame:
            assert overlay.size == frame.size
            grid = controller.resultDetails[controller.selectedDetailIndex]['heatmap']['grid']
            assert grid and all(row and all(0 <= v <= 1 for v in row) for row in grid)
            positive = any(value > 0 for row in grid for value in row)
            assert (overlay.getchannel('A').getbbox() is not None) == positive
        capture('03-video-results')
        check_boxes(controller.detailMarkers)
        replay = window.findChild(QQuickItem, 'playSelectedClip')
        clip = window.findChild(QObject, 'clipReview')
        if controller.selectedClip:
            click(replay)
            wait(lambda: clip.property('ready') or clip.property('errorText'))
            assert clip.property('ready'), clip.property('errorText')
            wait(lambda: clip.property('currentMs') > clip.property('startMs'))
            capture('03-clip')
            QMetaObject.invokeMethod(clip, 'close')
            wait(lambda: not clip.property('visible'))
            assert not clip.property('ready')
        else:
            assert not replay.isVisible()
        highlights = controller.videoTimeline.get('playback', [])
        checked_playback = bool(highlights and controller.selectedClip)
        if checked_playback:
            summary.setProperty('contentY', 0)
            QTest.qWait(150)
            click(window.findChild(QQuickItem, 'playHighlights'))
            wait(lambda: clip.property('ready') or clip.property('errorText'), 15)
            assert clip.property('ready'), clip.property('errorText')
            assert abs(clip.property('centerMs') - highlights[0]['center'] * 1000) <= 1
            capture('03a-highlight')
            click(window.findChild(QQuickItem, 'clipLocate'))
            wait(lambda: not clip.property('visible') and not controller._preview_workers)
            assert controller.selectedDetailIndex == highlights[0]['detail']
        # Click the last and first selectable ticks, accounting for no-face frames at either end.
        timeline = window.findChild(QQuickItem, 'videoTimeline')
        track = window.findChild(QQuickItem, 'timelineTrack')
        assert timeline.isVisible()
        points = [p for p in controller.videoTimeline['samples'] if p['count']]
        assert len(points) >= 2, 'Timeline navigation requires faces in at least two sampled frames.'
        for point in (points[-1], points[0]):
            click(track, round(5 + point['position'] * (track.width() - 10)))
            wait(lambda: not controller._preview_workers)
            expected = point['alerts'][0] if point['alerts'] else point['first']
            assert controller.selectedDetailIndex == expected
            assert not controller.heatmapUrl.isEmpty(), controller.heatmapStatus
            assert controller.resultDetails[expected]['heatmap']['frame_index'] == point['frame']
            wait(lambda: result_page.property('heatmapReady'))
        assert points[0]['frame'] == controller.resultDetails[0]['frame_index']
        assert points[-1]['frame'] == controller.resultDetails[-1]['frame_index']
        # Rapid clicks settle on the last selected frame, without concurrent models.
        last = len(controller.resultDetails) - 1
        controller.selectDetail(0)
        controller.selectDetail(min(1, last))
        controller.selectDetail(last)
        wait(lambda: not controller._preview_workers)
        assert controller.selectedDetailIndex == last
        assert not controller.heatmapUrl.isEmpty(), controller.heatmapStatus
        check_evidence('03b-video-evidence')
        # Cancel after the decoder has supplied a preview; don't attach a late map.
        controller.selectDetail(0)
        controller.cancelDetail()
        wait(lambda: not controller._preview_workers)
        assert controller.heatmapUrl.isEmpty()
        controller.selectDetail(0)
        wait(lambda: not controller._preview_workers)
        wait(lambda: result_page.property('heatmapReady'))
        controller.export_report(output / 'video-report.json')
        window.resize(1080, 720)
        capture('04-compact-results')
        summary.setProperty('contentY', max(0, summary.property('contentHeight') - summary.property('height')))
        capture('04b-readable-compact-detail')
        window.setProperty('activePage', 'history')
        capture('05-detected-history')
        assert not any('reference_run' in str(getattr(m, '__file__', '')) for m in list(sys.modules.values()) if m)
        errors = [message for message in messages if any(term in message for term in ('.qml:', 'ReferenceError', 'TypeError', 'is not a type', 'Cannot assign', 'Binding loop', 'Unable to assign', 'Failed to create', 'recursive rearrange'))]
        assert not errors, '\n'.join(errors)
        report = dict(passed=True, scope='UI regression only, not a model accuracy evaluation',
                      video_source='temporary repeated still photo, 24 MJPEG frames at 12 fps' if args.sample_video else 'local video',
                      timeline_frames=[points[0]['frame'], points[-1]['frame']], first_video_map_has_response=positive,
                      checks=['actual photo dual inference + separate positive-logit Grad-CAM maps', 'stored scores/thresholds/decisions unchanged', 'completion stays on workspace; explicit results entry', 'face preview', 'PDF/text report + technical JSON API', 'history reload without loading a model',
                                          'YuNet preview before detection', 'clickable photo boxes, landmark toggle, zoom and comparison geometry',
                                          'results entry disabled before completion and after cancellation', 'timeline clicks at both selectable endpoints',
                                          'cooperative cancellation', 'actual adaptive video inference', 'video face preview',
                                          'photo evidence follows selected task', 'video evidence follows selected frame',
                                          'report heatmap matches the selected photo and video detail',
                                          'video heatmap/decoded-frame geometry', 'latest frame wins rapid selection', 'heatmap cancellation', '1080x720 results', 'independent runtime imports'], messages=messages)
        if args.edge_cases:
            report['checks'].extend(['two copies of portrait, select second face then first', 'blank canvas returns no verdict',
                                     'no-face review opens and permits manual selection without a classifier verdict'])
        if controller.selectedClip:
            report['checks'].append('open, play and close local context video from selected detail')
        if checked_playback:
            report['checks'].append('open alert playback and return to its highest-scoring face')
            report['playback_stops'] = len(highlights)
            report['all_highlights'] = len(controller.videoTimeline['highlights'])
        (output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=True, indent=2))
    app.quit()
    faulthandler.cancel_dump_traceback_later()
    trace.close()


if __name__ == '__main__':
    main()
