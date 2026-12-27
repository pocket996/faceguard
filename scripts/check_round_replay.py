"""Replay the 135 field opinions in a disposable store. Print aggregate checks only."""
from collections import Counter
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import qInstallMessageHandler
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication

from scripts.import_field_cases import import_cases
from faceguard.cases import CaseLibrary
from faceguard.history import HistoryStore
from faceguard.review import ReviewSession

SOURCE = ROOT / 'outputs/field-20261227/cases.jsonl'
REASON = '仅供临时回放的备注FG9225'
ACTIONS = dict(verified='已核实', insufficient='依据不足', pending='保留待核实',
               skipped='跳过', remaining='未处理')


class CheckFailed(Exception):
    """Only fixed labels may be emitted on failure."""


def check(ok, label):
    if not ok:
        raise CheckFailed(label)


def fingerprint(paths):
    signatures = []
    for path in paths:
        stat = path.stat()
        with path.open('rb') as stream:
            signatures.append((stat.st_mtime_ns, hashlib.file_digest(stream, 'sha256').digest()))
    return signatures


@contextmanager
def session(database):
    history = HistoryStore(database)
    review = ReviewSession(history)
    library = CaseLibrary(history, review)
    try:
        yield library
    finally:
        library.preview.shutdown()
        review.shutdown()


def snapshot(history):
    with history.connect() as db:
        records = list(db.execute('SELECT * FROM records ORDER BY id'))
        batches = list(db.execute('SELECT * FROM detection_batches ORDER BY batch_id'))
        notes = {batch + '/' + key: json.loads(payload) for batch, key, payload in db.execute(
            'SELECT batch_id,id,payload_json FROM review_notes')}
    return records, batches, notes


def verify_reports(folder, rows, started, initial, actions, report):
    from faceguard.round_report import export_round_report

    codes = [r['code'] for r in initial]
    check(len(set(codes)) == 135 and [r['code'] for r in rows] == codes, 'snapshot_order')
    for original, exported in zip(initial, rows):
        check(exported['action'] == actions.get(original['id'], 'remaining'), 'snapshot_action')
        for label in ('kindLabel', 'taskLabel', 'issueLabel'):
            check(exported[label] == original[label], 'snapshot_label')

    pdf, txt = folder / '本轮复核.pdf', folder / '本轮复核.txt'
    for path in (pdf, txt):
        export_round_report(path, rows, started)
    doc = QPdfDocument()
    try:
        check(doc.load(str(pdf)) == QPdfDocument.Error.None_, 'pdf_open')
        pages = [doc.getAllText(i).text() for i in range(doc.pageCount())]
        check(len(pages) > 1 and all(p.strip() for p in pages), 'pdf_pages')
    finally:
        doc.close()
        del doc  # Release Qt's Windows file handle before temporary directory cleanup.

    private = {REASON, '实测1227', 'file://', 'datasets/faceguard'}
    for r in initial:
        private.update(r[k] for k in ('fileName', 'recordId', 'noteId', 'batchId', 'revision',
                                      'source', 'scene', 'group', 'reason', 'title') if r[k])
    for kind, raw in [('pdf', ''.join(pages)), ('txt', txt.read_text(encoding='utf-8-sig'))]:
        text = ''.join(raw.split())
        check('本轮复核报告' in text and all(v in text for v in ACTIONS.values()), kind + '_chinese')
        check(re.findall(r'FG-[A-F0-9]{16}', text) == codes, kind + '_code_order')
        for row in rows:
            detail = ''.join(row[k] for k in ('code', 'kindLabel', 'taskLabel', 'issueLabel'))
            check(detail + ACTIONS[row['action']] in text, kind + '_detail')
        normalized = text.replace('\\', '/').casefold()
        check(not any(''.join(v.split()).casefold() in normalized for v in private), kind + '_private_fields')
        check(not re.search(r'[a-z]:/', normalized), kind + '_path')
    check(not re.search(rb'/Subtype\s*/Image\b', pdf.read_bytes()), 'pdf_media')
    report.update(pdf_pages=len(pages), matched_codes=len(codes), text_and_pdf=True,
                  private_fields_absent=True)


