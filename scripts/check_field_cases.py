"""用临时历史库在离屏窗口中检查实测案例的筛选、重开和复核定位。"""
import argparse
from collections import Counter
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sys
import tempfile
import time

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['QT_QUICK_BACKEND'] = 'software'
os.environ['QML_DISABLE_DISK_CACHE'] = '1'

from PySide6.QtCore import QPointF, QSettings, Qt, QUrl, qInstallMessageHandler
from PySide6.QtGui import QFont
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QSGRendererInterface
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.import_field_cases import batch_id, import_cases, note_id, record_id
from faceguard.app import AppController, UI_DIRECTORY
from faceguard.cases import case_code
from faceguard.detection import detail_records
from faceguard.history import HistoryStore
from faceguard.backup import create_backup, preview_backup, restore_backup

QUERY = '实测1227'
OUTPUT = ROOT / 'outputs/field-20261227/ui-check.json'


class CheckFailed(Exception):
    """Only fixed check names may appear in the report, never media or Qt messages."""


def check(ok, name):
    if not ok:
        raise CheckFailed(name)


def wait(condition, name):
    end = time.monotonic() + 20
    while not condition():
        check(time.monotonic() < end, name)
        QTest.qWait(20)
        time.sleep(.01)


@contextmanager
def private_media_io():
    # FFmpeg can print the full input URL directly to native stderr, bypassing Qt's handler.
    previous = os.dup(2)
    try:
        with open(os.devnull, 'wb') as sink:
            os.dup2(sink.fileno(), 2)
            yield
    finally:
        os.dup2(previous, 2)
        os.close(previous)


def expected_cases(source):
    """Expectations come directly from the manifest, independently of SQLite and QML."""
    cases = {}
    with source.open(encoding='utf-8-sig') as stream:
        for line in stream:
            if not line.strip():
                continue
            row = json.loads(line)
            sample, result = row['sample_id'], row['result']
            details = detail_records(result)
            for index, note in enumerate(row['notes']):
                if QUERY not in note['case']['scene']:
                    continue
                identity = note.get('id') or note_id(sample, index)
                detail = note.get('detail', -1)
                target = details[detail] if detail >= 0 else {}
                key = (record_id(sample), batch_id(sample), identity)
                cases[key] = dict(note=note, target=target, result=result, detail=detail,
                                  frame=note.get('frame', target.get('frame_index', -1)))
    check(cases, 'empty_field_selection')
    return cases


def representatives(cases):
    samples = {}
    video_rank = None
    for key, entry in cases.items():
        note = entry['note']
        if entry['result']['media_type'] == 'video':
            # Prefer a nonzero frame with a concrete detection over the default first frame.
            rank = (entry['frame'] > 0, entry['detail'] >= 0)
            if video_rank is None or rank > video_rank:
                video_rank = rank
                samples['video'] = key
        elif note.get('kind') == 'manual':
            samples.setdefault('manual', key)
        elif entry['detail'] >= 0:
            issue = note['case'].get('issue')
            label = issue if issue in ('false_positive', 'false_negative', 'shifted_box') else 'photo'
            samples.setdefault(label, key)
    check(samples, 'no_reopen_target')
    return samples


def visible(parent, name):
    for child in parent.childItems():
        if child.isVisible():
            if child.objectName() == name:
                yield child
            yield from visible(child, name)


def verify_frame(source, frame, displayed):
    """Compare the displayed PNG with a sequential decode, independent of the app's seek."""
    import cv2
    from PIL import Image

    capture = cv2.VideoCapture(source)
    try:
        for _ in range(frame):
            check(capture.grab(), 'video_sequential_read')
        ok, decoded = capture.read()
        check(ok, 'video_decode')
    finally:
        capture.release()
    expected = Image.fromarray(cv2.cvtColor(decoded, cv2.COLOR_BGR2RGB))
    expected.thumbnail((2000, 2000))
    with Image.open(displayed) as actual:
        check(actual.size == expected.size and actual.convert('RGB').tobytes() == expected.tobytes(),
              'video_frame_pixels')


