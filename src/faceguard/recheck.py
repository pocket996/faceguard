"""User-directed, bounded rechecks. Never append evidence to the original prediction."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import heapq
import math
from pathlib import Path
import threading
import time

from PySide6.QtCore import QThread, Signal

from faceguard.detection import face_markers
from faceguard.inference.inference_control import InferenceCancelled
from faceguard.model_registry import checked_resource, digest, generation_profiles, manifest
from faceguard.video_decode import frame_count, read_frame, sparse_capture


MAX_ADDED = 48
MAX_ORIGINAL = 144
MAX_FACES = 32


def additional_frames(first, last, covered, budget=MAX_ADDED):
    """Bisect the largest unsampled gaps. Space depends on sample count, never duration."""
    if type(budget) is not int or not 1 <= budget <= MAX_ADDED:
        raise ValueError(f'单次补采预算应为 1 至 {MAX_ADDED} 帧。')
    gaps = []

    def push(left, right):
        if left <= right:
            heapq.heappush(gaps, (left - right, left, right))

    left = first
    for index in sorted(set(covered)):
        if first <= index <= last:
            push(left, index - 1)
            left = index + 1
    push(left, last)
    selected = []
    while gaps and len(selected) < budget:
        _, left, right = heapq.heappop(gaps)
        middle = (left + right) // 2
        selected.append(middle)
        push(left, middle - 1)
        push(middle + 1, right)
    return sorted(selected)


def _signature(path):
    try:
        stat = path.stat()
    except OSError as exc:
        raise ValueError('原文件无法读取，请重新选择。') from exc
    return dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns)


def _resources(result):
    """Older results identify the detector indirectly through the classifier manifest."""
    catalog = manifest()
    yunet = checked_resource('yunet.onnx')
    detector_hash = digest(yunet)
    if result.get('yunet_sha256', detector_hash) != detector_hash:
        raise ValueError('原人脸定位模型已变化，请重新检测。')
    task = 'generation' if result.get('task') == 'whole_face_generation' else 'manipulation'
    branches = result.get('results', {task: result})
    if not branches:
        raise ValueError('缺少原检测模型记录，请重新检测。')
    for key, branch in branches.items():
        name = key + '.pt'
        expected = catalog['files'][name]['sha256']
        if key == 'generation' and result.get('generation_model_profile', 'stable') != 'stable':
            expected = next((p['sha256'] for p in generation_profiles()
                             if p['id'] == result['generation_model_profile']), None)
        if (not expected or branch.get('model_sha256') != expected
                or catalog['models'][name]['yunet_sha256'] != detector_hash):
            raise ValueError('检测模型与原记录不匹配，请先恢复对应版本或重新检测。')
    return yunet, detector_hash, catalog['models']['manipulation.pt']['frame_threshold']


@contextmanager
def _video(path):
    capture = sparse_capture(path)
    try:
        yield capture, frame_count(capture)
    finally:
        capture.release()


def _rectangle(rect):
    values = [rect.get(k) for k in ('x', 'y', 'w', 'h')] if isinstance(rect, dict) else rect
    if (not isinstance(values, (list, tuple)) or len(values) != 4 or
            any(type(v) not in (int, float) or not math.isfinite(v) for v in values)):
        raise ValueError('请选择有效的人脸区域。')
    x, y, w, h = values
    if min(x, y) < 0 or min(w, h) <= 0 or max(x+w, y+h) > 1.000001:
        raise ValueError('补查区域超出原图，请重新框选。')
    return dict(x=x, y=y, w=min(w, 1-x), h=min(h, 1-y))


def _localize(frame, rect, model, check_cancel):
    """Resize only a padded selection. Project detections back to oriented source pixels."""
    import cv2
    import numpy as np
    from faceguard.inference.media_faces import create_face_detector
    height, width = frame.shape[:2]
    x, y = rect['x'] * width, rect['y'] * height
    w, h = rect['w'] * width, rect['h'] * height
    if min(w, h) < 4:
        raise ValueError('补查区域过小，请扩大选框。')
    x0, y0 = max(0, math.floor(x-.25*w)), max(0, math.floor(y-.25*h))
    x1, y1 = min(width, math.ceil(x+1.25*w)), min(height, math.ceil(y+1.25*h))
    side = max(x1-x0, y1-y0)
    scale = min(1280 / side, max(1.25, min(3., 480 / side)))
    size = (max(1, round((x1-x0)*scale)), max(1, round((y1-y0)*scale)))
    if min(size) < 8:
        raise ValueError('补查区域过窄，请重新框选。')
    image = cv2.resize(frame[y0:y1, x0:x1], size, interpolation=cv2.INTER_LINEAR if scale > 1 else cv2.INTER_AREA)
    detector = create_face_detector(model, size)
    check_cancel()
    _, detections = detector.detect(image)
    check_cancel()
    sx, sy = (x1-x0) / size[0], (y1-y0) / size[1]
    faces = []
    for row in detections if detections is not None else ():
        if len(row) < 15 or not np.isfinite(row).all():
            continue
        left, top = x0 + float(row[0])*sx, y0 + float(row[1])*sy
        fw, fh = float(row[2])*sx, float(row[3])*sy
        if min(fw, fh) <= 0 or not (x <= left+fw/2 <= x+w and y <= top+fh/2 <= y+h):
            continue
        points = [[x0+float(px)*sx, y0+float(py)*sy] for px, py in row[4:14].reshape(5, 2)]
        box = [max(0, math.floor(left)), max(0, math.floor(top)),
               min(width, math.ceil(left+fw)), min(height, math.ceil(top+fh))]
        faces.append(dict(bbox=box, detected_bbox=[left, top, fw, fh], landmarks=points,
                          detector_confidence=float(row[-1])))
    faces.sort(key=lambda f: -f['detector_confidence'])
    for index, face in enumerate(faces[:MAX_FACES], 1):
        face['face_id'] = index
    return faces[:MAX_FACES], len(faces), size


def _region(path, result, rect, index, model, check_cancel, progress):
    import cv2
    rect = _rectangle(rect)
    progress('读取原画面', 0, 2)
    if result['media_type'] == 'image' and index == -1:
        import numpy as np
        from PIL import Image, ImageOps
        with Image.open(path) as source:
            if source.width * source.height > 80_000_000:
                raise ValueError('原照片超过 8000 万像素，无法补查。')
            frame = cv2.cvtColor(np.asarray(ImageOps.exif_transpose(source).convert('RGB')), cv2.COLOR_RGB2BGR)
        branches = result.get('results', {'photo': result})
        previous = next(iter(branches.values())).get('face_results', [])
    elif result['media_type'] == 'video' and type(index) is int and index >= 0:
        with _video(path) as (capture, count):
            if index >= count:
                raise ValueError('帧号超出视频范围。')
            frame = read_frame(capture, index)
        previous = next((row['faces'] for row in result['observations'] if row['frame_index'] == index), None)
    else:
        raise ValueError('请选择原照片或有效的视频帧。')
    check_cancel()
    height, width = frame.shape[:2]
    old = face_markers(previous or [], (width, height))
    before_count = sum(rect['x'] <= m['x'] + m['w']/2 <= rect['x']+rect['w']
                       and rect['y'] <= m['y'] + m['h']/2 <= rect['y']+rect['h'] for m in old)
    progress('放大选区并重新定位', 1, 2)
    faces, total, size = _localize(frame, rect, model, check_cancel)
    progress('选区定位完成', 2, 2)
    label = f'原定位 {before_count} 张' if previous is not None else '原检测未采此帧'
    limit = f'，显示 {len(faces)} 张' if total > len(faces) else ''
    return dict(kind='region', rect=rect, frame_index=index, size=[width, height], input_size=list(size),
                faces=faces, detected_faces=total, markers=face_markers(faces, (width, height)),
                before=dict(frames=int(previous is not None), faces=before_count, alerts=None),
                after=dict(frames=1, faces=total, alerts=None),
                summary=f'{label}，选区补查定位 {total} 张{limit}。仅定位，未进行真假分类。')


def _counts(rows):
    return dict(frames=len(rows), faces=sum(len(r['faces']) for r in rows),
                alerts=sum(f['decision'] == 'suspected_manipulation' for r in rows for f in r['faces']))


def _originals(result, first, last, threshold):
    rows = []
    fields = ('face_id', 'bbox', 'detected_bbox', 'landmarks', 'detector_confidence',
              'decision', 'threshold', 'score')
    for row in result['observations']:
        if any(face.get('threshold') != threshold for face in row['faces']):
            raise ValueError('单脸阈值与原检测不一致，请重新检测。')
        if not first <= row['frame_index'] <= last:
            continue
        faces = []
        for face in row['faces']:
            item = {k: deepcopy(face[k]) for k in fields if k in face}
            item['original_track_id'] = face.get('track_id')
            faces.append(item)
        rows.append(dict(frame_index=row['frame_index'], seconds=row['seconds'], added=False,
                         detected_faces=row.get('detected_faces', len(faces)),
                         unanalysed_faces=row.get('unanalysed_faces', 0), faces=faces))
    return rows


def _interval(path, result, start, end, budget, threshold, check_cancel, progress):
    import cv2
    fps = result.get('fps')
    if result.get('media_type') != 'video' or 'observations' not in result:
        raise ValueError('请选择有采样记录的视频。')
    if not fps or not .1 <= fps <= 240:
        raise ValueError('帧率不可用，无法按时间补采，可按帧号查看或框选区域。')
    if not all(type(v) in (float, int) and math.isfinite(v) for v in (start, end)) or not 0 <= start < end:
        raise ValueError('请设置有效区间，结束时间应晚于开始时间。')
    if len(result['observations']) > MAX_ORIGINAL or any(len(r['faces']) > MAX_FACES for r in result['observations']):
        raise ValueError('采样记录超出当前版本支持范围，请重新检测。')
    with _video(path) as (capture, count):
        if not math.isclose(capture.get(cv2.CAP_PROP_FPS), fps, rel_tol=1e-6):
            raise ValueError('当前视频帧率与原记录不一致，请重新检测。')
        if end > count / fps + 1e-6:
            raise ValueError('所选区间超出视频时长。')
        first = math.ceil(start * fps - 1e-7)
        last = min(count-1, math.floor(end * fps + 1e-7))
        if first > last:
            raise ValueError('区间内没有完整的帧时间点，请扩大范围。')
        rows = _originals(result, first, last, threshold)
        before = _counts(rows)
        targets = additional_frames(first, last, (r['frame_index'] for r in rows), budget)
        progress('校验原篡改模型', 0, len(targets))
        check_cancel()
        device = result.get('inference_device') or 'cpu'
        if targets:
            import torch
            from faceguard.inference.core import Predictor, detect_face_crops, score_images
            from faceguard.inference.video_analysis import spatial_tracks
            check_cancel()
            if device.startswith('cuda') and not torch.cuda.is_available():
                raise ValueError('原检测使用的 GPU 不可用，无法按原设置补采。')
            # Predictor validates both installed resources before loading the weights.
            predictor = Predictor(device=device)
            if predictor.model_sha256 != result['model_sha256'] or predictor.state['frame_threshold'] != threshold:
                raise ValueError('补查模型或单脸阈值与原检测不匹配。')
        else:
            # Decode once for oriented frame dimensions. No frames need another score.
            checked_resource('manipulation.pt')
            height, width = read_frame(capture, first).shape[:2]
            for row in rows:
                for face in row['faces']:
                    face['track_id'] = face['original_track_id']
        for step, index in enumerate(targets, 1):
            check_cancel()
            frame = read_frame(capture, index)
            if step > 1 and frame.shape[:2] != (height, width):
                raise ValueError('区间内视频画面尺寸发生变化，请选择尺寸一致的区间。')
            height, width = frame.shape[:2]
            detected, total = detect_face_crops(frame, predictor.detector, max_faces=MAX_FACES)
            del frame
            check_cancel()
            with torch.inference_mode():
                scores = score_images(predictor.model, predictor.head, predictor.transform,
                                      [r['image'] for r in detected], predictor.device) if detected else []
            faces = []
            for record, score in zip(detected, scores, strict=True):
                if not math.isfinite(score):
                    raise ValueError('补采模型返回了无效分数。')
                face = {k: v for k, v in record.items() if k not in ('image', 'quality')}
                face.update(score=float(score), threshold=threshold,
                            decision='suspected_manipulation' if score >= threshold else 'no_manipulation_detected')
                faces.append(face)
            rows.append(dict(frame_index=index, seconds=index/fps, added=True,
                             detected_faces=total, unanalysed_faces=total-len(faces), faces=faces))
            progress('补采并分析人脸', step, len(targets))
    check_cancel()
    rows.sort(key=lambda r: r['frame_index'])
    if targets:
        spatial_tracks(rows, fps)
    for row in rows:
        for face in row['faces']:
            face['attention'] = face['decision'] == 'suspected_manipulation'
        row['markers'] = face_markers(row['faces'], (width, height))
    after = _counts(rows)
    added = len(targets)
    remaining = last-first+1-len(rows)
    coverage = f'仍有 {remaining} 帧未采样。' if remaining else '区间已逐帧覆盖。'
    return dict(kind='interval', start_seconds=start, end_seconds=end, fps=fps, size=[width, height],
                model_sha256=result['model_sha256'], frame_threshold=threshold, inference_device=device,
                budget=budget, added_frames=added, remaining_frames=remaining, observations=rows,
                before=before, after=after,
                summary=f'原采样 {before["frames"]} 帧，新增 {added} 帧。'
                        f'新增帧中分析人脸 {after["faces"]-before["faces"]} 次，触发单脸提示 {after["alerts"]-before["alerts"]} 次。'
                        f'{coverage}原结论不变。')


def recheck(path, result, *, rect=None, frame_index=-1, start_seconds=None, end_seconds=None,
            budget=MAX_ADDED, check_cancel=lambda: None, progress=lambda stage, done, total: None):
    """Return a detached JSON record. Interval endpoints include both nominal frame times."""
    started = time.monotonic()
    path = Path(path)
    check_cancel()
    progress('核对原文件和模型', 0, 0)
    signature = _signature(path)
    if signature != result.get('source_signature'):
        raise ValueError('原文件已变化或缺少检测记录，请重新检测。')
    model, detector_hash, threshold = _resources(result)
    check_cancel()
    if rect is not None:
        if start_seconds is not None or end_seconds is not None:
            raise ValueError('请一次只选择一项补查。')
        record = _region(path, result, rect, frame_index, model, check_cancel, progress)
    else:
        record = _interval(path, result, start_seconds, end_seconds, budget, threshold, check_cancel, progress)
    check_cancel()
    if signature != _signature(path):
        raise ValueError('原文件在补查期间发生变化，请重新检测。')
    record.update(source_signature=signature, yunet_sha256=detector_hash,
                  elapsed_ms=round((time.monotonic()-started)*1000),
                  checked_at_beijing=datetime.now(timezone(timedelta(hours=8))).isoformat())
    record['summary'] += f' 耗时 {record["elapsed_ms"]/1000:.2f} 秒。'
    return record


class RecheckWorker(QThread):
    progress = Signal(str, int, int)
    completed = Signal(object)  # Preserve nanosecond timestamps, including across queued connections.
    failed = Signal(str)
    cancelled = Signal()

    def __init__(self, path, result, *, parent=None, **options):
        super().__init__(parent)
        self.path, self.result, self.options = path, result, options
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def check_cancel(self):
        if self._cancel.is_set() or self.isInterruptionRequested():
            raise InferenceCancelled()

    def run(self):
        try:
            record = recheck(self.path, self.result, check_cancel=self.check_cancel,
                             progress=self.progress.emit, **self.options)
            self.check_cancel()
            self.completed.emit(record)
        except InferenceCancelled:
            self.cancelled.emit()
        except ImportError as exc:
            self.failed.emit(f'补查依赖不可用，请检查 OpenCV、Pillow 和推理环境。{exc}')
        except (OSError, KeyError) as exc:
            self.failed.emit(f'无法读取原文件、检测记录或模型，请检查后重试。{exc}')
        except Exception as exc:
            self.failed.emit(f'补查未完成。{exc}')
