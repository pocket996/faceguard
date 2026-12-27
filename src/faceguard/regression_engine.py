"""Photo-level paired comparison using only the installed generation classifiers."""
from copy import deepcopy
from hashlib import sha256
from math import isfinite
import os
from pathlib import Path
import re
import stat

from .inference.inference_control import InferenceCancelled
from .model_registry import checked_generation_profile, generation_profiles, manifest
from .regression_io import MAX_ITEMS, validate_photo_path


_LABELS = ('real', 'fake', 'unknown')
_HASH = re.compile('[0-9a-f]{64}')
_MODEL_ERROR = '整脸生成模型校验或加载失败，请检查已安装的模型和推理环境。'


def summarize(rows):
    """Use the first verified copy. Conflicting labels never enter either confusion matrix."""
    labels, conflicts = {}, set()
    for row in rows:
        key = row['sha256']
        if row['status'] in ('paired', 'no_face', 'unaligned'):
            labels.setdefault(key, set()).add(row['label'])
        elif row['status'] in ('duplicate', 'conflict'):
            if key in labels:
                labels[key].add(row['label'])
            elif row['status'] == 'conflict':
                # A verified photo can fail inference. Its later duplicate carries
                # the conflict flag; generic error rows may only have an expected hash.
                conflicts.add(key)
    conflicts.update(key for key, values in labels.items() if {'real', 'fake'} <= values)
    counts = dict(tp=0, tn=0, fp=0, fn=0, alerts=0)
    result = dict(paired=0, labelled=0, real=0, fake=0, unknown=0, conflict=len(conflicts),
                  added=0, removed=0, both=0, neither=0, new_fp=0, new_fn=0,
                  left=counts.copy(), right=counts.copy())
    seen = set()
    for row in rows:
        key = row['sha256']
        if row['status'] != 'paired' or key in seen:
            continue
        seen.add(key)
        label = 'unknown' if key in conflicts else row['label']
        result['paired'] += 1
        result[label] += 1
        result['labelled'] += label != 'unknown'
        a, b = row['left']['alert'], row['right']['alert']
        result['added'] += b and not a
        result['removed'] += a and not b
        result['both'] += a and b
        result['neither'] += not a and not b
        result['new_fp'] += label == 'real' and b and not a
        result['new_fn'] += label == 'fake' and a and not b
        for side, alert in (('left', a), ('right', b)):
            result[side]['alerts'] += alert
            if label == 'fake':
                result[side]['tp' if alert else 'fn'] += 1
            elif label == 'real':
                result[side]['fp' if alert else 'tn'] += 1
    return result


def _profiles(left, right):
    catalog = manifest()
    registry = {p['id']: p for p in generation_profiles()}
    models = []
    for name in (left, right):
        entry = registry[name]
        stable = name == 'stable'
        digest = catalog['files']['generation.pt']['sha256'] if stable else entry['sha256']
        threshold = catalog['models']['generation.pt']['frame_threshold'] if stable else entry['threshold']
        if not _HASH.fullmatch(digest) or type(threshold) not in (float, int) or not 0 <= threshold <= 1:
            raise ValueError(_MODEL_ERROR)
        models.append(dict(id=name, label=entry['label'], sha256=digest, threshold=float(threshold),
                           yunet_sha256=catalog['files']['yunet.onnx']['sha256'], device=''))
    return models


def _load_model(profile):
    # Eagerly initialize both heads so a missing weight cannot look like a batch of bad images.
    from .inference.face_analysis import FaceAnalyzer, GenerationPredictor
    path = checked_generation_profile(profile['id'])
    analyzer = FaceAnalyzer(generation_checkpoint=path)
    model = analyzer.generation = GenerationPredictor(checkpoint=path, device=analyzer.device)
    if (model.model_sha256 != profile['sha256'] or model.state['frame_threshold'] != profile['threshold']
            or model.state['yunet_sha256'] != profile['yunet_sha256']):
        raise ValueError(_MODEL_ERROR)
    profile['device'] = str(model.device)
    return analyzer


class _Changed(Exception):
    pass


class _Unaligned(Exception):
    pass


class _PredictionFailed(Exception):
    pass


