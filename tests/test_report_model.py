"""Ensure UI indices, privacy defaults and both export formats agree."""
from copy import deepcopy
from pathlib import Path
import sys
import tempfile
import unittest

from PIL import Image
from PySide6.QtCore import QSettings
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.app import AppController
from faceguard.cases import case_code
from faceguard.report_export import export_document
from faceguard.report_model import build_document, edition
from faceguard.report_session import render_images


def make_face(n, alert=False, task='generation'):
    return dict(face_id=n, bbox=[0, 0, 50, 40], detected_bbox=[n*8, 10, 20, 20],
                decision=('suspected_' + task if alert else 'no_' + task + '_detected'),
                score=.85 if alert else .21, threshold=.765432, quality=dict(issues=['人脸偏小']))


class IndexedReports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name)/'private.png'
        Image.new('RGB', (60, 40), '#d64e31').save(self.path)
        stat = self.path.stat()
        self.signature = dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns)
        self.photo = dict(path=str(self.path), source_signature=self.signature,
                          media_type='image', faces=2, results={
            'generation':dict(decision='multiple_face_results', face_results=[make_face(1),make_face(2)]),
            'manipulation':dict(decision='multiple_face_results',
                                face_results=[make_face(1, True, 'manipulation'),make_face(2,False,'manipulation')])
        })
        self.note = dict(kind='feedback', id='e124b246bd', title='篡改意见', opinion='疑似误报',
                         status='pending', reason='仅供复查 D:/private/person.jpg', frame=-1, detail=2)

    def test_repeated_face_has_one_position_and_two_scores(self):
        result = deepcopy(self.photo)
        doc, _ = build_document(self.photo, '0a1b', [self.note])
        self.assertEqual(doc['distribution'], ['alert', 'normal'])
        self.assertEqual(doc['anchors'][0]['detail'], 2)
        self.assertEqual(len(doc['entries']),2)
        lines = ' '.join(doc['entries'][0]['lines'])
        self.assertEqual(lines.count('阈值 0.7654'),2)
        self.assertEqual(lines.count('人脸偏小'),1)
        self.assertIn('P001',doc['notes'][0]['summary'])
        self.assertEqual(self.photo,result)

    def test_export_default_hidden_attachments_and_path_redaction(self):
        doc, _ = build_document(self.photo, 'batch', [self.note])
        out = self.path.with_suffix('.txt')
        for include in (True,False):
            export_document(out,edition(doc, include_notes=include))
            text = out.read_text(encoding='utf-8-sig')
            self.assertNotIn('private',text)
            self.assertEqual('仅供复查' in text,include)
            self.assertEqual(case_code(self.note['id']) in text,include)
            self.assertIn('P001',text)
        for alias in ('C:/file.png', 'a\nb', '人'*61):
            with self.assertRaises(ValueError):
                edition(doc,alias)
        for selection in (['R001'], ['absent'], ['P001']*7):
            with self.assertRaises(ValueError):
                edition(doc,selected=selection)

    def test_protected_image_pixels_and_replaced_source(self):
        doc, targets = build_document(self.photo)
        target = {'P001':targets['P001']}
        cropped = render_images(self.path, self.signature, target)['P001']
        self.assertEqual((cropped.width(),cropped.height()),(20,20))
        self.assertEqual(cropped.pixelColor(2,2).name(),'#d64e31')
        self.assertEqual(cropped.pixelColor(12,2).name(),'#263e37')
        full = render_images(self.path,self.signature,target,False)['P001']
        self.assertEqual((full.width(),full.height()),(60,40))
        self.path.write_bytes(b'replaced')
        with self.assertRaisesRegex(ValueError,'变化'):
            render_images(self.path,self.signature,target)
        self.assertEqual(render_images(self.path,None,{}),{})

    def test_video_distribution_and_location_gaps(self):
        face = make_face(1,True,'manipulation')
        video = dict(media_type='video',fps=10,sampled_frames=3,face_frames=1,
                     legacy_baseline=dict(decision='no_manipulation_detected',score=.2,threshold=.55),
                     observations=[dict(frame_index=0,seconds=0,faces=[]),
                                   dict(frame_index=2,seconds=.2,faces=[],unanalysed_faces=1),
                                   dict(frame_index=7,seconds=.7,faces=[face])])
        doc, targets = build_document(video)
        self.assertEqual(doc['distribution'],['empty','skipped','alert'])
        self.assertEqual(doc['anchors'][1]['detail'],-1)
        self.assertEqual(doc['entries'][0]['id'],'V001')
        self.assertEqual(targets['V001']['frame'],7)
        self.assertEqual(doc['conclusions'][0]['tone'],'normal')
        self.assertIn('0.7654',doc['entries'][0]['lines'][0])

    def test_memory_preview_can_be_reopened(self):
        controller = AppController(QSettings(str(self.path.parent/'config.ini'),QSettings.IniFormat))
        self.addCleanup(controller.shutdown)
        self.assertTrue(controller.load_file(str(self.path)))
        controller._on_result(self.photo)
        report=controller.report
        for attempt in range(2):
            self.assertTrue(report.prepare())
            self.assertTrue(report.generate(dict(format='pdf',pictures=['P001']),True))
            for _ in range(200):
                if not report.busy:
                    break
                QTest.qWait(25)
            self.assertFalse(report.busy)
            self.assertFalse(report.error,report.message)
            self.assertGreaterEqual(report.pageCount,3)
            self.assertTrue(report.gotoPage(report.pageCount))
            self.assertEqual(report.pageUrl.scheme(),'data')
            report.closePreview()
            self.assertEqual(report.pageCount,0)
            self.assertTrue(report.pageUrl.isEmpty())
        self.assertFalse(list(self.path.parent.glob('*.pdf')))


if __name__ == '__main__':
    unittest.main()
