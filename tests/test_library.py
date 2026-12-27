"""History organization and side-by-side inspection without opening original media."""
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QObject, Signal

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.history import HistoryStore
from faceguard.library import LibrarySession


class App(QObject):
    historyChanged = Signal()


def face(n, score, task='generation'):
    return dict(face_id=n, score=score, threshold=.65, bbox=[0, 0, 100, 80],
                detected_bbox=[1, 2, 40, 30], quality={'issues': ['人脸偏小']},
                decision='suspected_' + task if score > .65 else 'no_' + task + '_detected')


def photo(identity='a'):
    def branch(task, a, b):
        return dict(decision='multiple_face_results', model_sha256=identity*64,
                    face_results=[face(1, a, task), face(2, b, task)])
    return dict(media_type='image', faces=2, source_signature=dict(size=33, mtime_ns=2**60),
                results=dict(generation=branch('generation', .35, .79),
                             manipulation=branch('manipulation', .87, .08)))


def video():
    return dict(media_type='video', sampled_frames=2, face_frames=1, fps=25,
                observations=[dict(frame_index=0, seconds=0., faces=[]),
                              dict(frame_index=25, seconds=1., faces=[face(1, .95, 'manipulation')])],
                legacy_baseline=dict(score=.42, threshold=.69, decision='no_manipulation_detected'),
                temporal_review=dict(score=.75, threshold=.97, decision='no_review_alerts'))


class HistoryLibraryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.app = App()
        self.store = self.app.history = HistoryStore(self.root / 'history.sqlite3')
        self.record = self.store.add(self.root / 'private' / 'A.JPG', 'image', 'JPG')
        self.a = self.store.set_result(self.record, photo())
        self.b = self.store.set_result(self.record, photo('b'), new_batch=True)
        self.library = LibrarySession(self.app)

    def test_old_schema_adds_only_two_columns_and_preserves_existing_result(self):
        path = self.root / 'old.db'
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE records(id TEXT PRIMARY KEY, file_name TEXT, file_path TEXT, '
                       'metadata TEXT, created_at TEXT, status TEXT, kind TEXT, result_json TEXT)')
            db.execute("INSERT INTO records VALUES('a','a.jpg','hidden/a.jpg','','2026-12-27',"
                       "'completed','image','{  \"score\": 0.42 }')")
            old = {r[1] for r in db.execute('PRAGMA table_info(records)')}
        db.close()
        store = HistoryStore(path)
        with store.connect() as db:
            self.assertEqual({r[1] for r in db.execute('PRAGMA table_info(records)')} - old, {'favorite','category'})
        self.assertEqual(store.get('a')['result_json'], '{  "score": 0.42 }')
        self.assertEqual((store.get('a')['favorite'], store.get('a')['category']), (0, ''))
        self.assertEqual(HistoryStore(path).get('a'), store.get('a'))

    def test_record_level_organization_shared_by_retests_search_and_privacy(self):
        self.store.set_reviews(self.record, self.a, [dict(id='n', title='框偏移 D:/private/a.jpg', status='pending')])
        self.assertTrue(self.library.setFavorite(self.record, True))
        self.assertTrue(self.library.setCategory(self.record, '  访谈  '))
        self.assertTrue(all(r['favorite'] and r['category'] == '访谈' for r in self.library.rows))
        self.assertNotIn('private', str(self.library.rows))
        self.assertNotIn('file_path', str(self.library.rows))
        for keyword in ('a.jpg 访谈', '框偏移', self.a[:10].upper(), '第1批'):
            self.library.setFilters(dict(query=keyword, favorite=True, kind='image', category='c:访谈', review='pending'))
            self.assertEqual([r['batch_id'] for r in self.library.rows], [self.a])
        self.library.setFilters(dict(category='c:'))
        self.assertEqual(self.library.rows, [])
        self.assertTrue(self.library.setCategory(self.record, ''))
        self.assertEqual(len(self.library.rows), 2)
        for invalid in ('D:/private', 'x\ny', '字'*31):
            self.assertFalse(self.library.setCategory(self.record, invalid))
        saved = HistoryStore(self.store.path).get(self.record, self.a)
        self.assertEqual(saved['category'], '')
        self.assertEqual(saved['favorite'], 1)
        self.assertEqual(json.loads(saved['result_json']), photo())
        self.assertIn('private', saved['reviews'][0]['title'])

    def pick(self, record, batch):
        self.assertTrue(self.library.toggleBatch(record, batch))

    def test_same_record_different_models_and_per_face_scores_no_original_access(self):
        self.pick(self.record, self.a)
        self.pick(self.record, self.b)
        with patch.object(Path, 'stat', side_effect=AssertionError('No original media access')):
            self.assertTrue(self.library.compare(), self.library.message)
        result = self.library.comparison
        self.assertIn('模型版本不同', result['model'])
        self.assertIn('同一路径', result['origin'])
        self.assertNotIn('private', str(result))
        self.assertEqual([s['number'] for s in result['sides']], [1, 2])
        first, second = result['sides'][0]['points']
        self.assertIn('40 × 30', first['condition'])
        self.assertEqual(first['quality'], '人脸偏小')
        self.assertEqual([s['value'] for s in first['scores']], [.35, .87])
        self.assertEqual([s['value'] for s in second['scores']], [.79, .08])
        self.assertEqual([s['threshold'] for s in second['scores']], [.65, .65])

    def test_different_media_video_coverage_and_separate_thresholds(self):
        other = self.store.add(self.root / 'other' / 'A.JPG', 'video', 'MP4')
        third = self.store.set_result(other, video())
        self.app.historyChanged.emit()
        self.pick(self.record, self.a)
        self.pick(other, third)
        self.assertFalse(self.library.toggleBatch(self.record, self.b))
        self.assertTrue(self.library.compare())
        result = self.library.comparison
        self.assertIn('媒体类型不同', result['model'])
        self.assertIn('原片路径不同', result['origin'])
        right = result['sides'][1]
        self.assertIn('采样 2 帧', right['coverage'])
        missing, point = right['points']
        self.assertEqual(missing['tone'], 'empty')
        self.assertEqual([s['threshold'] for s in point['scores']], [.65, .69, .97])
        self.assertEqual([s['value'] for s in missing['scores']], [.42, .75])
        self.store.delete(other)
        self.app.historyChanged.emit()
        self.assertEqual(self.library.selected, [self.a])
        self.assertFalse(self.library.comparison)

    def test_compare_previous_uses_same_import_in_order_despite_filters_and_partial_runs(self):
        self.store.set_result(self.record, photo(), 'partial', new_batch=True)
        sibling = self.store.add(self.root / 'private' / 'A.JPG', 'image', 'JPG')
        unrelated = self.store.set_result(sibling, photo('c'))
        current = self.store.set_result(self.record, photo('d'), new_batch=True)
        self.app.historyChanged.emit()
        self.library.setFilters(dict(query=current))
        self.assertEqual(len(self.library.rows), 1)
        self.assertEqual(self.library.rows[0]['priorBatch'], self.b)
        self.assertFalse(self.library.comparePrevious(sibling, unrelated))
        self.assertTrue(self.library.comparePrevious(self.record, current))
        self.assertEqual(self.library.selected, [self.b, current])
        self.assertEqual([s['number'] for s in self.library.comparison['sides']], [2, 4])

    def test_cancelled_export_and_suffix_completion_preserve_existing_files(self):
        self.assertTrue(self.library.comparePrevious(self.record, self.b))
        target = self.root / 'private.txt'
        target.write_bytes(b'original')
        for name, message in [('', '取消'), (str(target.with_suffix('')), '已存在'),
                              (str(target.with_suffix('.pdf')), '后缀')]:
            with patch('faceguard.library.QFileDialog.getSaveFileName', return_value=(name, '')):
                self.assertIn(message, self.library.exportComparison())
        self.assertEqual(target.read_bytes(), b'original')
        self.assertFalse(target.with_suffix('.pdf').exists())

    def test_pending_partial_and_cancelled_retest_do_not_displace_saved_completion(self):
        other = self.store.add(self.root / 'other.mp4', 'video', 'MP4')
        self.assertFalse(self.library.toggleBatch(other, ''))
        part = self.store.set_result(other, video(), 'partial')
        self.store.set_result(self.record, None, 'cancelled')
        self.app.historyChanged.emit()
        self.assertFalse(self.library.toggleBatch(other, part))
        self.pick(self.record, self.b)
        self.assertFalse(self.library.compare())
        self.pick(self.record, self.a)
        self.assertTrue(self.library.compare())

    def test_switch_store_discards_comparison_selection_and_search(self):
        self.pick(self.record, self.a)
        self.pick(self.record, self.b)
        self.assertTrue(self.library.compare())
        self.library.setFilters(dict(query='private'))
        self.app.history = HistoryStore(self.root / 'temporary.db')
        new = self.app.history.add(self.root / 'new.png', 'image', 'PNG')
        self.app.historyChanged.emit()
        self.assertEqual([r['id'] for r in self.library.rows], [new])
        self.assertFalse(self.library.selected or self.library.comparison)
        self.assertFalse(self.library.setFavorite(self.record, True))
        self.assertFalse(self.store.get(self.record)['favorite'])


if __name__ == '__main__':
    unittest.main()
