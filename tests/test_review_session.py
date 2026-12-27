"""Controller, review session and history integration using only temporary media."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.app import AppController


def face(number, task, alert):
    left = 10 + 70 * (number - 1)
    return dict(face_id=number, bbox=[left, 8, left+56, 64], detected_bbox=[left+4, 12, 44, 46],
                score=.8 if alert else .2, threshold=.5,
                decision=f'suspected_{task}' if alert else f'no_{task}_detected')


def photo_result(empty=False):
    checks = {}
    for task in ('generation', 'manipulation'):
        faces = [] if empty else [face(1, task, True), face(2, task, False)]
        checks[task] = dict(face_results=faces, decision='no_face' if empty else 'multiple_face_results')
    return dict(media_type='image', task='photo_dual', results=checks, faces=0 if empty else 2)


class ReviewSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.settings = QSettings(str(self.root / 'prefs.ini'), QSettings.Format.IniFormat)
        self.controller = AppController(self.settings)
        self.addCleanup(self.controller.shutdown)
        self.session = self.controller.review
        # All detector responses are supplied explicitly. The video decoder is real.
        preview = patch.object(self.controller._photo_preview, 'start')
        preview.start()
        self.addCleanup(preview.stop)

    def load_result(self, path, result):
        self.assertTrue(self.controller.load_file(path))
        stat = path.stat()
        result.update(path=str(path), source_signature=dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns))
        self.controller._on_result(result)
        self.record = self.controller._history_id
        self.batch = self.controller._batch_id
        self.assertTrue(self.batch)
        return deepcopy(result)

    def load_photo(self, empty=False):
        self.path = self.root / '合影.png'
        Image.new('RGB', (240, 120), 'white').save(self.path)
        return self.load_result(self.path, photo_result(empty))

    def test_photo_tasks_share_one_position_and_manual_box_has_no_prediction(self):
        original = self.load_photo()
        session = self.session
        self.assertTrue(session.enter(-1))
        self.assertEqual([group['number'] for group in session.photoGroups], [1, 2])
        self.assertEqual([[item['index'] for item in group['items']] for group in session.photoGroups],
                         [[0, 2], [1, 3]])
        self.assertEqual(len(session.markers), 2)
        self.assertIn('疑似误报', session.choices)
        self.assertNotIn('疑似漏报', session.choices)
        self.assertFalse(session.saveNote('疑似漏报', 'pending', '', {}, -1, -1))
        session.selectDetail(3)
        self.assertIn('疑似漏报', session.choices)
        self.assertTrue(session.saveNote('框偏了', 'pending', '', {}, -1, -1))
        location_id = session.focusId
        self.assertEqual((session.note['task'], session.note['face_id']), ('location', 2))
        rect = dict(x=.72, y=.3, w=.15, h=.4)
        self.assertTrue(session.saveNote('疑似漏脸', 'pending', '', rect, -1, -1))
        manual_id = session.focusId
        self.assertEqual(session.selectedDetailIndex, -1)
        self.assertFalse(session.record)
        self.assertNotIn('score', session.note)
        self.assertIn('尚未分析', session.selectionText)
        self.assertIn('人工补标 1 张', session.counts)
        self.assertTrue(self.controller.reopenBatch(self.record, self.batch, manual_id))
        self.assertEqual(session.currentNote['rect'], rect)
        self.assertEqual(len(session.regions), 1)
        self.assertEqual(len(session.markers), 2)
        session.removeNote()
        self.assertFalse(session.regions)
        self.assertTrue(session.canUndo)
        session.undo()
        self.assertEqual(session.focusId, manual_id)
        self.assertTrue(session.focusNote(location_id))
        self.assertEqual(session.selectedDetailIndex, 3)
        self.assertEqual(self.controller._result, original)
        self.assertEqual(json.loads(self.controller.history.get(self.record)['result_json']), original)

    def test_verified_needs_evidence_and_undo_restores_the_original_note(self):
        self.load_photo()
        session = self.session
        self.assertTrue(session.enter(0))
        self.assertFalse(session.saveNote('疑似误报', 'verified', '   ', {}, -1, -1))
        self.assertFalse(session.saveNote('疑似误报', 'pending', 'x' * 501, {}, -1, -1))
        self.assertFalse(session.notes)
        self.assertTrue(session.saveNote('疑似误报', 'pending', '需对照', {}, -1, -1))
        key = session.focusId
        self.assertFalse(session.updateNote(key, 'verified', ''))
        self.assertTrue(session.updateNote(key, 'verified', '核对了原片与编辑记录'))
        self.assertEqual(self.controller.historyRecords[0]['reviews'][0]['status'], 'verified')
        session.undo()
        self.assertEqual(session.currentNote['status'], 'pending')
        self.assertEqual(session.currentNote['reason'], '需对照')
        self.assertFalse(session.canUndo)
        self.assertTrue(session.updateNote(key, 'insufficient', '原片暂缺'))
        self.assertEqual(self.controller.history.get(self.record)['reviews'][0]['status'], 'insufficient')

    def test_stale_review_cannot_overwrite_a_round_edit_or_its_permissions(self):
        self.load_photo()
        session = self.session
        self.assertTrue(session.enter(0))
        self.assertTrue(session.saveNote('疑似误报', 'pending', '第一条', {}, -1, -1))
        first = session.focusId
        self.assertTrue(session.saveNote('不确定', 'pending', '第二条', {}, -1, -1))
        second = session.focusId
        self.assertTrue(session.canUndo)
        other = AppController(self.settings)
        self.addCleanup(other.shutdown)
        self.assertTrue(other.cases.startRound())
        self.assertTrue(other.cases.save(self.batch + '/' + first,
                                         dict(status='verified', reason='已比对原片', allowEval=True)))
        saved = other.history.get(self.record, self.batch)['reviews']
        checkpoint = other.history.load_round()
        self.assertTrue(saved[0]['case']['allowEval'])
        for operation in (lambda: session.updateNote(second, 'verified', '旧窗口'),
                          session.removeNote, session.undo,
                          lambda: session.saveNote('不确定', 'pending', '草稿', {}, -1, -1)):
            operation()
            self.assertTrue(session.error)
            self.assertIn('重新打开', session.message)
            self.assertEqual(session.focusId, second)
            self.assertEqual(self.controller.history.get(self.record, self.batch)['reviews'], saved)
            self.assertEqual(self.controller.history.load_round(), checkpoint)
        self.assertTrue(self.controller.reopenBatch(self.record, self.batch, second))
        self.assertTrue(session.updateNote(second, 'insufficient', '新窗口确认原片缺失'))
        fresh = self.controller.history.get(self.record, self.batch)['reviews']
        self.assertEqual(fresh[0], saved[0])
        self.assertEqual(fresh[1]['status'], 'insufficient')

    def test_empty_snapshot_and_remote_deletion_are_both_checked(self):
        self.load_photo()
        self.assertTrue(self.session.enter(0))
        other = AppController(self.settings)
        self.addCleanup(other.shutdown)
        self.assertTrue(other.reopenBatch(self.record, self.batch, ''))
        self.assertTrue(other.review.enter(0))
        self.assertTrue(self.session.saveNote('不确定', 'pending', '先保存的意见', {}, -1, -1))
        first = self.session.focusId
        self.assertFalse(other.review.saveNote('无异议', 'pending', '', {}, -1, -1))
        self.assertIn('重新打开', other.review.message)
        self.assertEqual([row['id'] for row in other.history.get(self.record)['reviews']], [first])
        self.assertTrue(other.reopenBatch(self.record, self.batch, first))
        self.session.removeNote()
        self.assertFalse(other.review.updateNote(first, 'insufficient', '已删除的意见'))
        self.assertIn('重新打开', other.review.message)
        self.assertEqual(other.history.get(self.record)['reviews'], [])

    def test_undo_creation_cannot_erase_a_later_case_edit(self):
        self.load_photo()
        self.assertTrue(self.session.enter(0))
        self.assertTrue(self.session.saveNote('不确定', 'pending', '', {}, -1, -1))
        key = self.batch + '/' + self.session.focusId
        self.assertTrue(self.session.canUndo)
        self.assertTrue(self.controller.cases.save(key, dict(allowEval=True)))
        self.assertFalse(self.session.canUndo)
        self.session.undo()
        self.assertTrue(self.controller.history.get(self.record)['reviews'][0]['case']['allowEval'])

    def test_retest_reopens_exact_batch_and_opinion_after_restart(self):
        original = self.load_photo()
        session = self.session
        self.assertTrue(session.enter(3))
        self.assertTrue(session.saveNote('疑似漏报', 'pending', '第一批', {}, -1, -1))
        first_note = session.focusId
        updated = deepcopy(original)
        updated['results']['manipulation']['face_results'][1]['score'] = .1
        self.controller._on_result(updated)
        second_batch = self.controller._batch_id
        self.assertNotEqual(second_batch, self.batch)
        self.assertFalse(session.notes)
        self.assertTrue(session.enter(0))
        self.assertTrue(session.saveNote('疑似误报', 'verified', '第二批 · 核对原片', {}, -1, -1))
        second_note = session.focusId
        reopened = AppController(self.settings)
        self.addCleanup(reopened.shutdown)
        for batch, key, number, task, result in [
                (self.batch, first_note, 2, 'manipulation', original),
                (second_batch, second_note, 1, 'generation', updated)]:
            with self.subTest(batch=batch):
                self.assertTrue(reopened.reopenBatch(self.record, batch, key))
                self.assertEqual(reopened.review.focusId, key)
                self.assertEqual(reopened.review.record['face_id'], number)
                self.assertEqual(reopened.review.record['task'], task)
                self.assertEqual(reopened._result, result)
                self.assertEqual(reopened.historyCount, 2)
        self.assertFalse(reopened.reopenBatch(self.record, second_batch, first_note))

    def test_removed_or_changed_media_never_receives_a_new_opinion(self):
        self.load_photo()
        self.assertTrue(self.session.enter(0))
        self.assertTrue(self.session.saveNote('框错对象', 'pending', '', {}, -1, -1))
        key = self.session.focusId
        Image.new('RGB', (340, 200)).save(self.path)
        self.assertFalse(self.session.updateNote(key, 'insufficient', '原片变化'))
        self.assertFalse(self.session.ready)
        self.assertFalse(self.controller.reopenBatch(self.record, self.batch, key))
        self.assertFalse(self.controller.hasResult)
        self.path.unlink()
        self.assertFalse(self.controller.reopenBatch(self.record, self.batch, key))
        self.assertEqual(self.controller.history.get(self.record)['reviews'][0]['status'], 'pending')

    def test_deleted_active_record_cannot_be_revived_by_undo_or_new_notes(self):
        self.load_photo()
        self.assertTrue(self.session.enter(0))
        self.assertTrue(self.session.saveNote('框偏了', 'pending', '', {}, -1, -1))
        self.controller.deleteRecord(self.record)
        self.assertFalse(self.session.notes)
        self.assertFalse(self.session.canUndo)
        self.session.undo()
        self.assertFalse(self.session.saveNote('无异议', 'pending', '', {}, -1, -1))
        self.assertEqual(self.controller.historyCount, 0)
        self.assertTrue(self.path.is_file())

    def test_no_face_photo_allows_manual_feedback_but_no_classifier_verdict(self):
        self.load_photo(empty=True)
        session = self.session
        self.assertTrue(session.enter(-1))
        self.assertFalse(session.photoGroups)
        self.assertFalse(session.markers)
        self.assertFalse(session.saveNote('疑似漏报', 'pending', '', {}, -1, -1))
        for w in (0, -.1, .91, float('nan')):
            rect = dict(x=.1, y=.2, w=w, h=.15)
            self.assertFalse(session.saveNote('疑似漏脸', 'pending', '', rect, -1, -1))
        self.assertTrue(session.saveNote('疑似漏脸', 'pending', '', dict(x=.1, y=.2, w=.2, h=.15), -1, -1))
        self.assertEqual(len(session.regions), 1)
        session.undo()
        self.assertFalse(session.regions)
        self.assertFalse(self.controller.history.get(self.record)['reviews'])

    def load_video(self):
        path = self.root / 'frames.avi'
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'MJPG'), 10, (96, 72))
        if not writer.isOpened():
            self.skipTest('OpenCV MJPEG writer unavailable')
        try:
            for i in range(12):
                writer.write(np.full((72, 96, 3), 20 + 12*i, dtype=np.uint8))
        finally:
            writer.release()
        samples = [dict(frame_index=0, seconds=0, faces=[]),
                   dict(frame_index=3, seconds=.3, faces=[], unanalysed_faces=1),
                   dict(frame_index=6, seconds=.6, faces=[face(1, 'manipulation', False)]),
                   dict(frame_index=9, seconds=.9, faces=[face(1, 'manipulation', True)])]
        return self.load_result(path, dict(media_type='video', fps=10, duration_seconds=1.2,
                                           observations=samples, sampled_frames=4, face_frames=2))

    def assert_frame(self, frame):
        session = self.session
        deadline = time.monotonic() + 8
        while (not session.ready or session._decoder) and time.monotonic() < deadline:
            QTest.qWait(15)
            time.sleep(.002)
        self.assertTrue(session.ready, session.message)
        self.assertEqual(session.reviewFrame, frame)
        with Image.open(session.imageUrl.toLocalFile()) as image:
            self.assertEqual(image.size, (96, 72))
            self.assertAlmostEqual(np.asarray(image).mean(), 20 + 12*frame, delta=3)

    def test_sequence_preview_is_lazy_and_bound_to_sample_source_and_batch(self):
        original = self.load_video()
        session = self.session
        self.assertIsNone(session._sequence)
        sequence = session.sequenceData
        self.assertEqual([s['peakDetail'] for s in sequence['samples']], [-1, -1, 0, 1])
        navigations = []
        session.openRequested.connect(lambda: navigations.append(True))
        self.assertFalse(session.previewSample(7, -1))
        self.assertFalse(session.previewSample(6, 1))
        self.assertTrue(session.previewSample(6, 0))
        self.assertTrue(session.previewSample(9, 1))
        self.assert_frame(9)
        self.assertIs(session.sequenceData, sequence)
        self.assertFalse(navigations)
        self.assertEqual(self.controller._result, original)
        Path(original['path']).write_bytes(b'replaced')
        self.assertFalse(session.previewSample(9, 1))
        self.assertFalse(session.ready)
        self.assertTrue(session.error)
        self.load_photo()
        self.assertFalse(session.sequenceData)
        self.assertFalse(session.previewSample(6, 0))

    def test_review_shutdown_retries_a_transient_preview_lock(self):
        self.load_video()
        self.session.previewSample(0, -1)
        self.assert_frame(0)
        folder = self.session._folder
        cleanup = folder.cleanup
        attempts = []

        def transient_lock():
            attempts.append(True)
            if len(attempts) == 1:
                raise PermissionError()
            cleanup()

        with patch.object(folder, 'cleanup', side_effect=transient_lock):
            self.controller.shutdown()
        self.assertEqual(len(attempts), 2)
        self.assertFalse(Path(folder.name).exists())

    def test_video_empty_skipped_unsampled_and_classified_frames_are_distinct(self):
        original = self.load_video()
        session = self.session
        self.assertTrue(session.selectReviewFrame(0, -1))
        self.assert_frame(0)
        self.assertIn('未检出', session.selectionText)
        self.assertFalse(session.markers)
        self.assertTrue(session.selectReviewFrame(3, -1))
        self.assert_frame(3)
        self.assertIn('未分类', session.selectionText)
        self.assertFalse(session.selectReviewFrame(5, -1))
        self.assertTrue(session.seek(.5))
        self.assert_frame(5)
        self.assertIn('未在此帧采样', session.selectionText)
        self.assertFalse(session.selectReviewFrame(6, 1))
        self.assertTrue(session.selectReviewFrame(6, 0))
        self.assert_frame(6)
        self.assertEqual(len(session.markers), 1)
        self.assertIn('人脸 #1', session.selectionText)
        self.assertTrue(session.seek(0))
        self.assertTrue(session.seek(.1))
        self.assertTrue(session.seek(.8))
        self.assert_frame(8)
        self.assertTrue(session.seek(session.duration))
        self.assert_frame(11)
        self.assertFalse(session.seek(1.21))
        self.assertEqual(self.controller._result, original)

    def test_reopened_supplement_does_not_call_unclassified_faces_empty(self):
        original = self.load_video()
        row = dict(frame_index=4, seconds=.4, faces=[], detected_faces=2, added=True)
        note = dict(id='supplement', kind='interval', frame=4, detail=-1, start=.3, end=.5,
                    status='pending', opinion='补查结果', title='区间补查',
                    supplement=dict(kind='interval', observations=[row]))
        self.assertTrue(self.controller.history.set_reviews(self.record, self.batch, [note]))
        self.assertTrue(self.controller.reopenBatch(self.record, self.batch, note['id']))
        self.assert_frame(4)
        self.assertTrue(self.session.addedFrame)
        self.assertIn('2 张人脸未分类', self.session.selectionText)
        self.assertIn('2 张未分类', self.session.addedSamples[0]['title'])
        self.assertNotIn('未检出', self.session.selectionText)
        self.assertEqual(self.controller._result, original)

    def test_video_interval_and_read_keys_reopen_without_modifying_samples(self):
        original = self.load_video()
        session = self.session
        self.assertTrue(session.enter(-1))
        self.assert_frame(6)
        key = session.videoReviewGroups[0]['key']
        session.setReviewRead(key, True)
        session.setReviewRead('unknown', True)
        self.assertEqual(session.readReviewKeys, [key])
        for start, end in [(-.1, .3), (.4, .3), (.5, .5), (.6, 1.5)]:
            self.assertFalse(session.saveNote('请求复查', 'pending', '', {}, start, end))
        self.assertTrue(session.saveNote('请求复查', 'pending', '复核过渡处', {}, .25, .75))
        self.assert_frame(5)
        note_id = session.focusId
        self.assertEqual(session.clip, dict(start=.25, end=.75, center=.5))
        self.assertTrue(self.controller.reopenBatch(self.record, self.batch, note_id))
        self.assert_frame(5)
        self.assertEqual(session.readReviewKeys, [key])
        self.assertEqual(session.currentNote['kind'], 'interval')
        session.setReviewRead(key, False)
        self.assertFalse(self.controller.history.get(self.record)['read_keys'])
        self.assertEqual(self.controller._result, original)
