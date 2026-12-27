"""Produce a local x64 CPU-only portable ZIP. Never upload or install the result."""
import argparse
import hashlib
import importlib.metadata as metadata
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def render_icon(folder):
    from PySide6.QtSvg import QSvgRenderer
    from PySide6.QtGui import QImage, QPainter
    from PIL import Image
    renderer = QSvgRenderer(str(ROOT / 'src/faceguard/ui/brand.svg'))
    if not renderer.isValid():
        raise ValueError('Invalid brand.svg')
    canvas = QImage(256, 256, QImage.Format_RGBA8888)
    canvas.fill(0)
    with QPainter(canvas) as painter:
        renderer.render(painter)
    image = Image.frombytes('RGBA', (256, 256), bytes(canvas.constBits()))
    image.save(folder / 'FaceGuard.ico', sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])


def freeze(output):
    render_icon(output)
    with (output / 'freeze.log').open('w', encoding='utf-8') as log:
        subprocess.run([sys.executable, '-m', 'PyInstaller',
                        '--distpath', str(output / 'dist'), '--workpath', str(output.parent / 'build'),
                        str(ROOT / 'packaging/FaceGuard.spec')], cwd=ROOT, check=True,
                       stdout=log, stderr=subprocess.STDOUT)


def resources():
    from faceguard.model_registry import (checked_generation_profile, checked_resource,
                                         generation_profiles, manifest, MODEL_DIRECTORY)
    root = ROOT / 'weights'
    if MODEL_DIRECTORY.resolve() != (root / 'runtime').resolve():
        raise ValueError('Unset FACEGUARD_MODEL_DIR before building')
    files = [root / 'runtime/manifest.json', root / 'generation-candidates/manifest.json']
    for name in manifest()['files']:
        if Path(name).name != name:
            raise ValueError('Invalid runtime file name')
        files.append(checked_resource(name))
    for profile in generation_profiles()[1:]:
        files.append(checked_generation_profile(profile['id']))
    files.extend([root / 'face_detection_yunet_2023mar.onnx', root / 'YuNet-LICENSE.txt'])
    if len(set(files)) != 13 or not all(f.resolve().is_relative_to(root) for f in files):
        raise ValueError('Review model inventory before releasing this version')
    return {f.relative_to(ROOT).as_posix(): digest(f) for f in files}


def licenses(target):
    # Copy distribution license text only, never wheel metadata with install URLs.
    target.mkdir()
    shutil.copytree(ROOT / 'packaging/licenses', target / 'Qt')
    versions = {}
    for name in ('torch', 'torchvision', 'numpy', 'opencv-python', 'pillow',
                 'PySide6', 'PySide6_Essentials', 'PySide6_Addons', 'shiboken6',
                 'filelock', 'fsspec', 'Jinja2', 'MarkupSafe', 'mpmath', 'networkx',
                 'sympy', 'typing_extensions', 'tzdata', 'pyinstaller'):
        dist = metadata.distribution(name)
        versions[name] = dist.version
        for item in dist.files or ():
            path = Path(str(item))
            if path.is_absolute() or '..' in path.parts:
                continue
            if not path.name.lower().startswith(('license', 'copying', 'notice', 'copyright')):
                continue
            if path.suffix.lower() in {'.py', '.pyc', '.pyd'}:
                continue
            source = Path(dist.locate_file(item))
            if source.is_file():
                dest = target / name / path
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, dest)
    license_file = next((Path(sys.base_prefix) / n for n in ('LICENSE.txt', 'LICENSE_PYTHON.txt', 'LICENSE')
                         if (Path(sys.base_prefix) / n).is_file()), None)
    if license_file:
        shutil.copy2(license_file, target / 'Python-LICENSE.txt')
    # Conda supplies separate DLLs, whose notices do not appear in Python wheel RECORDs.
    for metadata_file in (Path(sys.prefix) / 'conda-meta').glob('*.json'):
        record = json.loads(metadata_file.read_text(encoding='utf-8'))
        name = record.get('name')
        if name not in ('openssl', 'libexpat', 'libffi', 'liblzma', 'libzlib', 'libsqlite', 'bzip2'):
            continue
        package = (record.get('link') or {}).get('source')
        if not package:
            continue
        folder = Path(package) / 'info/licenses'
        for notice in folder.glob('*'):
            if notice.is_file() and not notice.is_symlink():
                (target / name).mkdir(exist_ok=True)
                shutil.copy2(notice, target / name / notice.name)
    return versions


