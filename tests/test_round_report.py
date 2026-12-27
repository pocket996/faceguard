"""Exercise native Qt text extraction, privacy projection and atomic round exports."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QFontDatabase
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.cases import case_code, LABELS
from faceguard.round_report import export_round_report


START = '2026-12-27T17:49:53.123456+08:00'
CODE = re.compile(r'FG-[0-9A-F]{16}')
ACTIONS = ('remaining', 'verified', 'insufficient', 'pending', 'skipped', 'unavailable')


def fixtures(count):
    tasks = list(LABELS['task'].values())
    issues = list(LABELS['issue'].values()) + ['']
    return [dict(code=case_code('entry-' + str(i)), kindLabel=('照片', '视频')[i % 2],
                 taskLabel=tasks[i % len(tasks)], issueLabel=issues[i % len(issues)],
                 action=ACTIONS[i % len(ACTIONS)]) for i in range(count)]


class RoundReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # Windows' offscreen Qt plugin cannot enumerate system fonts by itself.
        if sys.platform == 'win32' and not QFontDatabase.families():
            fonts = Path(os.environ['WINDIR']) / 'Fonts'
            for name in ('msyh.ttc', 'msyhbd.ttc', 'simsun.ttc'):
                font_id = QFontDatabase.addApplicationFont(str(fonts / name))
                if font_id >= 0:
                    cls.addClassCleanup(QFontDatabase.removeApplicationFont, font_id)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.pdf = self.root / '本轮复核.pdf'
        self.txt = self.root / '本轮复核.TXT'

    def extract_pages(self):
        # Opening a filename directly can keep a file handle alive on Windows.
        data = QBuffer()
        data.setData(self.pdf.read_bytes())
        self.assertTrue(data.open(QIODevice.ReadOnly))
        reader = QPdfDocument()
        reader.load(data)
        try:
            self.assertEqual(reader.status(), QPdfDocument.Status.Ready)
            return [reader.getAllText(i).text() for i in range(reader.pageCount())]
        finally:
            reader.close()
            data.close()

    def test_saved_pending_is_not_remaining_and_counts_match_both_formats(self):
        rows = fixtures(6)
        for row in rows:
            row['issueLabel'] = '疑似误报'
        rows[0]['action'] = 'pending'
        rows.extend(fixtures(7)[-1:])
        original = deepcopy(rows)
        for path in (self.txt, self.pdf):
            self.assertIsNone(export_round_report(path, rows, START))
        self.assertEqual(rows, original)
        self.assertTrue(self.txt.read_bytes().startswith(b'\xef\xbb\xbf'))
        page, = self.extract_pages()
        for source in (page, self.txt.read_text(encoding='utf-8-sig')):
            text = ' '.join(source.split())
            for phrase in ('本轮复核报告', '2026-12-27 17:49:53', '本轮共 7 条意见', '已保存 4 条',
                           '已核实 1 条', '依据不足 1 条', '未处理 1 条', '保留待核实 2 条',
                           '跳过 1 条', '不可用 1 条', '问题分布', '阅读提示', '逐条明细'):
                self.assertIn(phrase, text)
            self.assertIn('疑似误报 6 1 1 2 0 1 1', text)
            self.assertNotIn('准确率', text)
            self.assertEqual(CODE.findall(text), [r['code'] for r in rows])

    def test_worker_export_has_searchable_ordered_codes_and_headers_on_every_page(self):
        rows = fixtures(143)
        with ThreadPoolExecutor(max_workers=1) as worker:
            worker.submit(export_round_report, self.pdf, rows, START).result(timeout=30)
        pages = self.extract_pages()
        self.assertGreaterEqual(len(pages), 6)
        self.assertEqual(CODE.findall('\n'.join(pages)), [r['code'] for r in rows])
        for index, page in enumerate(pages, 1):
            text = ' '.join(page.split())
            self.assertIn(f'第 {index} 页 / 共 {len(pages)} 页', text)
            self.assertIn('逐条明细', text)
            self.assertIn('序号 案例编号 媒体 任务 问题类别 本轮处理', text)
            self.assertTrue(CODE.search(text))
        self.assertIn(rows[-1]['code'], pages[-1])

    def test_closed_vocabulary_excludes_free_text_and_missing_rows_remain_searchable(self):
        row = dict(code=case_code('deleted'), action='unavailable', title='用户私密内容',
                   path='D:/private/source.jpg', reason='不应写入意见', source='个人来源',
                   case=dict(scene='个人场景'), kindLabel='照片\n个人信息', issueLabel='D:/private',
                   taskLabel=None)
        for path in (self.txt, self.pdf):
            export_round_report(path, [row], '2026-12-27T09:49:53Z')
        self.assertNotIn(b'/Subtype /Image', self.pdf.read_bytes())
        for source in (self.extract_pages()[0], self.txt.read_text(encoding='utf-8-sig')):
            text = ' '.join(source.split())
            self.assertIn('2026-12-27 17:49:53', text)
            self.assertIn(row['code'] + ' 未记录 未记录 未记录 不可用', text)
            for value in ('private', '用户私密内容', '不应写入意见', '个人来源', '个人场景', '个人信息'):
                self.assertNotIn(value, text)

    def test_invalid_data_never_replaces_an_existing_file(self):
        self.txt.write_bytes(b'previous')
        valid, = fixtures(1)
        for rows, stamp in (([], START), ([dict(valid, action='other')], START),
                            ([dict(valid, code=valid['code'] + '\nD:/private')], START),
                            ([valid], 'not a date'), ([None], START)):
            with self.assertRaises(ValueError):
                export_round_report(self.txt, rows, stamp)
        with self.assertRaises(ValueError):
            export_round_report(self.root / 'report.html', [valid], START)
        with self.assertRaises(OSError):
            export_round_report(self.root / 'missing' / 'report.pdf', [valid], START)
        self.assertEqual(self.txt.read_bytes(), b'previous')
        self.assertEqual(list(self.root.iterdir()), [self.txt])

    def test_failed_render_after_open_preserves_destination_and_removes_temp_file(self):
        def partial(device, doc):
            device.write(b'partial output')
            raise OSError('render failed')

        for path, renderer, failure in ((self.pdf, '_pdf_report', partial),
                                        (self.txt, '_text_report', OSError('encoding failed'))):
            path.write_bytes(b'previous')
            with patch('faceguard.round_report.' + renderer, side_effect=failure):
                with self.assertRaises(OSError):
                    export_round_report(path, fixtures(2), START)
            self.assertEqual(path.read_bytes(), b'previous')
        self.assertEqual(set(self.root.iterdir()), {self.pdf, self.txt})


if __name__ == '__main__':
    unittest.main()
