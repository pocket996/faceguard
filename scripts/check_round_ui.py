"""Restart the desktop in another process with the same isolated synthetic library."""
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]


def begin(window, controller, root):
    from scripts.check_case_stats import controls, QTest, Qt
    items, item, click, snap = controls(window)
    QTest.qWait(250)
    click('casesEntry')
    click('caseRoundStart')
    library = controller.cases
    page = item('casePage')
    ordered = [row['id'] for row in library.roundInfo['rows']]
    assert len(ordered) == 36
    click('caseSkip')
    item('caseStatus').setProperty('currentIndex', 1)
    item('caseReason').setProperty('text', '测试草稿不应出现在报告里')
    click('caseSave')
    item('caseStage').setProperty('currentIndex', 1)
    click('caseSave')
    assert library.roundInfo['verified'] == library.roundInfo['pending'] == library.roundInfo['skipped'] == 1
    item('caseList').forceActiveFocus()
    QTest.keyClick(window, Qt.Key_Down)
    QTest.qWait(120)
    assert page.property('currentId') == ordered[4]
    click('caseBack')
    assert library.savedRound['remaining'] == 33
    click('caseSearch')
    item('caseSearch').setProperty('text', '不会匹配的关键字')
    QTest.keyClick(window, Qt.Key_Return)
    QTest.qWait(80)
    assert not library.rows and items('caseRoundResume') and not items('caseRoundStart')
    click('caseRoundResume')
    assert page.property('currentId') == ordered[4]
    click('caseSkip')
    assert page.property('currentId') == ordered[5]
    # Terminate with the round still open. Do not explicitly pause or seed the next process.
    (root / 'expected.json').write_text(json.dumps(ordered), encoding='utf-8')
    assert window.close()


def resume(window, controller, root):
    from scripts.check_case_stats import controls, QTest, wait, OUTPUT
    from PySide6.QtPdf import QPdfDocument

    items, item, click, snap = controls(window)
    ordered = json.loads((root / 'expected.json').read_text(encoding='utf-8'))
    window.resize(1080, 720)
    QTest.qWait(250)
    click('casesEntry')
    page, library = item('casePage'), controller.cases
    assert not page.property('reviewing') and library.savedRound['remaining'] == 32
    snap('continue')
    click('caseRoundResume')
    assert page.property('currentId') == ordered[5] and library.roundInfo['total'] == 36
    assert library.preview.url.isEmpty()
    click('caseRoundExport')
    assert item('roundCount_remaining').property('text') == '32'
    assert item('roundCount_skipped').property('text') == '2'
    assert item('roundIssueChart').property('count') > 1
    snap('report-compact')
    click('roundIssueBar')
    assert item('roundIssueDetails').property('count') > 0
    snap('report-details')
    click('roundShowIssues')
    window.resize(1380, 860)
    snap('report')
    snapshot = library.roundReportRows()
    for fmt in ('txt', 'pdf'):
        file = OUTPUT / ('synthetic-round.' + fmt)
        with patch('faceguard.round_export.QFileDialog.getSaveFileName', return_value=(str(file), '')):
            click('roundExport' + fmt.title())
        wait(lambda: not library.roundReport.busy, 'export_timeout')
        assert not library.roundReport.error and '已导出' in item('roundReportNotice').property('text')
        if fmt == 'txt':
            text = file.read_text(encoding='utf-8-sig')
        else:
            pdf = QPdfDocument()
            assert pdf.load(str(file)) == QPdfDocument.Error.None_
            text = ''.join(pdf.getAllText(i).text() for i in range(pdf.pageCount()))
            pdf.close()
        assert '测试草稿' not in text and 'demo' not in text
        assert all(r['code'] in text for r in snapshot)
    first_issue = library.roundReport.summary['issues'][0]['label']
    pending = next(row for row in library.roundInfo['rows'] if row['issueLabel'] == first_issue)
    click('roundIssueBar')
    click('roundLocate')
    assert page.property('currentId') == pending['id']
    assert not library.roundReport.summary
    # Simulate a second window moving its cursor after this one loaded.
    from faceguard.history import HistoryStore
    other = HistoryStore(library.history.path)
    before = other.load_round()
    assert before['current'] == pending['id']
    newer = dict(before, token='another-window', current=ordered[6])
    other.store_round(newer, before['token'])
    click('caseSkip')
    assert library.roundConflict and other.load_round() == newer
    click('caseBack')
    assert page.property('currentId') == ordered[6] and not library.roundConflict
    # A failed read must not be mistaken for an empty, completed round.
    with patch.object(library.history, 'case_entries', side_effect=sqlite3.OperationalError()):
        click('caseRoundExport')
        assert library.readError and '读取失败' in item('caseNotice').property('text')
        assert not items('caseRoundFinish') and not library.roundReport.summary
        click('caseBack')
        assert library.roundConflict and other.load_round() == newer
    click('caseBack')
    assert not library.readError and page.property('currentId') == ordered[6]
    click('caseRoundFinish')
    click('dialogCancel')
    assert page.property('currentId') == ordered[6]
    click('caseRoundFinish')
    click('dialogConfirm')
    assert not page.property('reviewing') and not library.savedRound and items('caseRoundStart')
    assert not library.history.load_round()


if __name__ == '__main__':
    if len(sys.argv) == 1:
        with tempfile.TemporaryDirectory(prefix='faceguard-restart-') as tmp:
            for phase in ('begin', 'resume'):
                subprocess.run([sys.executable, '-B', __file__, phase, tmp], check=True, timeout=100)
        print(json.dumps(dict(passed=True, isolated_processes=2, synthetic_opinions=36,
                              remaining=32, checked_reports=['pdf', 'txt'])))
    else:
        from scripts.check_case_stats import run_window, seed
        directory = Path(sys.argv[2])
        assert directory.name.startswith('faceguard-restart-')
        if sys.argv[1] == 'begin':
            run_window(directory, seed, begin)
        elif sys.argv[1] == 'resume':
            run_window(directory, None, resume)
        else:
            raise ValueError('Unknown test step')
