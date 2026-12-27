"""Exercise a locally built ZIP under a Unicode path with the development environment removed."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

from build_windows_release import ROOT, digest, resources


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=Path, required=True, help='Build directory created by build_windows_release.py')
    parser.add_argument('--photo', type=Path, required=True, help='Local portrait with a clearly detectable face')
    args = parser.parse_args()
    folder = args.build.resolve()
    if (ROOT / 'outputs').resolve() not in folder.parents:
        parser.error('Use your own build under outputs/')
    photo = args.photo.resolve(strict=True)
    bundle = folder / 'FaceGuard-windows-x64-cpu.zip'
    checksum = (folder / 'SHA256SUMS.txt').read_text(encoding='ascii').split()[0]
    if digest(bundle) != checksum:
        raise ValueError('ZIP checksum mismatch')
    from check_official_detection_ui import write_sample_video
    with tempfile.TemporaryDirectory(prefix='谛听 离线检查-', dir=folder) as temp:
        directory = Path(temp)
        with zipfile.ZipFile(bundle) as archive:
            for name in archive.namelist():
                path = Path(name)
                if (path.parts[:1] != ('FaceGuard',) or '..' in path.parts or ':' in name
                        or path.suffix.lower() in ('.sqlite3', '.fgbackup', '.avi', '.mp4')):
                    raise ValueError('Unexpected member ' + name)
            archive.extractall(directory)
        payload = directory / 'FaceGuard'
        expected = resources()
        actual = {p.relative_to(payload).as_posix(): digest(p)
                  for p in (payload / 'weights').rglob('*') if p.is_file()}
        if actual != expected:
            raise ValueError('Packaged weights differ from repository')
        video = write_sample_video(photo, directory)
        result = folder / 'verified'
        if result.exists():
            parser.error('Verification directory already exists. Keep the previous results or build in a fresh directory.')
        # Do not resolve DLLs, QML, Python, or models through the developer's environment.
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
            ('CONDA', 'PYTHON', 'PYINSTALLER', 'FACEGUARD_', 'QT_', 'QML', 'QSG_', 'VIRTUAL_ENV'))}
        system = os.environ['SystemRoot']
        env['PATH'] = os.pathsep.join((str(Path(system) / 'System32'), system))
        env.update(TMP=str(directory), TEMP=str(directory), TMPDIR=str(directory))
        process = subprocess.run([str(payload / 'FaceGuard.exe'), '--verify-package', str(result),
                                  '--photo', str(photo), '--video', str(video)],
                                 cwd=directory, env=env, timeout=260)
        output = result / 'report.json'
        if not output.is_file():
            raise RuntimeError(f'No verification report. Exit {process.returncode}.')
        report = json.loads(output.read_text(encoding='utf-8'))
        print(json.dumps(report, indent=2))
        if process.returncode or not report['passed'] or not report['frozen']:
            raise SystemExit(1)


if __name__ == '__main__':
    main()
