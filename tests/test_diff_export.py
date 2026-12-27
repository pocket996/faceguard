"""Export real comparison projections from synthetic photo and video batches."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QSaveFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.diff_export import export_diff
from faceguard.library import compare_batches


def face(number, alert, task='manipulation', x=0):
    return dict(face_id=number, detected_bbox=[x, 4, 70, 95], bbox=[0, 0, 400, 400],
                decision='suspected_' + task if alert else 'no_' + task + '_detected',
                score=.8 if alert else .25, threshold=.66 if alert else .55,
                quality={'issues': ['私人画质文字 · 右阈值 0.0001\n隐藏备注']})


def photo(alert):
    heads = {}
    for key in ('generation', 'manipulation'):
        row = face(2 if alert else 1, alert if key == 'generation' else not alert, key)
        heads[key] = dict(face_results=[row], decision=row['decision'], model_label='私有模型标签',
                          model_sha256=('d' if alert else 'c') * 64)
    return dict(media_type='image', results=heads, faces=1)


def sample(index, *faces, skipped=0):
    return dict(frame_index=index, faces=list(faces), unanalysed_faces=skipped)


def video(*samples):
    return dict(media_type='video', observations=list(samples), sampled_frames=len(samples),
                legacy_baseline=dict(score=.92, threshold=.81, decision='suspected_manipulation'),
                temporal_review=dict(score=.97, threshold=.89, decision='review_alerts'))


def saved(i, result):
    payload = dict(result, source_signature=dict(size=4, mtime_ns=123456789))
    return dict(batch_id=str(i) * 32, batch_status='completed', batch_no=i, kind=result['media_type'],
                file_name='private.jpg', file_path='D:/private/private.jpg', reviews=[{'reason': '隐藏备注'}],
                batch_time=f'2026-12-27T17:00:0{i}+08:00', result_json=json.dumps(payload))


def compare(a, b):
    return compare_batches(saved(1, a), saved(2, b))


class DiffExportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.target = self.root / '差异清单.TXT'

    def export(self, comparison):
        self.assertIsNone(export_diff(self.target, comparison))
        raw = self.target.read_bytes()
        self.assertTrue(raw.startswith(b'\xef\xbb\xbf'))
        text = raw.decode('utf-8-sig')
        details = text.split('逐条明细\r\n')[1].splitlines()
        self.assertEqual(details[0].split('\t'),
                         ['序号', '差异类型', '位置', '任务', '左侧记录', '左阈值', '右侧记录', '右阈值'])
        return text, [line.split('\t') for line in details[1:]]

    def test_dual_photo_uses_only_validated_codes_and_structured_thresholds(self):
        comparison = compare(photo(False), photo(True))
        self.assertIn('私人画质文字', comparison['diff']['rows'][0]['detail'])
        for key in ('model', 'origin'):
            comparison[key] = '隐藏备注'
        comparison['diff']['summary'] = '隐藏备注'
        comparison['diff']['metrics'][0].update(value=99999, label='隐藏备注')
        original = deepcopy(comparison)
        self.target.write_bytes(b'previous')
        text, lines = self.export(comparison)
        self.assertEqual(comparison, original)
        self.assertEqual(lines, [
            ['1', '新增提示', 'P001 → P002', '整脸生成', '未提示 0.2500', '0.5500', '需复核 0.8000', '0.6600'],
            ['2', '提示消失', 'P001 → P002', '面部篡改', '需复核 0.8000', '0.6600', '未提示 0.2500', '0.5500']])
        for public in ('批次差异清单', '第 1 批', '第 2 批', '2026-12-27 17:00:02', '1' * 10,
                       '2' * 10, 'c' * 10, 'd' * 10, '新增提示    1 条', '共 2 条记录'):
            self.assertIn(public, text)
        for private in ('private', 'D:/', '隐藏备注', '私人画质文字', '私有模型标签',
                        '0.0001', '99999', '1' * 11, 'c' * 11):
            self.assertNotIn(private, text)

    def test_video_exports_every_kind_in_order_without_clip_or_window_scores(self):
        clear, alert = face(1, False), face(2, True)
        missing = dict(alert)
        del missing['threshold']
        left = video(sample(1, clear), sample(2, alert), sample(3, clear), sample(4),
                     sample(5), sample(6, missing), sample(7, clear, skipped=1))
        right = video(sample(1, alert), sample(2, clear), sample(3), sample(5),
                      sample(6, clear), sample(7, clear))
        comparison = compare(left, right)
        text, lines = self.export(comparison)
        rows = comparison['diff']['rows']
        self.assertEqual(len(rows), len(lines))
        self.assertEqual(len({r['kind'] for r in rows}), 6)
        kinds = dict(added='新增提示', removed='提示消失', location='定位变化',
                     sampling='采样差异', stable='判定一致', unknown='不可比')
        for i, (row, line) in enumerate(zip(rows, lines), 1):
            self.assertEqual(len(line), 8)
            self.assertEqual(line[0], str(i))
            self.assertEqual(kinds[row['kind']], line[1])
            self.assertEqual([line[k] for k in (2, 3, 4, 6)],
                             [row[k] for k in ('label', 'task', 'before', 'after')])
            if row['task'] in ('定位', '采样'):
                self.assertEqual((line[5], line[7]), ('—', '—'))
        for key, count in Counter(r['kind'] for r in rows).items():
            self.assertIn(f'{kinds[key]}    {count} 条', text)
        self.assertIn('帧 6 · #2 → #1\t单脸篡改\t需复核\t—\t未提示 0.2500\t0.5500', text)
        self.assertNotIn('0.8100', text)
        self.assertNotIn('0.8900', text)

    def test_missing_optional_metadata_is_not_copied_as_unchecked_text(self):
        empty = dict(media_type='image', faces=0, decision='no_face')
        comparison = compare(empty, empty)
        comparison['sides'][0].update(batch='private', number='private', time='private',
                                      modelIds=dict(generation='private'))
        text, lines = self.export(comparison)
        self.assertNotIn('private', text)
        self.assertIn('时间未记录', text)
        self.assertEqual(lines[0][2:], ['照片', '定位', '未找到脸', '—', '未找到脸', '—'])

    def test_invalid_or_unavailable_data_never_damages_an_existing_destination(self):
        original = compare(photo(False), photo(True))
        right = saved(2, photo(True))
        right['file_path'] = 'another.jpg'
        invalid = [None, {}, compare_batches(saved(1, photo(False)), right),
                   dict(original, sides=[]), dict(original, diff={'available': True, 'rows': []})]
        for field, value in (('kind', 'private'), ('label', 'P001\nprivate'), ('task', 'private'),
                             ('before', '未提示\tprivate'), ('after', 'private'),
                             ('thresholds', [True, .6]), ('thresholds', [None, float('nan')]),
                             ('thresholds', [.6, 1.2]), ('thresholds', [])):
            item = deepcopy(original)
            item['diff']['rows'][-1][field] = value
            invalid.append(item)
        self.target.write_bytes(b'previous')
        for comparison in invalid:
            with self.assertRaises(ValueError):
                export_diff(self.target, comparison)
        with self.assertRaises(ValueError):
            export_diff(self.root / 'file.csv', original)
        with self.assertRaises(OSError):
            export_diff(self.root / 'missing' / 'file.txt', original)
        self.assertEqual(self.target.read_bytes(), b'previous')
        self.assertEqual(list(self.root.iterdir()), [self.target])

    def test_short_write_cancels_atomic_replacement(self):
        class ShortWrite(QSaveFile):
            def write(self, data):
                return super().write(data[:12])

        self.target.write_bytes(b'previous')
        with patch('faceguard.diff_export.QSaveFile', ShortWrite):
            with self.assertRaises(OSError):
                export_diff(self.target, compare(photo(False), photo(True)))
        self.assertEqual(self.target.read_bytes(), b'previous')
        self.assertEqual(list(self.root.iterdir()), [self.target])


if __name__ == '__main__':
    unittest.main()