def verify_box(canvas, review, entry):
    note, target = entry['note'], entry['target']
    if note.get('kind') == 'manual':
        boxes = [box for box in visible(canvas, 'manualBox') if box.property('selected')]
        expected = note['rect']
        check(any(b['id'] == review.focusId and b['selected'] for b in review.regions), 'manual_focus')
    elif target.get('detected_bbox'):
        boxes = [box for box in visible(canvas, 'faceMarker')
                 if box.property('detailIndex') == entry['detail'] and box.property('highlighted')]
        check(review.record == target, 'face_record')
        selected = [marker for marker in review.markers if marker['selected']]
        check(len(selected) == 1 and selected[0]['detail'] == entry['detail'], 'face_focus')
        expected = selected[0]
    else:
        return
    check(len(boxes) == 1, 'selected_box')
    box = boxes[0]
    plane = box.parentItem()
    check(plane.width() > 0 and plane.height() > 0, 'image_bounds')
    actual = (box.x()/plane.width(), box.y()/plane.height(),
              box.width()/plane.width(), box.height()/plane.height())
    check(all(abs(v - expected[k]) < 1e-5 for k, v in zip('xywh', actual)), 'box_position')


def exercise(window, controller, cases, report):
    library, review = controller.cases, controller.review

    def item(name):
        result = next(visible(window.contentItem(), name), None)
        check(result is not None, 'missing_' + name)
        return result

    def click(name):
        control = item(name)
        check(control.isEnabled() and min(control.width(), control.height()) > 0, 'disabled_' + name)
        point = control.mapToScene(QPointF(control.width()/2, control.height()/2)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(120)

    def search(text, count):
        click('caseSearch')
        item('caseSearch').setProperty('text', text)
        QTest.keyClick(window, Qt.Key_Return)
        wait(lambda: len(library.rows) == count and item('caseList').property('count') == count,
             'filtered_count')
        check(item('caseSubtotal').property('text') == f'筛出 {count} / {library.total} 条', 'subtotal')

    wait(window.isExposed, 'window')
    check(window.rendererInterface().graphicsApi() == QSGRendererInterface.GraphicsApi.Software,
          'software_renderer')
    report['renderer'] = 'offscreen/software'
    click('casesEntry')
    check(window.property('activePage') == 'cases', 'open_cases')
    check(library.total == report['new_notes'], 'library_total')
    search('__faceguard_no_matching_field_case__', 0)
    search(QUERY, len(cases))
    rows = {(r['recordId'], r['batchId'], r['noteId']): r for r in library.rows}
    check(rows.keys() == cases.keys(), 'batch_and_note_ids')
    for key, entry in cases.items():
        row, note = rows[key], entry['note']
        check(row['status'] == note.get('status', 'pending') and row['scene'] == note['case']['scene']
              and row['issue'] == note['case']['issue'], 'case_metadata')
        check(not row['allowEval'] and not row['allowTrain'], 'permissions')
    report.update(filtered_notes=len(rows), statuses=dict(Counter(r['status'] for r in rows.values())),
                  media=dict(Counter(r['kind'] for r in rows.values())), reopened=[])
    check(not window.grabWindow().isNull(), 'case_render')
    click('caseStatsToggle')
    stats = library.statistics
    check(stats['notes'] == len(cases) and stats['files'] == len({k[0] for k in cases})
          and stats['batches'] == len({k[1] for k in cases}), 'stats_totals')
    counts = Counter(row['issue'] for row in rows.values())
    check({r['key']: r['notes'] for r in stats['issue']} == dict(counts), 'stats_issues')
    selected = item('caseChartBar').property('bucketKey')
    click('caseChartBar')
    check(len(library.rows) == counts[selected] and all(row['issue']==selected for row in library.rows),
          'drilldown_count')
    click('caseChartBar')
    check(len(library.rows) == len(cases), 'drilldown_reset')
    report['statistics'] = dict(notes=stats['notes'], files=stats['files'], families=stats['families'],
                                batches=stats['batches'], issues=dict(counts), filtered=counts[selected])
    click('caseStatsToggle')
    for label, key in representatives(cases).items():
        if window.property('activePage') != 'cases':
            click('casesEntry')
        entry, note = cases[key], cases[key]['note']
        search(case_code(key[2]), 1)
        check(item('casePage').property('currentId') == rows[key]['id'], 'editor_selection')
        check(item('caseStatus').property('key') == rows[key]['status'], 'editor_status')
        check(library.preview.url.isEmpty(), 'private_until_expanded')
        click('caseEvidenceToggle')
        wait(lambda: item('caseEvidence').property('ready'), 'case_evidence')
        check(library.preview.manual == (note.get('kind') == 'manual'), 'case_box_type')
        if entry['result']['media_type'] == 'video':
            check(library.preview.hint.startswith(f"视频帧 {entry['frame']} · "), 'case_frame')
        if library.preview.box:
            check(item('caseEvidenceBox').width() > 0, 'case_box_visible')
        click('caseOpen')
        wait(lambda: window.property('activePage') == 'review' and review.ready
             and item('reviewCanvas').property('ready'), 'reopen_media')
        check((controller._history_id, controller._batch_id, review.focusId) == key, 'review_selection')
        check(library.preview.url.isEmpty(), 'case_preview_released')
        check(controller._result == entry['result'], 'original_result')
        check(review.currentNote['status'] == rows[key]['status']
              and review.currentNote['reason'] == note.get('reason', ''), 'review_status')
        check(review.reviewFrame == entry['frame'] and review.selectedDetailIndex == entry['detail'],
              'frame_and_detail')
        check(review.video == (label == 'video') and item('reviewImage').property('source') == review.imageUrl,
              'media_source')
        if review.video:
            verify_frame(controller.previewUrl.toLocalFile(), entry['frame'], review.imageUrl.toLocalFile())
            report['video_frame_pixels'] = True
        else:
            check(review.imageUrl == controller.previewUrl, 'photo_source')
        verify_box(item('reviewCanvas'), review, entry)
        check(not window.grabWindow().isNull(), 'review_render')
        report['reopened'].append(label)


def run(source, folder, report):
    database = folder / 'history.sqlite3'
    report.update(import_cases(source, database, apply=True))
    cases = expected_cases(source)
    saved = HistoryStore(database)
    temporary = folder / 'copy.fgbackup'
    info = create_backup(saved, temporary)
    check(info == preview_backup(temporary), 'backup_preview')
    database = folder / 'recovered.sqlite3'
    recovered = HistoryStore(database)
    restore_backup(recovered, temporary, info['sha256'])
    with saved.connect() as previous, recovered.connect() as current:
        for table in ('records','detection_batches','review_notes'):
            query = f'SELECT * FROM {table} ORDER BY 1,2'
            check(previous.execute(query).fetchall() == current.execute(query).fetchall(),
                  'restored_' + table)
    report['backup_matches'] = True
    settings = QSettings(str(folder / 'prefs.ini'), QSettings.Format.IniFormat)
    settings.setValue('reducedMotion', True)
    controller = AppController(settings, history_path=database)
    engine = QQmlApplicationEngine()
    try:
        engine.rootContext().setContextProperty('controller', controller)
        engine.load(QUrl.fromLocalFile(str(UI_DIRECTORY / 'Main.qml')))
        check(engine.rootObjects(), 'load_main')
        controller.window = engine.rootObjects()[0]
        exercise(controller.window, controller, cases, report)
    finally:
        controller.shutdown()
        if controller.window:
            controller.window.close()
        engine.deleteLater()
        QTest.qWait(200)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=OUTPUT)
    args = parser.parse_args()
    source = args.input
    # Qt diagnostics may include paths, URLs or user notes. Retain no messages or screenshots.
    qInstallMessageHandler(lambda *_: None)
    app = QApplication([])
    app.setFont(QFont('Microsoft YaHei UI', 10))
    QQuickStyle.setStyle('Basic')
    report = dict(passed=False, temporary_database=True)
    try:
        with private_media_io(), tempfile.TemporaryDirectory(prefix='faceguard-field-check-') as folder:
            run(source, Path(folder), report)
        report['passed'] = True
    except CheckFailed as error:
        report['failed_check'] = str(error)
    except Exception as error:
        report['failed_check'] = type(error).__name__
    finally:
        app.quit()
    args.output.parent.mkdir(exist_ok=True, parents=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
