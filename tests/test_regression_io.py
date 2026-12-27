"""Local pinned manifests, privacy and command-line gates on synthetic examples."""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'src')]
from faceguard import regression_io
from faceguard.regression_engine import summarize
from faceguard.regression_io import (MAX_ITEMS, export_report, load_manifest, photo_sha256,
                                     save_manifest, validate_photo_path)
from scripts import run_regression as cli


def row(i, label='unknown', left=False, right=False, status='paired', content=None):
    def reading(alert):
        return dict(alert=alert, score=.85 if alert else .25, faces=2, filename='private.jpg')

    key = str(i if content is None else content)
    return dict(index=i, label=label, status=status, reason='private-reason', path='D:/private.jpg',
                sha256=hashlib.sha256(key.encode()).hexdigest(),
                left=reading(left) if status == 'paired' else None,
                right=reading(right) if status == 'paired' else None)


def report(*rows):
    def model(name, letter):
        return dict(id=name, sha256=letter * 64, label='private-title', path='private-folder',
                    threshold=.5, device='cpu', yunet_sha256='f' * 64)

    return dict(left=model('stable', 'a'), right=model('candidate-v1', 'b'),
                rows=list(rows), total=len(rows), cancelled=False, summary=summarize(rows))


class RegressionIOTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / 'private-本机照片.png'
        Image.new('RGB', (16, 18), 'white').save(self.source)
        self.manifest = self.root / '固定清单.json'
        self.output = self.root / '脱敏结果.json'

    def pin(self):
        return save_manifest(self.manifest, [dict(path=str(self.source), sha256='')])

    def test_save_pins_new_content_and_roundtrip_never_rebaselines_a_changed_file(self):
        digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        expected = [dict(path=str(self.source), sha256=digest, label='unknown')]
        self.assertEqual(self.pin(), expected)
        self.assertEqual(load_manifest(self.manifest), expected)
        self.source.write_bytes(b'changed')
        with patch.object(regression_io, 'photo_sha256', side_effect=AssertionError('unexpected rehash')):
            self.assertEqual(save_manifest(self.manifest, expected), expected)
            self.source.unlink()
            self.assertEqual(load_manifest(self.manifest), expected)
            self.assertEqual(save_manifest(self.manifest, expected), expected)

    def test_strict_manifest_version_keys_size_and_labels(self):
        item, = self.pin()
        doc = json.loads(self.manifest.read_text('utf-8'))
        self.assertEqual(doc['version'], 1)
        invalid = [dict(doc, version=True), dict(doc, version=2), dict(doc, format='unrelated'),
                   dict(doc, unknown=1), dict(doc, items=[]), [], dict(doc, items='wrong')]
        for change in (dict(label='yes'), dict(sha256=''), dict(sha256='z' * 64),
                       dict(sha256=None), dict(path=1), dict(private=True)):
            invalid.append(dict(doc, items=[dict(item, **change)]))
        for case in invalid:
            self.manifest.write_text(json.dumps(case), 'utf-8')
            with self.assertRaises(ValueError):
                load_manifest(self.manifest)
        duplicate = json.dumps(doc).replace('"version": 1', '"version": 1, "version": 1')
        self.manifest.write_text(duplicate, 'utf-8')
        with self.assertRaises(ValueError):
            load_manifest(self.manifest)
        with self.assertRaises(ValueError):
            save_manifest(self.manifest, [item] * (MAX_ITEMS + 1))
        with patch.object(regression_io, '_MAX_BYTES', 10), self.assertRaises(ValueError):
            load_manifest(self.manifest)

    def test_rejects_nonphotos_and_redirected_or_network_paths_before_reading(self):
        with patch.object(Path, 'lstat', side_effect=AssertionError('unexpected filesystem probe')):
            for source in (r'\\server\share\photo.png', '//server/share/photo.png',
                           r'\\?\C:\photo.png', 'file:///D:/photo.png', 'https://site/portrait.png',
                           'relative.jpg', str(self.root / 'movie.mp4'), str(self.root / '..' / 'p.jpg')):
                with self.assertRaises(ValueError):
                    validate_photo_path(source)
            with self.assertRaises(ValueError):
                load_manifest('//server/share/index.json')
            if os.name == 'nt':
                with patch('ctypes.windll.kernel32.GetDriveTypeW', return_value=4), self.assertRaises(ValueError):
                    validate_photo_path(self.source)
        link = SimpleNamespace(st_mode=stat.S_IFLNK)
        with patch.object(Path, 'lstat', return_value=link) as probe, self.assertRaises(ValueError):
            validate_photo_path(self.source)
        self.assertEqual(probe.call_count, 1)
        self.source.write_bytes(b'not a photo')
        with self.assertRaises(ValueError):
            photo_sha256(self.source)
        with self.assertRaises(ValueError):
            self.pin()
        self.assertFalse(self.manifest.exists())

    def test_export_keeps_denominators_and_anonymous_row_order_without_source_content(self):
        batch = report(row(0, 'real', False, True), row(1, 'fake', True, False),
                       row(2), row(3, 'real', status='duplicate', content=0), row(4, status='no_face'))
        original = deepcopy(batch)
        self.assertIsNone(export_report(self.output, batch))
        self.assertEqual(batch, original)
        text = self.output.read_text('utf-8')
        result = json.loads(text)
        self.assertNotIn('private', text)
        for item in batch['rows']:
            self.assertNotIn(item['sha256'], text)
        self.assertEqual([r['index'] for r in result['rows']], list(range(5)))
        self.assertEqual(result['rows'][3]['first_index'], 0)
        self.assertEqual(result['summary'], batch['summary'])
        self.assertEqual(result['status_counts']['no_face'], 1)
        self.assertEqual(result['left']['yunet_sha256'], 'f' * 64)
        self.assertEqual(result['right']['device'], 'cpu')
        digest = result['manifest_sha256']
        self.assertRegex(digest, '^[0-9a-f]{64}$')
        batch['rows'][2]['label'] = 'real'
        batch['summary'] = summarize(batch['rows'])
        export_report(self.output, batch)
        self.assertNotEqual(digest, json.loads(self.output.read_text('utf-8'))['manifest_sha256'])

    def test_cancelled_and_unpinned_rows_have_no_complete_list_fingerprint(self):
        missing = dict(row(0, status='missing'), sha256='')
        for batch in (report(missing), dict(report(row(0)), total=2, cancelled=True)):
            export_report(self.output, batch)
            data = json.loads(self.output.read_text('utf-8'))
            self.assertIsNone(data['manifest_sha256'])
            self.assertEqual(data['processed'], 1)

    def test_failed_original_does_not_make_its_duplicate_point_to_itself(self):
        export_report(self.output, report(row(0, status='error'), row(1, status='duplicate', content=0)))
        self.assertIsNone(json.loads(self.output.read_bytes())['rows'][1]['first_index'])

    def test_cancel_during_verification_keeps_existing_manifest(self):
        pinned = self.pin()
        before = self.manifest.read_bytes()
        progress = []
        with self.assertRaises(InterruptedError):
            save_manifest(self.manifest, pinned * 20, progress=progress.append, cancelled=lambda: bool(progress))
        self.assertEqual(progress, [(1, 20)])
        self.assertEqual(self.manifest.read_bytes(), before)
        with self.assertRaises(InterruptedError):
            load_manifest(self.manifest, cancelled=lambda: True)

    def test_invalid_report_and_write_failure_keep_the_previous_file_and_manifest(self):
        self.pin()
        original = self.manifest.read_bytes()
        batch = report(row(0))
        with self.assertRaises(ValueError):
            export_report(self.manifest, batch)
        invalid = deepcopy(batch)
        invalid['rows'][0]['left']['score'] = float('nan')
        self.output.write_bytes(b'previous')
        for case in (invalid, dict(batch, total=2), dict(batch, summary={}), dict(batch, left={})):
            with self.assertRaises(ValueError):
                export_report(self.output, case)
        with patch.object(os, 'replace', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                export_report(self.output, batch)
            with self.assertRaises(OSError):
                self.pin()
        self.assertEqual(self.manifest.read_bytes(), original)
        self.assertEqual(self.output.read_bytes(), b'previous')
        self.assertFalse(list(self.root.glob('.faceguard-*')))

    def run_cli(self, batch, *options, output=None):
        items = [dict(path=str(self.source), sha256=r['sha256'], label=r['label']) for r in batch['rows']]
        save_manifest(self.manifest, items)
        args = ['--manifest', str(self.manifest), '--output', str(output or self.output),
                '--right', 'candidate-v1', *options]
        log = io.StringIO()
        with patch.object(cli, 'run_regression', return_value=batch) as runner, \
                redirect_stdout(log), redirect_stderr(log):
            code = cli.main(args)
        self.assertNotIn('private', log.getvalue())
        self.assertNotIn(' / 0', log.getvalue())
        if code != 2:
            runner.assert_called_once_with(items, 'stable', 'candidate-v1')
            if not batch['summary']['paired']:
                self.assertIn('提示 —', log.getvalue())
        return code

    def test_cli_lists_only_available_models_without_opening_a_manifest_or_running_detection(self):
        profiles = [dict(id='stable', label='基准'), dict(id='broken', label='错误安装')]
        log = io.StringIO()
        with patch.object(cli, 'generation_profiles', return_value=profiles), \
                patch.object(cli, 'checked_generation_profile', side_effect=[True, ValueError('private')]), \
                patch.object(cli, 'run_regression') as runner, patch.object(cli, 'load_manifest') as loader, \
                redirect_stdout(log), redirect_stderr(log):
            self.assertEqual(cli.main(['--list-models']), 0)
            self.assertEqual(log.getvalue().strip(), 'stable\t基准')
            self.assertEqual(cli.main(['--list-models', '--manifest', 'file.json']), 2)
            self.assertEqual(cli.main([]), 2)
            runner.assert_not_called()
            loader.assert_not_called()

    def test_cli_pinned_manifest_rejects_order_or_labels_before_loading_models(self):
        batch = report(row(0, 'real'), row(1, 'fake'))
        self.assertEqual(self.run_cli(batch), 0)
        snapshot = self.output.read_bytes()
        expected = json.loads(snapshot)['manifest_sha256']
        items = load_manifest(self.manifest)
        self.assertEqual(regression_io.manifest_digest(items), expected)
        args = ['--manifest', str(self.manifest), '--output', str(self.output),
                '--right', 'candidate-v1', '--expect-manifest']
        with patch.object(cli, 'run_regression') as runner, redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(args + ['bad']), 2)
            for changed in (items[::-1], [dict(items[0], label='unknown'), items[1]]):
                save_manifest(self.manifest, changed)
                self.assertEqual(cli.main(args + [expected]), 1)
            runner.assert_not_called()
        self.assertEqual(self.output.read_bytes(), snapshot)
        self.assertEqual(self.run_cli(batch, '--expect-manifest', expected), 0)

    def test_cli_new_fp_fn_compare_each_photo_even_when_net_errors_are_unchanged(self):
        batch = report(row(0, 'real', False, True), row(1, 'fake', True, False),
                       row(2, 'real', True, False), row(3, 'fake', False, True))
        self.assertEqual(batch['summary']['left'], batch['summary']['right'])
        for flag, limit in (('--max-new-errors', '1'), ('--max-new-fp', '0'),
                            ('--max-new-fn', '0'), ('--max-added', '1'), ('--min-paired', '5')):
            self.assertEqual(self.run_cli(batch, flag, limit), 1)
            self.assertTrue(self.output.is_file())
        self.assertEqual(self.run_cli(batch, '--max-new-errors', '2', '--max-new-fn', '1'), 0)

    def test_cli_incomplete_samples_zero_denominators_and_input_overwrite(self):
        self.assertEqual(self.run_cli(report(row(0)), output=self.manifest), 2)
        self.assertEqual(len(load_manifest(self.manifest)), 1)
        self.assertEqual(self.run_cli(report(row(0, status='no_face'))), 1)
        self.assertEqual(self.run_cli(report(row(0)), '--max-new-errors', '0'), 1)
        self.assertEqual(self.run_cli(report(row(0, 'real')), '--max-new-fn', '0'), 1)
        self.assertEqual(self.run_cli(report(row(0, 'fake')), '--max-new-fp', '0'), 1)
        self.assertEqual(self.run_cli(report(row(0)), '--max-added', '0'), 0)
        for status in ('missing', 'changed', 'error', 'unaligned'):
            self.assertEqual(self.run_cli(report(row(0), row(1, status=status))), 1)
        conflicting = report(row(0, 'real'), row(1, 'fake', status='conflict', content=0))
        self.assertEqual(self.run_cli(conflicting), 1)
        self.assertEqual(json.loads(self.output.read_text('utf-8'))['summary']['labelled'], 0)


if __name__ == '__main__':
    unittest.main()
