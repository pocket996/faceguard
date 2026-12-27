"""Local-only photo manifests and a separate, path-free regression report."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile


MAX_ITEMS = 10_000
_MAX_BYTES = 16 * 1024 * 1024
_MANIFEST = 'faceguard.regression.manifest'
_REPORT = 'faceguard.regression.report'
_VERSION = 1
_PHOTOS = ('.jpg', '.jpeg', '.png', '.bmp', '.webp', '.tif', '.tiff')
_SHA = re.compile('[0-9a-f]{64}')
_LABELS = ('real', 'fake', 'unknown')
_STATUSES = ('paired', 'no_face', 'duplicate', 'missing', 'changed', 'error', 'unaligned', 'conflict')


def _local_file(value, *, photo=False):
    """Reject UNC, mapped drives and redirects *before* probing their targets."""
    try:
        raw = os.fspath(value)
    except TypeError:
        raise ValueError('请指定本机文件。') from None
    if (not isinstance(raw, str) or not raw or not raw.isprintable()
            or raw.startswith(('\\', '//')) or '://' in raw):
        raise ValueError('仅支持本机文件，不能使用网络或设备路径。')
    path = Path(raw)
    if photo and not path.is_absolute():
        raise ValueError('照片必须使用本机绝对路径。')
    if path.drive and not path.is_absolute():
        raise ValueError('请提供完整的盘符路径。')
    path = path.absolute()
    if '..' in path.parts or path.suffix.lower() not in (_PHOTOS if photo else ('.json',)):
        raise ValueError('请使用支持的照片路径。' if photo else '请选择 .json 文件。')
    if os.name == 'nt':
        import ctypes
        if (not re.fullmatch('[a-zA-Z]:', path.drive)
                or any(':' in p or p.endswith(('.', ' ')) or Path(p).is_reserved() for p in path.parts[1:])
                or ctypes.windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 5, 6)):
            raise ValueError('仅支持本地磁盘，不能使用网络驱动器或设备。')
    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            break  # Keep moved originals in the fixed list so the run can mark them missing.
        if (stat.S_ISLNK(info.st_mode)
                or getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError('文件路径不能经过符号链接或重解析点。')
        if part == path and not stat.S_ISREG(info.st_mode):
            raise ValueError('请选择普通文件。')
    return path


def validate_photo_path(path):
    """Check a photo location without decoding it or resolving an external link."""
    return _local_file(path, photo=True)


def photo_sha256(path):
    """Only fingerprint a readable still photo. Do not silently change an existing pin."""
    from PIL import Image

    photo = validate_photo_path(path)
    try:
        with photo.open('rb') as stream:
            before = os.fstat(stream.fileno())
            with Image.open(stream, formats=('JPEG', 'PNG', 'BMP', 'WEBP', 'TIFF')) as image:
                if image.width * image.height > 80_000_000 or getattr(image, 'is_animated', False):
                    raise ValueError('请使用 8000 万像素以内的单张照片。')
                image.load()
            stream.seek(0)
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    except (OSError, SyntaxError, Image.DecompressionBombError):
        raise ValueError('无法读取照片，请检查原片及格式。') from None
    after = photo.stat()
    if (not os.path.samestat(before, after) or before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns):
        raise ValueError('计算摘要期间原片已变化，请重新选择。')
    return digest


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('JSON 字段重复。')
    return result


def _items(items, *, pin, cancelled=None, progress=None):
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise ValueError(f'清单须包含 1 至 {MAX_ITEMS} 张照片。')
    result = []
    for i, item in enumerate(items, 1):
        if cancelled and cancelled():
            raise InterruptedError
        if (not isinstance(item, dict) or set(item) - {'path', 'sha256', 'label'}
                or item.get('label', 'unknown') not in _LABELS):
            raise ValueError(f'第 {i} 项字段或标签无效。')
        try:
            path = validate_photo_path(item.get('path'))
            digest = item.get('sha256')
            if pin and digest == '':
                digest = photo_sha256(path)
            if not isinstance(digest, str) or not _SHA.fullmatch(digest):
                raise ValueError('照片摘要无效。')
        except (OSError, ValueError, OverflowError):
            raise ValueError(f'第 {i} 项路径、照片格式或 SHA-256 无效。') from None
        result.append(dict(path=str(path), sha256=digest, label=item.get('label', 'unknown')))
        if progress and (i == 1 or i % 10 == 0 or i == len(items)):
            progress((i, len(items)))
    if cancelled and cancelled():
        raise InterruptedError
    return result


def load_manifest(path, *, cancelled=None, progress=None):
    """Load a pinned manifest, never fetching, opening or silently rehashing its photos."""
    source = _local_file(path)
    with source.open('rb') as stream:
        data = stream.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError('清单超过 16 MiB。')
    try:
        doc = json.loads(data.decode('utf-8-sig'), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise ValueError('清单须为 UTF-8 JSON，字段不可重复。') from None
    if (not isinstance(doc, dict) or set(doc) != {'format', 'version', 'items'}
            or doc['format'] != _MANIFEST or type(doc['version']) is not int or doc['version'] != _VERSION):
        raise ValueError('清单格式或版本不受支持。')
    return _items(doc['items'], pin=False, cancelled=cancelled, progress=progress)


def _write(path, payload):
    data = (json.dumps(payload, ensure_ascii=False, allow_nan=False, indent=2) + '\n').encode('utf-8')
    if len(data) > _MAX_BYTES:
        raise ValueError('JSON 文件超过 16 MiB。')
    temp = tempfile.NamedTemporaryFile(dir=path.parent, prefix='.faceguard-', delete=False)
    try:
        with temp:
            if temp.write(data) != len(data):
                raise OSError('文件未完整写入。')
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def save_manifest(path, items, *, cancelled=None, progress=None):
    """Pin only blank hashes. Re-saving a moved or changed original preserves its hash."""
    target = _local_file(path)
    pinned = _items(items, pin=True, cancelled=cancelled, progress=progress)
    _write(target, dict(format=_MANIFEST, version=_VERSION, items=pinned))
    return pinned


def report_target(path, manifest=None):
    """Protect the current manifest and any other fixed list selected as the output."""
    target = _local_file(path)
    source = _local_file(manifest) if manifest is not None else None
    if source is not None and (source == target or target.exists() and target.samefile(source)):
        raise ValueError('结果不能覆盖输入清单。')
    if target.exists():
        with target.open('rb') as stream:
            data = stream.read(_MAX_BYTES + 1)
        try:
            existing = json.loads(data.decode('utf-8-sig'))
        except (ValueError, RecursionError):
            existing = None
        if isinstance(existing, dict) and existing.get('format') == _MANIFEST:
            raise ValueError('结果不能覆盖固定清单。')
    return target


def _unit(value):
    return type(value) in (int, float) and 0 <= value <= 1


def _model(model):
    if (not isinstance(model, dict) or not _unit(model.get('threshold'))
            or not isinstance(model.get('sha256'), str) or not _SHA.fullmatch(model['sha256'])):
        raise ValueError('回归模型版本或阈值无效。')
    profile, detector, device = (model.get(key) for key in ('id', 'yunet_sha256', 'device'))
    result = dict(sha256=model['sha256'], threshold=model['threshold'])
    if isinstance(profile, str) and re.fullmatch('[a-zA-Z][a-zA-Z0-9_-]{0,63}', profile):
        result['id'] = profile
    if isinstance(detector, str) and _SHA.fullmatch(detector):
        result['yunet_sha256'] = detector
    if isinstance(device, str) and re.fullmatch('cpu|mps|cuda(?::[0-9]{1,3})?', device):
        result['device'] = device
    return result


def _row(index, row):
    if (not isinstance(row, dict) or type(row.get('index')) is not int or row['index'] != index
            or row.get('status') not in _STATUSES or row.get('label') not in _LABELS
            or not isinstance(row.get('sha256'), str) or row['sha256'] and not _SHA.fullmatch(row['sha256'])
            or not row['sha256'] and row['status'] not in ('missing', 'changed', 'error')):
        raise ValueError(f'第 {index + 1} 行回归记录无效。')
    result = {key: row[key] for key in ('index', 'status', 'sha256', 'label')}
    for side in ('left', 'right'):
        item = row.get(side)
        if item is None and row['status'] != 'paired':
            result[side] = None
        elif (isinstance(item, dict) and _unit(item.get('score')) and type(item.get('alert')) is bool
              and type(item.get('faces')) is int and 0 < item['faces'] < 2**31):
            result[side] = {k: item[k] for k in ('score', 'alert', 'faces')}
        else:
            raise ValueError(f'第 {index + 1} 行模型读数无效。')
    return result


def manifest_digest(items):
    """Path-independent identity for an ordered list of file versions and labels."""
    contents = ''.join(r['sha256'] + ' ' + r['label'] + '\n' for r in items)
    return hashlib.sha256(contents.encode('ascii')).hexdigest()


def _report(report):
    from .regression_engine import summarize

    if not isinstance(report, dict):
        raise ValueError('请先完成本轮回归。')
    total, rows, cancelled = (report.get(k) for k in ('total', 'rows', 'cancelled'))
    if (type(total) is not int or not 1 <= total <= MAX_ITEMS or type(cancelled) is not bool
            or not isinstance(rows, list) or len(rows) > total or not cancelled and len(rows) != total):
        raise ValueError('回归记录条数与清单不匹配。')
    rows = [_row(i, row) for i, row in enumerate(rows)]
    summary = summarize(rows)
    # Never relay notes, free-form error messages or arbitrary model metadata.
    # Recompute the metric denominators and reject stale on-screen summaries.
    supplied = report.get('summary')
    if not isinstance(supplied, dict) or any(
            k not in supplied or v != supplied[k] for k, v in summary.items()):
        raise ValueError('回归汇总与逐项记录不符，请重新计算。')
    fingerprint = None
    if len(rows) == total and all(r['sha256'] for r in rows):
        fingerprint = manifest_digest(rows)
    first = {}
    for row in rows:
        digest = row.pop('sha256')
        if row['status'] in ('duplicate', 'conflict'):
            row['first_index'] = first.get(digest)
        elif row['status'] not in ('missing', 'changed', 'error'):
            row['first_index'] = first.setdefault(digest, row['index'])
    statuses = Counter(r['status'] for r in rows)
    return dict(format=_REPORT, version=_VERSION, manifest_sha256=fingerprint,
                left=_model(report.get('left')), right=_model(report.get('right')),
                total=total, processed=len(rows), cancelled=cancelled,
                status_counts={k: statuses[k] for k in _STATUSES}, summary=summary, rows=rows,
                scope=dict(unit='按内容去重后的共同有效照片，一张照片中任一人脸触发即计一次提示。',
                           labelled='混淆统计仅含已标注且无标签冲突的共同有效照片。real 和 fake 分别为真图与生成图分母。',
                           changes='new_fp 为右侧新增误报，new_fn 为右侧新增漏报。两者均相对左侧逐图比较。',
                           index='index 从 0 开始，first_index 指相同内容首次出现的有效记录。'))


def export_report(path, report):
    """Write a path-free report. Individual image digests never leave the local list."""
    _write(report_target(path), _report(report))
