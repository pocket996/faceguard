"""Common report formats, readable Chinese and save-dialog behavior."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PySide6.QtCore import QSettings, QUrl
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication
from faceguard.app import AppController
from faceguard.reports import write_report
from faceguard.inference.result_text import result_lines


class ReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.root = Path(self.directory.name)
        self.result = dict(path='D:/照片/老人 & 家人.png', task='whole_face_generation',
                           decision='no_face', model_sha256='technical-only-hash')
        self.text = 'AI整脸生成\n  未找到人脸，无法判断'

    def tearDown(self):
        self.directory.cleanup()

    def test_text_is_readable_chinese_without_raw_technical_dump(self):
        path = self.root / '报告.txt'
        write_report(path, self.result, self.text)
        contents = path.read_text(encoding='utf-8-sig')
        self.assertIn(self.result['path'], contents)
        self.assertIn(self.text, contents)
        self.assertIn('不是真假概率', contents)
        self.assertNotIn('technical-only-hash', contents)

    def test_photo_quality_is_deduplicated_across_tasks_in_both_report_formats(self):
        face = dict(face_id=1, decision='no_generation_detected', score=.13, threshold=.7)
        item = dict(decision=face['decision'], face_results=[face])
        result = dict(path=self.result['path'], results={'generation': item, 'manipulation': item})
        self.assertNotIn('画质提示', ''.join(result_lines(result)))
        face['quality'] = dict(issues=['人脸偏小', '人脸靠近画面边缘'])
        text = '\n'.join(result_lines(result))
        for ext in ['txt', 'pdf']:
            path = self.root / ('report.' + ext)
            write_report(path, result, text)
            if ext == 'pdf':
                doc = QPdfDocument()
                self.assertEqual(doc.load(str(path)), QPdfDocument.Error.None_)
                rendered = ''.join(doc.getAllText(i).text() for i in range(doc.pageCount()))
                doc.close()
            else:
                rendered = path.read_text(encoding='utf-8-sig')
            for phrase in ['人脸偏小', '人脸靠近画面边缘', '不参与真伪判断']:
                self.assertEqual(rendered.count(phrase), 1)

    def test_video_quality_is_counted_per_sample_and_examples_are_bounded(self):
        face = dict(quality={'issues': ['人脸偏小']})
        frames = [dict(frame_index=i, seconds=i / 10 if i else None, faces=[face, face])
                  for i in reversed(range(6))]
        result = dict(sampling='adaptive_review', observations=frames, review_windows=[], fps=10,
                      legacy_baseline=dict(decision='no_manipulation_detected', score=.4))
        text = '\n'.join(result_lines(result))
        self.assertIn('6 个采样帧', text)
        self.assertIn('帧 0', text)
        self.assertIn('0.20 秒', text)
        self.assertNotIn('0.30 秒', text)
        self.assertEqual(text.count('人脸偏小'), 3)

    def test_clip_replay_requires_the_recorded_local_source(self):
        controller = AppController(QSettings(str(self.root / 'prefs.ini'), QSettings.Format.IniFormat))
        self.addCleanup(controller.shutdown)
        source = self.root / 'clip.mp4'
        source.write_bytes(b'test')
        controller._url = QUrl.fromLocalFile(str(source))
        controller._result = dict(media_type='video')
        controller._selected_record = dict(seconds=0)
        self.assertFalse(controller.canReplay())
        controller._result['source_signature'] = dict(size=4, mtime_ns=source.stat().st_mtime_ns)
        self.assertTrue(controller.canReplay())
        source.write_bytes(b'replaced')
        self.assertFalse(controller.canReplay())
        self.assertIn('原视频', controller.errorText)
        controller._url = QUrl.fromLocalFile(str(self.root / 'missing.avi'))
        self.assertFalse(controller.canReplay())

    def test_pdf_contains_chinese_results_and_paginates_long_reports(self):
        path = self.root / '报告.pdf'
        write_report(path, self.result, self.text + '\n逐脸结果：疑似生成 · 81.0/100' * 110)
        self.assertTrue(path.read_bytes().startswith(b'%PDF-'))
        document = QPdfDocument()
        self.assertEqual(document.load(str(path)), QPdfDocument.Error.None_)
        self.assertGreater(document.pageCount(), 1)
        text = ''.join(document.getAllText(i).text() for i in range(document.pageCount()))
        self.assertIn('FaceGuard', text)
        self.assertIn('疑似生成', text)
        self.assertIn('不是真假概率', text)
        self.assertNotIn('technical-only-hash', text)
        document.close()

    def test_save_dialog_defaults_to_pdf_and_honors_extensionless_text_selection(self):
        controller = AppController(QSettings(str(self.root / 'prefs.ini'), QSettings.Format.IniFormat))
        controller._result = self.result
        controller._name = '照片.png'
        with patch('faceguard.app.QFileDialog.getSaveFileName', return_value=(str(self.root / '我的报告'), '文本文档 (*.txt)')) as dialog:
            controller.saveReport()
        self.assertTrue(dialog.call_args.args[2].endswith('.pdf'))
        self.assertNotIn('*.json', dialog.call_args.args[3])
        self.assertTrue((self.root / '我的报告.txt').exists())
        with patch('faceguard.app.QFileDialog.getSaveFileName', return_value=(str(self.root / '默认报告'), 'PDF 文档 (*.pdf)')):
            controller.saveReport()
        self.assertTrue((self.root / '默认报告.pdf').read_bytes().startswith(b'%PDF-'))
        controller.shutdown()

    def test_unsupported_extension_does_not_overwrite_existing_file(self):
        path = self.root / '报告.docx'
        path.write_bytes(b'original')
        with self.assertRaises(ValueError):
            write_report(path, self.result, self.text)
        self.assertEqual(path.read_bytes(), b'original')


if __name__ == '__main__':
    unittest.main()
