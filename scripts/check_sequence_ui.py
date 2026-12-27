"""Open actual sampled videos in Main.qml with an isolated, temporary database.

Run check_video_field.py first (at least --first 2 --single-pass).
Optionally include Intel's face-demographics-walking.mp4 with --walk.
No downloads, training or changes to the user's own review history.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]

from PySide6.QtCore import QObject, QPointF, Qt, qInstallMessageHandler
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtQml import QQmlEngine
from PySide6.QtQuick import QQuickItem
from PySide6.QtTest import QTest
from scripts.check_case_stats import run_window
from scripts.check_field_cases import private_media_io, visible, wait
from scripts.check_video_field import OUTPUT, load, write
from faceguard.data_locations import data_location
from faceguard.model_registry import digest

OUT = OUTPUT.parent / 'ui'


def walk_video():
    """CC BY 4.0, Intel IoT DevKit, sample-videos. See docs/EXPERIMENTS.md."""
    import cv2
    import torch
    from faceguard.detection import DetectionWorker
    from faceguard.inference.face_analysis import FaceAnalyzer

    path = data_location('intel_walk_raw') / 'face-demographics-walking.mp4'
    assert digest(path) == '91af68da819a9c0caab06c6c21414e6ebdb378ff28fee90e1f937165bc1007c6'
    torch.set_num_threads(2)
    cv2.setNumThreads(1)
    worker = DetectionWorker(str(path), analyzer=FaceAnalyzer(device='cpu'))
    results = []
    worker.completed.connect(results.append)
    worker.run()
    assert len(results) == 1 and not results[0].get('errors')
    write(OUTPUT.parent / 'walk.json', results[0])
    return results[0]


def exercise(window, controller, include_walk):
    review = controller.review

    def items(name):
        if name == 'faceMarker' or name.startswith(('sequenceRow', 'sequenceTab')):
            return list(visible(item('videoSequence'), name))
        return [q for q in window.findChildren(QQuickItem, name) if q.isVisible()]

    def item(name):
        found = items(name)
        assert found, name
        return found[0]

    def click(name):
        button = item(name)
        assert button.isEnabled(), name
        position = button.mapToScene(QPointF(button.width()/2, button.height()/2)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, position)
        QTest.qWait(120)

    def snap(name):
        QTest.qWait(160)
        assert window.grabWindow().save(str(OUT / (name + '.png')))

    def ready():
        wait(lambda: review.ready or review.error, 'sample frame')
        assert review.ready, review.message
        desk = item('videoSequence')
        sample = review.sequenceData['samples'][desk.property('sampleIndex')]
        assert review.reviewFrame == sample['frame']
        assert review.selectedDetailIndex == desk.property('detail')
        return desk

    def open_result(record, width, height):
        window.resize(width, height)
        window.setProperty('activePage', 'workspace')
        QTest.qWait(160)
        h = controller.history.add(Path(record['path']), 'video', 'MP4')
        batch = controller.history.set_result(h, record, new_batch=True)
        assert controller.reopenBatch(h, batch, '', workspace=True)
        window.setProperty('activePage', 'results')
        QTest.qWait(220)
        click('videoSequenceToggle')
        ready()
        return review.sequenceData, h, batch

    def select_marker(d):
        wait(lambda: any(m.property('detailIndex') == d for m in items('faceMarker')), 'marker')
        box = next(m for m in items('faceMarker') if m.property('detailIndex') == d)
        pos = box.mapToScene(QPointF(box.width()/2, box.height()/2)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, pos)
        QTest.qWait(120)
        assert ready().property('tab') == 1 and review.selectedDetailIndex == d

    multi = load(OUTPUT / 'raw/rtfs-23a142219908c6.json')
    seq, _, _ = open_result(multi, 1080, 720)
    click('sequenceTab1')
    click('sequenceRow1')
    track = seq['tracks'][1]
    peak = track['peak']
    assert ready().property('detail') == peak
    chart = item('sequenceChart')
    assert chart.property('first') == seq['points'][track['members'][0]]['sample']
    assert chart.property('last') == seq['points'][track['members'][-1]]['sample']
    snap('tracks')
    click('sequenceNext')
    assert ready().property('detail') == track['members'][track['members'].index(peak) + 1]
    chart.forceActiveFocus()
    QTest.keyClick(window, Qt.Key_Left)
    assert ready().property('detail') == peak
    sample = seq['samples'][seq['points'][peak]['sample']]
    select_marker(next(d for d in sample['members'] if d != peak))
    click('sequenceAll')
    click('sequenceNext')
    members = seq['samples'][sample['index'] + 1]['members']
    assert ready().property('detail') == max(members, key=lambda d: seq['points'][d]['score'])
    click('videoSequenceToggle')
    assert not items('videoSequence')

    field = load(OUTPUT / 'raw/rtfs-13464e8e786bc0.json')
    seq, h, batch = open_result(field, 1080, 720)
    events = [g for g in seq['events'] if g['kind'] == 'window']
    assert len(events) >= 2
    item('sequenceKind').forceActiveFocus()
    QTest.keyClick(window, Qt.Key_Down)
    QTest.qWait(120)
    assert item('sequenceKind').property('key') == 'window'
    click('sequenceRow0')
    assert ready().property('detail') == events[0]['detail']
    pair = seq['points'][events[0]['detail']]['pair']
    click('sequencePair')
    assert ready().property('detail') == pair['other']
    snap('evidence')
    click('sequencePriorEvidence')
    assert ready().property('detail') == events[0]['members'][0]
    click('sequenceNextEvidence')
    assert ready().property('detail') == events[0]['members'][1]
    click('sequenceBrowse')
    player = window.findChild(QObject, 'sequencePlayer')
    assert player and player.property('visible'), 'open clip'
    wait(lambda: player.property('ready') or player.property('errorText'), 'first clip')
    assert player.property('ready'), player.property('errorText')
    media = player.findChild(QMediaPlayer, 'clipPlayer')
    wait(lambda: media.videoSink().videoFrame().isValid(), 'first clip video output')

    def playback(name):
        button = player.findChild(QQuickItem, name)
        assert button and button.isVisible() and button.isEnabled(), name
        position = button.mapToScene(QPointF(button.width()/2, button.height()/2)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, position)
        QTest.qWait(120)

    playback('clipLoop')
    playback('clipSpeedHalf')
    assert player.property('loopClip') and player.property('playbackRate') == .5
    playback('clipNext')
    wait(lambda: player.property('ready') and player.property('highlightIndex') == 1, 'second clip')
    media = player.findChild(QMediaPlayer, 'clipPlayer')
    wait(lambda: media.videoSink().videoFrame().isValid(), 'next clip video output')
    playback('clipStop')
    snap('playback')
    playback('clipLocate')
    assert ready().property('detail') == events[1]['detail']

    click('sequenceTab2')
    click('sequenceRow0')
    first = seq['intervals'][0]
    assert ready().property('sampleIndex') == first['index']
    snap('sampling')
    click('sequenceInterval')
    start, end = [float(item(name).property('text')) for name in ('reviewFrom', 'reviewTo')]
    assert 0 <= first['start'] - start <= 1e-6 and 0 <= end - first['end'] <= 1e-6
    click('reviewMarkRange')
    item('reviewReason').setProperty('text', '复查采样空档')
    click('saveReview')
    history = controller.history.get(h, batch)
    note, = history['reviews']
    assert (note['kind'], note['start'], note['end']) == ('interval', start, end)
    assert json.loads(history['result_json'])['observations'] == field['observations']
    click('reviewToResults')
    assert ready().property('spanIndex') == 0 and ready().property('sampleIndex') == first['index']

    if include_walk:
        walk = walk_video()
        seq, h, batch = open_result(walk, 1380, 860)
        target = next(s for s in seq['samples'] if s['frame'] == 455)
        assert target['count'] == 3
        click('sequenceRow0')
        assert ready().property('detail') == -1 and not item('sequenceHeatmap').isEnabled()
        snap('no-detection')
        chart = item('sequenceChart')
        x = 38 + (chart.width() - 55) * target['position']
        point = chart.mapToScene(QPointF(x, chart.height()/2)).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(120)
        assert ready().property('sampleIndex') == target['index']
        for d in target['members']:
            select_marker(d)
        snap('walk')
        click('sequenceTab2')
        click('sequenceRow0')
        assert ready().property('spanIndex') == 0
        click('sequenceInterval')
        click('recheckRange')
        wait(lambda: not review.busy, 'interval inference')
        assert not review.error, review.message
        history = controller.history.get(h, batch)
        extra, = [n['supplement'] for n in history['reviews'] if 'supplement' in n]
        i = seq['intervals'][0]['index']
        a, b = [seq['samples'][k]['frame'] for k in (i, i+1)]
        assert [r['frame_index'] for r in extra['observations']] == list(range(a, b+1))
        assert extra['before']['frames'] == 2 and extra['added_frames'] == b - a - 1
        assert json.loads(history['result_json'])['observations'] == walk['observations']
        click('reviewToResults')
        assert ready().property('spanIndex') == 0 and review.reviewFrame == a
        print('walk:', len(seq['samples']), 'samples,', seq['multi'], 'multi,', len(seq['tracks']),
              'tracks, supplemented', a, b, extra['added_frames'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--native', action='store_true')
    parser.add_argument('--walk', action='store_true')
    args = parser.parse_args()
    if args.native:
        os.environ['QT_QPA_PLATFORM'] = 'windows'
        os.environ.pop('QT_QUICK_BACKEND', None)
    OUT.mkdir(parents=True, exist_ok=True)

    def scenario(window, controller, _root):
        # Do not call a Python message handler from FFmpeg's decoder threads.
        qInstallMessageHandler(None)
        warnings = []
        engine = QQmlEngine.contextForObject(window).engine()
        engine.warnings.connect(lambda batch: warnings.extend(e.toString() for e in batch))
        exercise(window, controller, args.walk)
        assert not warnings, warnings

    with tempfile.TemporaryDirectory() as folder, private_media_io():
        run_window(Path(folder), None, scenario)
    print('PASS: track switching, time navigation, evidence pairs, playback and interval review')


if __name__ == '__main__':
    main()
