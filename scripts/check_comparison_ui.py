"""Exercise batch differences, two-batch case scope and cross-tabs in the desktop window."""
import json
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]
from scripts.check_case_stats import QTest, Qt, QPointF, controls, run_window, seed


def face(number, x, score, task='manipulation'):
    return dict(face_id=number, bbox=[0, 0, 640, 360], detected_bbox=[x, 20, 98, 116],
                score=score, threshold=.75,
                decision='suspected_' + task if score >= .75 else 'no_' + task + '_detected',
                quality=dict(issues=['侧脸'] if x > 200 else []))


def fixtures(store, root):
    seed(store, root)
    sig = dict(size=53010, mtime_ns=2**60 + 1)
    record = store.add(root / '路口短片.mp4', 'video', 'MP4')
    for samples in ([0, 12, 24, 36], [0, 12, 36, 48]):
        obs = [dict(frame_index=i, seconds=i / 24, faces=[face(1, 98, .81)] if i != 12 or 48 in samples else [])
               for i in samples]
        store.set_result(record, dict(media_type='video', source_signature=sig, sampled_frames=4,
                         face_frames=sum(bool(o['faces']) for o in obs), fps=24, model_sha256='a' * 64,
                         observations=obs, legacy_baseline=dict(score=.31, threshold=.9, decision='no_manipulation_detected'),
                         temporal_review=dict(score=.41, threshold=.87, decision='no_review_alerts')), new_batch=True)
    record = store.add(root / '街头合照.jpg', 'image', 'JPG')
    for variant in range(2):
        branches = {}
        for task in ('generation', 'manipulation'):
            shared = task == 'manipulation'
            xs = [280, 52, 430] if variant else [50, 280]
            scores = [.16] * len(xs) if shared else ([.51, .82, .38] if variant else [.32, .87])
            branches[task] = dict(decision='multiple_face_results', model_sha256=('a' if shared or not variant else 'b')*64,
                                  model_label='稳定版' if shared or not variant else '实验版',
                                  face_results=[face(j, x, score, task) for j, (x, score) in enumerate(zip(xs, scores), 1)])
        batch = store.set_result(record, dict(media_type='image', source_signature=sig, faces=len(xs),
                                             results=branches), new_batch=True)
        notes = []
        for i, issue in enumerate(('false_positive', 'false_negative', 'missed_face', 'wrong_box')):
            notes.append(dict(id=f'photo-{variant}-{i}', title='合照选区', kind='feedback', opinion='请求复查',
                              status='pending' if i < 3 else 'verified', reason='示例', detail=-1, frame=-1,
                              task='location' if i > 1 else 'generation',
                              case=dict(scene='多人、街景' if i < 2 else '街景', issue=issue)))
        store.set_reviews(record, batch, notes)


def exercise(window, app, root):
    output = ROOT / 'outputs' / 'phase11' / 'ui'
    output.mkdir(exist_ok=True, parents=True)
    items, item, click, snap = controls(window, output)
    library, cases = app.library, app.cases

    def choose(n):
        target = items('historyPick')[n]
        point = target.mapToScene(QPointF(target.width() / 2, target.height() / 2)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(120)

    def indices():
        return [c.property('currentIndex') for c in items('comparisonPosition')]

    QTest.qWait(230)
    click('historyEntry')
    snap('history')
    click('historyComparePrevious')
    selection = list(library.selected)
    assert selection == [library.rows[i]['batch_id'] for i in (1, 0)]
    assert item('diffRows').property('count') == 5
    snap('photo')
    window.resize(1080, 720)
    QTest.qWait(160)
    snap('photo-small')
    click('diffFilter_added')
    assert item('diffRows').property('count') == 1
    text = output / 'synthetic-differences.txt'
    with patch('faceguard.library.QFileDialog.getSaveFileName', return_value=(str(text), '')):
        click('exportBatchDiff')
    report = text.read_text(encoding='utf-8-sig')
    assert '街头合照' not in report and '合照选区' not in report and '0.5100' in report
    assert '0.8200' in report and '0.7500' in report
    click('diffRow_added')
    assert indices() == [0, 1], indices()
    snap('paired')
    click('comparisonDiff')
    click('comparisonSwap')
    assert library.selected == selection[::-1] and item('diffRows').property('count') == 5
    click('diffFilter_location')
    click('diffRow_location')
    assert indices() == [2, -1], indices()
    snap('one-sided')
    click('comparisonCases')
    page = item('casePage')
    assert page.property('matrix') and page.property('analyzing')
    assert len(cases.rows) == 8 and {r['batchId'] for r in cases.rows} == set(selection)
    assert item('matrixRows').property('count') == 2
    snap('by-batch')
    click('matrixCell_location')
    assert len(cases.rows) == 2 and all(r['batchId'] == selection[1] for r in cases.rows)
    click('caseChip_batchScope')
    assert len(cases.rows) == 4 and {r['batchId'] for r in cases.rows} == set(selection)
    click('caseChip_problem')
    click('matrixAxis_task')
    snap('by-task')
    click('matrixSum_location')
    assert len(cases.rows) == 4 and {r['issue'] for r in cases.rows} == {'missed_face', 'wrong_box'}
    click('caseChip_problem')
    click('matrixAxis_sceneTag')
    click('matrixUnit_families')
    assert item('matrixSum_false_negative').property('value') == 1
    click('matrixUnit_notes')
    assert item('matrixSum_false_negative').property('value') == 2
    click('matrixCell_false_negative')
    assert len(cases.rows) == 2 and all(r['issue'] == 'false_negative' for r in cases.rows)
    assert items('caseChip_sceneTag') and items('caseChip_problem')
    snap('drill')
    click('caseRoundStart')
    assert cases.roundInfo['total'] == 2
    click('caseSkip')
    click('caseBack')
    assert cases.savedRound['remaining'] == 1 and len(cases.rows) == 2
    click('caseBack')
    assert window.property('activePage') == 'history' and library.selected == selection[::-1]
    click('historyClearSelection')
    choose(3)
    choose(2)
    click('historyCompare')
    click('diffFilter_sampling')
    assert item('diffRows').property('count') == 2
    snap('video')
    click('diffRow_sampling')
    assert indices() == [2, -1], indices()
    click('dialogConfirm')
    click('casesEntry')
    assert not page.property('filtered') and len(cases.rows) == 68
    click('caseStatsToggle')
    click('caseMatrixToggle')
    snap('matrix-small')
    window.resize(1380, 860)
    QTest.qWait(160)
    snap('matrix')
    click('matrixUnit_files')
    click('matrixAxis_task')
    assert item('matrixSum_false_negative').property('value') == cases.analysis['totals']['cells'][1]['files']
    click('caseRoundResume')
    assert cases.roundInfo['total'] == 2 and len(cases.roundInfo['rows']) == 1
    assert app.localData.switchMode()
    QTest.qWait(100)
    assert not library.selected and not page.property('matrix') and not cases.analysis['totals']['notes']


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='faceguard-compare-ui-') as tmp:
        run_window(Path(tmp), fixtures, exercise)
    print(json.dumps(dict(passed=True, synthetic=True, opinions=68, selected=8, round_count=2,
                          photo_items=5, unmatched_samples=2, widths=[1080, 1380])))