def replay(folder, report):
    database = folder / 'temporary.sqlite3'
    paths = [Path(json.loads(s)['path']) for s in SOURCE.read_text(encoding='utf-8-sig').splitlines() if s.strip()]
    check(len(paths) == 134 and all(p.is_absolute() and not p.drive.startswith('\\') for p in paths),
          'local_fixture')
    before = fingerprint([SOURCE, *paths])
    loaded = import_cases(SOURCE, database, apply=True)
    check((loaded['new_records'], loaded['new_batches'], loaded['new_notes']) == (134, 134, 135), 'import')
    with session(database) as library:
        records, batches, notes = snapshot(library.history)
        library.setFilters({'query': '实测1227', 'status': 'pending'})
        initial = list(library.rows)
        media = Counter(r['kind'] for r in initial)
        check(media == {'image': 121, 'video': 14}, 'media')
        report.update(files=134, opinions=len(initial), media=media)
        keys = [r['id'] for r in initial]
        check(library.startRound(), 'start')
        started = library.roundInfo['started']
        actions = dict(zip(keys, ('verified', 'insufficient', 'pending', 'skipped')))
        for key, action in actions.items():
            if action == 'skipped':
                check(library.skipRound(key), 'skip')
            else:
                check(library.save(key, dict(status=action, reason=REASON)), 'save')
        # Pause away from the first remaining item, so a reset to the top cannot pass.
        cursor = keys[16]
        check(library.pauseRound(cursor) and not library.roundInfo['active'], 'pause')

    with session(database) as library:
        saved = library.savedRound
        check(not library.roundInfo['active'] and saved['total'] == 135 and
              saved['remaining'] == 131 and saved['started'] == started, 'restart')
        check(library.resumeRound(), 'resume')
        info = library.roundInfo
        check(info['active'] and info['current'] == cursor and info['started'] == started, 'cursor')
        check([r['id'] for r in info['rows']] == keys[4:], 'remaining_order')
        check(all(info[action] == 1 for action in actions.values()), 'restored_counts')
        report.update(resumed=True, remaining_at_resume=len(info['rows']))
        check(library.save(cursor, dict(status='insufficient', reason=REASON)), 'save_after_resume')
        actions[cursor] = 'insufficient'
        verify_reports(folder, library.roundReportRows(), started, initial, actions, report)
        report['actions'] = Counter(actions.get(k, 'remaining') for k in keys)
        check(library.endRound(), 'end')

    with session(database) as library:
        check(not library.roundInfo['active'] and not library.savedRound, 'cleared_on_restart')
        current_records, current_batches, current_notes = snapshot(library.history)
        check((current_records, current_batches) == (records, batches), 'original_records')
        check(current_notes.keys() == notes.keys(), 'note_set')
        for key, old in notes.items():
            new = current_notes[key]
            if key in actions and actions[key] != 'skipped':
                old = dict(old, status=actions[key], reason=REASON, updated=new['updated'])
            check(old == new, 'unexpected_note_edit')
    check(fingerprint([SOURCE, *paths]) == before, 'changed_source')
    report.update(progress_cleared=True, only_expected_edits=True, sources_unchanged=True)


def main():
    qInstallMessageHandler(lambda *_: None)
    app = QApplication([])
    fonts = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'Fonts'
    for name in ('msyh.ttc', 'msyhbd.ttc', 'simsun.ttc', 'arial.ttf'):
        if (fonts / name).is_file():
            QFontDatabase.addApplicationFont(str(fonts / name))
    app.setFont(QFont('Microsoft YaHei UI', 10))
    report = dict(passed=False, temporary_database=True)
    try:
        with tempfile.TemporaryDirectory(prefix='faceguard-round-') as folder:
            replay(Path(folder), report)
        report['passed'] = True
    except Exception as error:
        report['failed_check'] = str(error) if isinstance(error, CheckFailed) else type(error).__name__
    finally:
        app.quit()
    print(json.dumps(report, ensure_ascii=True))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
