"""Local, advisory input checks. No classifiers, persistence or score changes."""
import math
from pathlib import Path

from PySide6.QtCore import QObject, Property, QThread, QTimer, Qt, Signal, Slot

from faceguard.model_registry import checked_resource


def _item(label, value, hint, level='ok'):
    return dict(label=label, value=value, hint=hint, level=level)


def _failure(message, hint='请确认文件完整，或换用另一份本地原片。'):
    return message, [_item('素材预检', message, hint, 'error')], 'error'


def _off_center(face):
    """A screening cue only. Project the nose onto the eye line to allow roll."""
    points = face.get('landmarks') or ()
    if len(points) != 5:
        return False
    (x, y), (u, v), (a, b) = points[:3]
    span = (u-x)**2 + (v-y)**2
    if span < 12**2:
        return False
    ratio = ((a-x)*(u-x) + (b-y)*(v-y)) / span
    return abs(ratio - .5) > .32


def _describe(samples, coverage, *, video=False, incomplete=False):
    """Describe the inspected boxes, never equating video detections with people."""
    faces = [(where, face) for frame in samples for where, face in frame]
    prefix = f'抽查 {len(samples)} 帧 · ' if video else ''
    if not faces:
        missing = '未定位到人脸'
        hint = '仅检查抽样画面，可在检测后复核其他时段。' if video else '请检查脸部是否太小或被挡住，也可继续检测。'
        return prefix + missing, [_item('人脸定位', missing, hint, 'warn')], 'warn'

    details, warnings = [], []
    if incomplete:
        warnings.append('仅检查部分画面' if video else '仅检查部分人脸')
    details.append(_item('人脸定位', coverage, (
        '仅检查能读取的抽样画面，其他时段仍需复核。' if video else
        '仅检查预览中标出的人脸，可放大核对是否有遗漏。'),
        'warn' if incomplete else 'ok'))

    def check(label, value, hint, warning='', where='', available=True):
        if warning:
            warnings.append(warning)
        details.append(_item(label, value, (where + '，' if where else '') + hint,
                             'warn' if warning else 'ok' if available else 'idle'))

    # Keep the preview's face-quality policy authoritative, including its
    # suppression of redundant low-detail hints on small or dark faces.
    qualities = [(where, face.get('quality') or {}) for where, face in faces]

    def first_issue(term):
        return next((where for where, q in qualities
                     if any(term in message for message in q.get('issues', ()))), None)

    sizes = [(q['metrics']['short_side_px'], where) for where, q in qualities
             if q.get('metrics', {}).get('short_side_px', 0) > 0]
    if not sizes:
        return _failure('缺少人脸画质信息', '请重新打开原片，检查人脸大小和画质。')
    side, where = min(sizes)
    small = first_issue('偏小') is not None
    check('人脸大小', f'最小短边 {int(side)} 像素',
          '建议选用更近或分辨率更高的原片。' if small else '按原画面中的人脸框短边估算。',
          '人脸偏小' if small else '', where if small else '')

    dark, bright = first_issue('偏暗'), first_issue('过亮')
    if dark is not None and bright is not None:
        check('面部光线', '明暗不均', '建议选用曝光更均匀的画面。', '面部明暗不均')
    elif dark is not None:
        check('面部光线', '偏暗', '建议选用面部受光充足的画面。', '人脸偏暗', dark)
    elif bright is not None:
        check('面部光线', '过亮', '建议避开强光，保留面部细节。', '人脸过亮', bright)
    elif any('dark_fraction' in q.get('metrics', {}) for _, q in qualities):
        check('面部光线', '未见明显异常', '按人脸区域的明暗分布检查。')

    soft = first_issue('细节偏少')
    if soft is not None:
        check('局部细节', '细节偏少', '可换用对焦清楚、未经反复压缩的原片。', '人脸细节偏少', soft)
    elif any(q.get('metrics', {}).get('short_side_px', 0) >= 64
             and 'laplacian_variance_96' in q['metrics']
             and not any('偏暗' in s or '过亮' in s for s in q.get('issues', ()))
             for _, q in qualities):
        check('局部细节', '未见明显不足', '只检查大小和曝光适合判断的脸部区域。')
    else:
        check('局部细节', '暂难判断', '请选用更清楚、曝光适中的人脸画面。', available=False)

    edge = first_issue('边缘')
    turned = next((where for where, face in faces if _off_center(face)), None)
    if edge is not None:
        check('面部构图', '靠近边缘', '请确认脸部完整，尽量选用有留白的原片。', '人脸靠近边缘', edge)
    if turned is not None:
        check('面部角度', '可能侧转', '鼻尖偏向双眼一侧，可对照更正面的画面。', '人脸可能侧转', turned)
    summary = warnings[0] if warnings else '未见明显画质问题'
    return prefix + summary, details, 'warn' if warnings else 'ok'


