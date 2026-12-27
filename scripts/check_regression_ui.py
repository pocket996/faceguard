"""Drive the official QML window with an isolated database and real installed weights."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]
from scripts.check_case_stats import controls, run_window
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog
from PIL import Image
from faceguard.regression_io import load_manifest


def wait(predicate, seconds=30):
    end = time.monotonic() + seconds
    while not predicate():
        assert time.monotonic() < end, 'Desktop timeout'
        QTest.qWait(25)
        time.sleep(.015)


def exercise(window, controller, root, args):
    session = controller.regression
    _, item, click, snap = controls(window, args.output)
    saved = root / 'input.json'
    result = root / 'result.json'
    selected = controller.generationModelIndex

    def save(button, target):
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(target), '')):
            click(button)
        wait(lambda: not session.running)
        assert target.is_file() and not session.error, session.notice

    def load(source, replace=False):
        with patch.object(QFileDialog, 'getOpenFileName', return_value=(str(source), '')):
            click('regressionLoad')
            if replace:
                click('dialogConfirm')
        wait(lambda: not session.running)
        assert not session.error and session.items == load_manifest(source), session.notice

    QTest.qWait(300)
    window.resize(1080, 720)
    QTest.qWait(180)
    if args.photo:
        original = root / ('肖像' + args.photo.suffix)
        duplicate = root / ('副本' + args.photo.suffix)
        empty = root / '空白.png'
        changed = root / '已替换.png'
        missing = root / '已移走.png'
        for target in (original, duplicate):
            shutil.copyfile(args.photo, target)
        for i, path in enumerate([empty, changed, missing]):
            Image.new('RGB', (240, 240), (10, i, 20)).save(path)
        controller.taskQueue.add_files([original, duplicate, empty, changed, missing, root/'video.mp4'])
    QTest.keyClick(window, Qt.Key_B, Qt.ControlModifier)
    QTest.qWait(180)
    click('queueRegression')
    if args.photo:
        assert session.count == 5 and session.labelled == 0 and controller.taskQueue.count == 6
        click('regressionLabel1')
        QTest.keyClick(window, Qt.Key_Down)
        QTest.keyClick(window, Qt.Key_Return)
        assert session.items[0]['label'] == 'real', session.items[0]['label']
        save('regressionSave', saved)
        missing.unlink()
        Image.new('RGB', (120, 120)).save(changed)
        load(saved, replace=True)
        assert session.labelled == 1
    else:
        load(args.manifest)
    before = (session.left, session.right)
    click('regressionRight')
    QTest.keyClick(window, Qt.Key_Home)
    QTest.keyClick(window, Qt.Key_Return)
    QTest.qWait(100)
    assert session.right == session.left and not item('regressionRun').isEnabled()
    click('regressionRight')
    QTest.keyClick(window, Qt.Key_End)
    QTest.keyClick(window, Qt.Key_Return)
    QTest.qWait(100)
    assert (session.left, session.right) == before
    click('regressionSwap')
    assert (session.right, session.left) == before
    assert item('regressionRight').property('currentIndex') == before[0]
    click('regressionSwap')
    assert item('regressionRows').property('count') == session.count
    snap('setup')
    click('regressionRun')
    assert session.evaluating and controller.busy and not item('regressionLoad').isEnabled()
    assert not controller.localData.switchMode()
    controller.taskQueue.start()
    assert not controller.taskQueue.running
    snap('progress')
    wait(lambda: not session.running, 360)
    assert not session.error and not session.stopped and session.processed == session.count, session.notice
    assert controller.generationModelIndex == selected and not controller.history.list()
    snap('result-small')
    window.resize(1380, 860)
    snap('result')
    save('regressionExport', result)
    data = json.loads(result.read_text(encoding='utf-8'))
    assert data['summary'] == session.summary and data['total'] == session.count
    assert data['manifest_sha256'] and all(Path(d['path']).name not in result.read_text(encoding='utf-8')
                                           for d in session.items)
    if args.compare:
        reference = json.loads(args.compare.read_text(encoding='utf-8'))
        assert data == reference, 'CLI and desktop results differ'
    if args.photo:
        assert [x['status'] for x in data['rows']] == ['paired', 'duplicate', 'no_face', 'changed', 'missing']
        assert data['summary']['real'] == 1 and not data['summary']['fake']
    click('regressionChanged')
    stats = session.summary
    assert item('regressionRows').property('count') == stats['added'] + stats['removed']
    snap('changes')
    if stats['labelled']:
        click('regressionWorse')
        assert item('regressionRows').property('count') == stats['new_fp'] + stats['new_fn']
        snap('new-errors')
    click('regressionReset')
    click('regressionBack')
    click('queueRegression')
    assert session.hasResult and session.processed == session.count
    click('regressionEdit')
    click('dialogConfirm')
    assert not session.hasResult and session.count == len(data['rows']) and session.items[0]['sha256']
    click('regressionRun')
    click('regressionStop')
    wait(lambda: not controller.busy)
    assert not session.hasResult or session.stopped
    click('regressionBack')
    assert controller.localData.switchMode() and session.count == controller.taskQueue.count == 0
    print(json.dumps(dict(passed=True, native=args.native, cli_parity=bool(args.compare), stats=stats)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--photo', type=Path, help='A readable portrait with a detectable face')
    source.add_argument('--manifest', type=Path, help='Local, fully labelled test set')
    parser.add_argument('--compare', type=Path, help='Require equality to a reference CLI JSON')
    parser.add_argument('--output', default=ROOT/'outputs/phase12/regression-ui', type=Path)
    parser.add_argument('--native', action='store_true', help='Use native Windows Qt instead of offscreen')
    args = parser.parse_args()
    if args.native:
        os.environ['QT_QPA_PLATFORM'] = 'windows'
    args.output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        run_window(Path(folder), None, lambda *a: exercise(*a, args))


if __name__ == '__main__':
    main()