def complete_payload(payload, models):
    with (payload / 'FaceGuard.exe').open('rb') as stream:
        header = stream.read(1024)
    pe = struct.unpack_from('<I', header, 0x3c)[0]
    if (struct.unpack_from('<H', header, pe + 4)[0] != 0x8664 or
            struct.unpack_from('<H', header, pe + 24 + 68)[0] != 2):
        raise ValueError('Expected x64 GUI executable')
    for name, expected in models.items():
        destination = payload / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, destination)
        if digest(destination) != expected:
            raise ValueError('Model copy failed: ' + name)
    for name in ['LICENSE', 'docs/TEAM_QUICKSTART.md', 'docs/MODEL_CARD.md']:
        dest = payload / name
        dest.parent.mkdir(exist_ok=True)
        shutil.copy2(ROOT / name, dest)
    (payload / '使用说明.txt').write_text(
        '谛听 · FaceGuard    Windows x64 CPU 便携版\n\n'
        '请完整解压，然后双击 FaceGuard.exe。请保留 _internal 和 weights 文件夹。\n'
        '无需预装 Python、CUDA 或训练数据。启动时请允许 3D 庭景加载完成。\n'
        '在工作台选照片或视频 → 开始检测 → 查看结果 → 检测报告与导出。\n'
        '首次检测要校验并加载模型。未检出提示仍需结合原件核对，热力图仅供参考。\n'
        'Ctrl+H 查看历史，Ctrl+K 进入案例库，F1 打开说明。\n'
        '查看敏感材料前可在设置的“隐私与文件”中进入临时模式。\n'
        '日常历史和偏好保存在本机用户账户下，移走程序不会清除历史。\n'
        '备份包含文件路径和意见，未加密。请单独保管照片和视频。\n'
        '本包未签名。仅使用可信来源的副本，可用 SHA256SUMS.txt 核对文件。\n',
        encoding='utf-8-sig')
    versions = licenses(payload / 'THIRD_PARTY_LICENSES')
    info = dict(python=sys.version.split()[0], platform='windows-x64-cpu', models=models,
                dependencies=versions, training_data_included=False, signed=False)
    (payload / 'BUILD_INFO.json').write_text(json.dumps(info, indent=2), encoding='utf-8')


def archive(output):
    payload = output / 'dist/FaceGuard'
    target = output / 'FaceGuard-windows-x64-cpu.zip'
    with zipfile.ZipFile(target, 'x', zipfile.ZIP_DEFLATED, compresslevel=5) as bundle:
        for path in sorted(payload.rglob('*')):
            if path.is_file():
                bundle.write(path, path.relative_to(payload.parent))
    checksum = digest(target)
    (output / 'SHA256SUMS.txt').write_text(f'{checksum}  {target.name}\n', encoding='ascii')
    print(f'{target.name} {target.stat().st_size} bytes SHA256={checksum}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True, help='New directory under outputs/')
    args = parser.parse_args()
    output = args.output.resolve()
    if (ROOT / 'outputs').resolve() not in output.parents:
        parser.error('Build inside outputs/')
    import torch
    if sys.platform != 'win32' or sys.maxsize <= 2**32 or torch.version.cuda is not None:
        parser.error('Use a Windows x64 CPU build environment')
    models = resources()
    output.mkdir(parents=True, exist_ok=False)
    if (Path(sys.prefix) / 'conda-meta').is_dir():
        os.environ['PATH'] = str(Path(sys.prefix) / 'Library/bin') + os.pathsep + os.environ['PATH']
    freeze(output)
    complete_payload(output / 'dist/FaceGuard', models)
    archive(output)


if __name__ == '__main__':
    main()