def _photo(faces, size, status):
    if not size or min(size) <= 0:
        return _failure('照片预检不可用', '请检查原片与本机人脸定位组件。')
    boxes = [(f"#{face.get('face_id', i)}" if len(faces) > 1 else '', face)
             for i, face in enumerate(faces, 1)]
    if status == '历史检测' and boxes:
        status = f'记录中有 {len(boxes)} 张人脸'
    return _describe([boxes], status, incomplete='显示' in status)


def _video(path, cancelled):
    import cv2
    from faceguard.inference.media_faces import create_face_detector, detect_face_crops

    try:
        model = checked_resource('yunet.onnx')
        detector = create_face_detector(model)
    except Exception:
        return _failure('人脸定位不可用', '请检查本机人脸定位模型和 OpenCV 组件。')
    if cancelled():
        return None
    capture = cv2.VideoCapture(str(path))
    samples = []
    try:
        if not capture.isOpened():
            return _failure('无法打开视频')
        raw_count = capture.get(cv2.CAP_PROP_FRAME_COUNT)
        count = int(raw_count) if math.isfinite(raw_count) and raw_count >= 1 else 0
        indices = sorted({0, count // 2, int(count * .85)})
        incomplete = not count
        for index in indices:
            if cancelled():
                return None
            if index and not capture.set(cv2.CAP_PROP_POS_FRAMES, index):
                continue
            if cancelled():
                return None
            ok, frame = capture.read()
            if not ok or frame is None:
                continue
            if cancelled():
                return None
            faces, total = detect_face_crops(frame, detector, max_faces=32)
            incomplete |= total > len(faces)
            samples.append([(f'第 {index + 1} 帧', dict(quality=f['quality'], landmarks=f['landmarks']))
                            for f in faces])
            del faces, frame
    finally:
        capture.release()
    if not samples:
        return _failure('无法读取视频画面')
    count_with_faces = sum(bool(frame) for frame in samples)
    return _describe(samples, f'{count_with_faces}/{len(samples)} 帧有人脸', video=True,
                     incomplete=incomplete or len(samples) < len(indices))


def _inspect(path, cancelled):
    if not path.is_file():
        return _failure('无法读取素材')
    before = path.stat()
    if path.suffix.lower() in ('.mp4', '.mov', '.avi', '.mkv', '.webm', '.m4v', '.wmv'):
        result = _video(path, cancelled)
    else:
        # Standalone clients may not have a PhotoPreview. The workbench
        # passes its existing observations to from_photo() instead.
        from faceguard.photo_preview import _locate
        preview = _locate(path, cancelled)
        result = _photo(*preview) if preview else None
    if cancelled():
        return None
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        return _failure('原片已变化', '请重新选择素材后再检查。')
    return result


class _Probe(QThread):
    def __init__(self, parent, revision, path):
        super().__init__(parent)
        self.revision, self.path, self.result = revision, path, None

    def run(self):
        try:
            self.result = _inspect(self.path, self.isInterruptionRequested)
        except ImportError:
            self.result = _failure('预检组件不可用', '请检查本机预检依赖。')
        except Exception:
            self.result = _failure('素材预检不可用')


class PreflightSession(QObject):
    """At most one running job and one replaceable pending file per workbench."""
    changed = Signal()
    busy = Property(bool, lambda self: self._busy, notify=changed)
    summary = Property(str, lambda self: self._summary, notify=changed)
    details = Property('QVariantList', lambda self: self._details, notify=changed)
    level = Property(str, lambda self: self._level, notify=changed)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._closed = self._busy = False
        self._summary, self._details, self._level = '', [], 'idle'
        self._worker = self._pending = None
        self._revision = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(130)
        self._timer.timeout.connect(self._start)

    def _publish(self, summary='', details=None, level='idle', busy=False):
        self._summary, self._details, self._level, self._busy = summary, details or [], level, busy
        self.changed.emit()

    def _invalidate(self):
        self._revision += 1
        self._timer.stop()
        self._pending = None
        if self._worker is not None:
            self._worker.requestInterruption()

    def from_photo(self, faces, size, status):
        if self._closed:
            return
        self._invalidate()
        if not status or status == '正在定位人脸':
            self._publish()
        else:
            self._publish(*_photo(faces, size, status))

    @Slot(str)
    def inspect(self, path):
        if self._closed:
            return
        self._invalidate()
        self._pending = Path(path)
        self._timer.start()
        self._publish('正在检查画面', busy=True)

    @Slot()
    def _start(self):
        if self._pending is None or self._worker is not None or self._timer.isActive():
            return
        self._worker = _Probe(self, self._revision, self._pending)
        self._pending = None
        self._worker.finished.connect(self._finished, Qt.ConnectionType.QueuedConnection)
        self._worker.start()

    @Slot()
    def _finished(self):
        worker = self._worker
        if worker is None:
            return
        self._worker = None
        worker.deleteLater()
        if worker.revision == self._revision:
            self._publish(*(worker.result or _failure('素材预检不可用')))
        self._start()

    @Slot()
    def clear(self):
        self._invalidate()
        self._publish()

    @Slot()
    def shutdown(self):
        self._closed = True
        self.clear()
        if self._worker is not None:
            self._worker.wait()
            self._worker.deleteLater()
            self._worker = None
