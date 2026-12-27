"""Round-trip the actual desktop report renderer, including failed overwrites."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QImage
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.report_export import export_document


class ReportExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.pdf = self.root / '报告.pdf'
        self.txt = self.root / '报告.TXT'
        self.doc = dict(alias='示例 & 访谈.mp4', batch='FG-000007', detected='2026-12-27 08:00',
                        media='视频', coverage='共采样 4 帧', limits=['未采样位置仍可能漏检。'],
                        conclusions=[dict(title='片段复核', text='需人工查看', tone='alert')],
                        distribution=['normal', 'alert', 'empty', 'skipped'],
                        entries=[dict(id='V001', title='时段 1.20 至 1.40 秒', tone='alert',
                                      summary='临时轨迹 3', lines=['人脸 #1', '模型分仅供复核。'])],
                        notes=[dict(id='R012', title='对应 V001', summary='人工补查', tone='muted',
                                    lines=['补查意见不更改原始结论。'])], extra=['备注结束'])

    def read_pdf(self):
        pdf = QPdfDocument()
        self.assertEqual(pdf.load(str(self.pdf)), QPdfDocument.Error.None_)
        pages = [pdf.getAllText(i).text() for i in range(pdf.pageCount())]
        pdf.close()
        return pages

    def test_searchable_sections_and_index_match_text(self):
        original = deepcopy(self.doc)
        export_document(self.pdf, self.doc)
        export_document(self.txt, self.doc)
        pages = self.read_pdf()
        self.assertEqual(len(pages), 3)
        self.assertIn('报告索引', pages[0])
        self.assertIn('第 3 页', pages[0])
        self.assertIn('临时轨迹', pages[1])
        self.assertIn('补查意见', pages[2])
        self.assertNotIn('补查意见', pages[0])
        self.assertIn('备注结束', pages[0])
        self.assertNotIn('附图', ''.join(pages))
        self.assertTrue(self.txt.read_bytes().startswith(b'\xef\xbb\xbf'))
        for text in (''.join(pages), self.txt.read_text(encoding='utf-8-sig')):
            for phrase in ('FaceGuard', self.doc['alias'], self.doc['batch'], '片段复核', '采样点分布',
                           '需复核', '未提示', '未找到脸', '有脸未分类', 'V001', 'R012', '备注结束'):
                self.assertIn(phrase, text)
        self.assertEqual(self.doc, original)

    def test_long_record_repeats_id_on_continuations_and_preserves_all_lines(self):
        item = self.doc['entries'][0]
        item['title'] = '标题跨行' * 36
        item['lines'] = [f'样本位置 #{i:03d}' for i in range(130)]
        original = '中文正文' + 'A'*420 + '\n   保留原样 & <摘要>\n正文尾部'
        self.doc.update(notes=[], extra=[original])
        export_document(self.pdf, self.doc)
        export_document(self.txt, self.doc)
        pages = self.read_pdf()
        self.assertGreaterEqual(len(pages), 6)
        for page in pages[1:-1]:
            self.assertIn('V001', page)
        self.assertIn('续', pages[2])
        self.assertIn('正文尾部', pages[-1])
        for line in item['lines']:
            self.assertEqual(''.join(pages).count(line), 1)
        self.assertIn(original, self.txt.read_text(encoding='utf-8-sig'))

    def test_oversized_overview_keeps_index_on_cover(self):
        self.doc['limits'] = ['这是一段很长的说明。' * 180 + '完整保留']
        self.doc['alias'] = '访谈片段' * 30 + '.mp4'
        export_document(self.pdf, self.doc)
        pages = self.read_pdf()
        self.assertIn('报告索引', pages[0])
        self.assertIn('完整保留', ''.join(pages))
        self.assertIn(f'第 {len(pages)-1} 页', pages[0])

    def test_overview_only_without_embedded_images(self):
        doc = dict(self.doc, entries=[], notes=[], extra=[], distribution=[], media='照片')
        export_document(self.pdf, doc)
        page, = self.read_pdf()
        self.assertIn('照片', page)
        self.assertNotIn('报告索引', page)
        self.assertNotIn('采样点分布', page)
        self.assertNotIn(b'/Subtype /Image', self.pdf.read_bytes())

    def test_plate_references_detail_page_and_embeds_supplied_pixels(self):
        image = QImage(100, 180, QImage.Format.Format_RGB32)
        image.fill(QColor('#a23515'))
        export_document(self.pdf, self.doc, {'V001': image})
        pages = self.read_pdf()
        self.assertEqual(len(pages), 4)
        self.assertIn('V001', pages[-1])
        self.assertIn('对应条目见第 2 页', pages[-1])
        pdf = QPdfDocument()
        self.assertEqual(pdf.load(str(self.pdf)), QPdfDocument.Error.None_)
        plate = pdf.render(pdf.pageCount()-1, QSize(992, 1403))
        pdf.close()
        self.assertGreater(plate.pixelColor(496, 400).red(), 130)
        self.assertLess(plate.pixelColor(496, 400).green(), 100)
        self.assertGreater(plate.pixelColor(90, 400).green(), 210)

    def test_render_errors_never_truncate_existing_report(self):
        for filename, method in ((self.pdf, '_pdf_report'), (self.txt, '_text_report')):
            filename.write_bytes(b'previous file')
            with patch('faceguard.report_export.'+method, side_effect=OSError('render failed')):
                with self.assertRaises(OSError):
                    export_document(filename, self.doc)
            self.assertEqual(filename.read_bytes(), b'previous file')
        self.assertEqual(set(self.root.iterdir()), {self.txt, self.pdf})
        with self.assertRaises(ValueError):
            export_document(self.pdf, self.doc, {'V001': QImage()})
        with self.assertRaises(ValueError):
            export_document(self.txt, self.doc, {'V001': QImage(2, 2, QImage.Format.Format_RGB32)})
        with self.assertRaises(ValueError):
            export_document(self.root / 'unsafe.svg', self.doc)
        self.assertEqual(self.pdf.read_bytes(), b'previous file')


if __name__ == '__main__':
    unittest.main()