def _version(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _fingerprint(path, check):
    path = validate_photo_path(path)
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError
    digest = sha256()
    with path.open('rb') as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ValueError
        before = _version(info)
        while data := source.read(1024 * 1024):
            check()
            digest.update(data)
        if before != _version(os.fstat(source.fileno())):
            raise _Changed
    if before != _version(path.lstat()):
        raise _Changed
    return digest.hexdigest(), before


def _inspect(path):
    from PIL import Image
    with Image.open(path, formats=('JPEG', 'PNG', 'WEBP', 'TIFF', 'BMP')) as photo:
        if photo.width * photo.height > 80_000_000 or getattr(photo, 'is_animated', False):
            raise ValueError
        photo.load()


def _classify(result, model):
    """Keep the original per-face decision. The maximum is a display score, never a new cutoff."""
    faces = result['face_results']
    n = len(faces)
    if (result['model_sha256'] != model['sha256'] or result['faces'] != n
            or result['detected_faces'] != n or result['unanalysed_faces'] != 0):
        raise _Unaligned
    if not faces:
        if result['decision'] != 'no_face':
            raise _Unaligned
        return set(), None
    positions = set()
    alerts, scores = [], []
    for face in faces:
        detector, crop = face['detected_bbox'], face['bbox']
        if (len(detector) != 4 or len(crop) != 4
                or not all(type(x) in (int, float) and isfinite(x) for x in (*detector, *crop))
                or min(detector[2:]) <= 0 or crop[0] >= crop[2] or crop[1] >= crop[3]):
            raise _Unaligned
        positions.add((*detector, *crop))
        score = face['score']
        if (type(score) not in (float, int) or not 0 <= score <= 1
                or face['threshold'] != model['threshold']):
            raise _Unaligned
        alert = score >= model['threshold']
        if face['decision'] != ('suspected_generation' if alert else 'no_generation_detected'):
            raise _Unaligned
        scores.append(float(score))
        alerts.append(alert)
    if len(positions) != n:
        raise _Unaligned
    return positions, dict(score=max(scores), alert=any(alerts), faces=n)


def _pair(path, fingerprint, models, analyzers, check):
    _inspect(path)
    outputs = []
    for model, analyzer in zip(models, analyzers):
        check()
        try:
            result = analyzer.predict(path, task='generation', progress=check)
        except InferenceCancelled:
            raise
        except Exception:
            raise _PredictionFailed from None
        finally:
            check()
            if _fingerprint(path, check) != fingerprint:
                raise _Changed
        try:
            outputs.append(_classify(result, model))
        except (TypeError, KeyError, OverflowError):
            raise _Unaligned from None
    (first, a), (second, b) = outputs
    if first != second:
        raise _Unaligned
    return a, b


def _evaluate(index, item, models, analyzers, seen, check):
    expected, label = item['sha256'], item['label']
    row = dict(index=index, sha256=expected, label=label, left=None, right=None)
    fingerprint = None
    try:
        path = Path(item['path'])
        fingerprint = _fingerprint(path, check)
        key = fingerprint[0]
        if expected and expected != key:
            raise _Changed
        row['sha256'] = key
        if key in seen:
            seen[key].add(label)
            if {'real', 'fake'} <= seen[key]:
                return dict(row, status='conflict', reason='相同内容的标签冲突，该组不计入标注统计。')
            return dict(row, status='duplicate', reason='照片内容重复，仅保留首次记录。')
        try:
            a, b = _pair(path, fingerprint, models, analyzers, check)
        except _PredictionFailed:
            seen[key] = {label}
            return dict(row, status='error', reason='照片校验通过，但模型推理失败。')
        except _Unaligned:
            seen[key] = {label}
            return dict(row, status='unaligned', reason='人脸定位或判分记录不完整、不一致，未纳入配对。')
        seen[key] = {label}
        if not a:
            return dict(row, status='no_face', reason='两侧均未找到人脸，未纳入配对。')
        return dict(row, status='paired', reason='', left=a, right=b)
    except InferenceCancelled:
        raise
    except FileNotFoundError:
        if fingerprint is None:
            return dict(row, status='missing', reason='找不到本机原照片。')
    except _Changed:
        pass
    except Exception:
        return dict(row, status='error', reason='无法读取照片或完成推理，请检查本机路径、照片尺寸与格式。')
    return dict(row, status='changed', reason='原照片内容与记录不符，或在检测期间发生变化。')


def run_regression(items, left, right, *, progress=None, cancelled=None):
    """Return only complete rows, in input order. Model failures abort before any photo runs."""
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
        raise ValueError(f'请提供 1 至 {MAX_ITEMS} 张照片。')
    if left == right:
        raise ValueError('请选用两个不同的整脸生成模型。')
    for item in items:
        if (not isinstance(item, dict) or item.get('label') not in _LABELS
                or not isinstance(item.get('path'), str) or not isinstance(item.get('sha256'), str)
                or item['sha256'] and not _HASH.fullmatch(item['sha256'])):
            raise ValueError('照片清单格式、标注或校验值不正确。')

    def check(*_):
        if cancelled and cancelled():
            raise InferenceCancelled()

    try:
        models = _profiles(left, right)
    except Exception:
        raise ValueError(_MODEL_ERROR) from None
    if models[0]['sha256'] == models[1]['sha256']:
        raise ValueError('两侧模型内容相同，请更换其中一个。')
    rows, seen, analyzers = [], {}, []
    stopped = False
    try:
        for model in models:
            check()
            try:
                analyzers.append(_load_model(model))
            except Exception:
                raise ValueError(_MODEL_ERROR) from None
        for index, item in enumerate(items):
            check()
            row = _evaluate(index, item, models, analyzers, seen, check)
            rows.append(row)
            if progress:
                progress(deepcopy(row))
    except InferenceCancelled:
        stopped = True
    return dict(left=models[0], right=models[1], total=len(items), rows=rows,
                summary=summarize(rows), cancelled=stopped)
