"""Transient, signature-checked case images. No original paths are exposed to QML."""
import base64
from io import BytesIO
from math import isfinite
from pathlib import Path
from stat import S_ISREG

from PySide6.QtCore import QObject, Property, QThread, QTimer, Qt, QUrl, Signal, Slot

from .video_decode import frame_count, read_frame, sparse_capture


_LIMIT = (1280, 900)
_CHANGED = '原件已移动或版本不符，请在历史记录中核对。'


def _matches(path, signature):
    try:
        info = path.stat()
        return S_ISREG(info.st_mode) and (info.st_size, info.st_mtime_ns) == signature
    except (OSError, ValueError):
        return False


def _box(values, manual, size):
    """Manual boxes are relative. Detector boxes are oriented pixel xywh, not crop corners."""
    if len(values) != 4 or any(type(v) not in (int, float) or not isfinite(v) for v in values):
        return {}
    x, y, w, h = values
    if manual:
        if not (0 <= x < x+w <= 1.000001 and 0 <= y < y+h <= 1.000001):
            return {}
        return dict(x=x, y=y, w=min(1-x, w), h=min(1-y, h))
    width, height = size
    left, top = max(x, 0), max(y, 0)
    right, bottom = min(x+w, width), min(y+h, height)
    if right <= left or bottom <= top:
        return {}
    return dict(x=left/width, y=top/height, w=(right-left)/width, h=(bottom-top)/height)


def _read(path, frame, cancelled):
    from PIL import Image, ImageOps
    if frame is None:
        with Image.open(path) as source:
            return ImageOps.exif_transpose(source).convert('RGB')
    import cv2
    capture = sparse_capture(path)
    try:
        if cancelled():
            return None
        if frame >= frame_count(capture):
            raise ValueError('Frame outside media')
        raw = read_frame(capture, frame)
    finally:
        capture.release()
    return None if cancelled() else Image.fromarray(cv2.cvtColor(raw, cv2.COLOR_BGR2RGB))


def _encoded(image):
    from PIL import Image
    image.thumbnail(_LIMIT)
    # Rebuild from pixels only. The source can contain GPS, text and proprietary EXIF.
    clean = Image.frombytes('RGB', image.size, image.tobytes())
    stream = BytesIO()
    clean.save(stream, format='PNG', compress_level=1)
    return QUrl.fromEncoded(b'data:image/png;base64,' + base64.b64encode(stream.getbuffer()))


class _Worker(QThread):
    def __init__(self, parent, revision, path, signature, frame, coords, manual):
        super().__init__(parent)
        self.revision = revision
        self.path, self.signature, self.frame = path, signature, frame
        self.coords, self.manual = coords, manual
        self.url, self.box, self.hint = QUrl(), {}, ''

    def run(self):
        try:
            if not _matches(self.path, self.signature):
                self.hint = _CHANGED
                return
            image = _read(self.path, self.frame, self.isInterruptionRequested)
            if image is None or self.isInterruptionRequested():
                return
            size = image.size
            url = _encoded(image)
            if self.isInterruptionRequested():
                return
            if not _matches(self.path, self.signature):
                self.hint = _CHANGED
                return
            self.box = _box(self.coords, self.manual, size)
            self.url = url
            label = '原图' if self.frame is None else f'视频帧 {self.frame}'
            self.hint = f'{label} · {size[0]} × {size[1]}'
        except ImportError:
            self.hint = '缺少本机图片或视频解码组件。'
        except Exception:
            self.hint = ('原图无法读取，请检查文件格式。' if self.frame is None
                         else f'无法准确读取视频帧 {self.frame}，请检查原片。')


class CasePreview(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._worker = self._pending = None
        self._revision = 0
        self._closed = False
        self._url, self._hint, self._box = QUrl(), '', {}
        self._manual = self._loading = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._launch)

    url = Property(QUrl, lambda s: s._url, notify=changed)
    hint = Property(str, lambda s: s._hint, notify=changed)
    loading = Property(bool, lambda s: s._loading, notify=changed)
    box = Property('QVariantMap', lambda s: s._box, notify=changed)
    manual = Property(bool, lambda s: s._manual, notify=changed)

    def _invalidate(self):
        self._revision += 1
        self._timer.stop()
        self._pending = None
        if self._worker is not None:
            self._worker.requestInterruption()
        self._url, self._box = QUrl(), {}
        self._manual = self._loading = False

    @Slot()
    @Slot(str)
    def clear(self, hint=''):
        self._invalidate()
        self._hint = hint
        self.changed.emit()

    def show(self, path, signature, note, kind):
        if self._closed:
            return
        if not isinstance(path, (str, Path)) or not Path(path).is_absolute() or str(path).startswith(('\\', '//')):
            return self.clear('仅支持本机原件。')
        if not isinstance(signature, dict) or any(type(signature.get(k)) is not int for k in ('size', 'mtime_ns')):
            return self.clear('缺少原件版本记录，无法安全预览。')
        if kind not in ('image', 'video') or not isinstance(note, dict):
            return self.clear('缺少有效的复核记录。')
        frame = note.get('frame') if kind == 'video' else None
        if kind == 'video' and (type(frame) is not int or frame < 0):
            return self.clear('这条意见未记录有效帧号，无法定位原视频。')
        rect = note.get('rect')
        manual = bool(rect)
        if manual:
            coords = [rect.get(k) for k in ('x', 'y', 'w', 'h')] if isinstance(rect, dict) else None
        else:
            coords = note.get('detected_bbox')
        values = tuple(coords) if isinstance(coords, (list, tuple)) and len(coords) == 4 else ()
        self._invalidate()
        self._pending = (Path(path), (signature['size'], signature['mtime_ns']), frame, values, manual)
        self._loading, self._hint = True, '正在读取原片…'
        self._timer.start()
        self.changed.emit()

    @Slot()
    def _launch(self):
        if self._closed or self._worker is not None or not self._pending or self._timer.isActive():
            return
        self._worker = _Worker(self, self._revision, *self._pending)
        self._pending = None
        self._worker.finished.connect(self._finished, Qt.ConnectionType.QueuedConnection)
        self._worker.start()

    @Slot()
    def _finished(self):
        worker = self._worker
        if worker is None:
            return
        self._worker = None
        if not self._closed and worker.revision == self._revision:
            self._url, self._hint, self._box = worker.url, worker.hint, worker.box
            self._manual = worker.manual and bool(worker.box)
            self._loading = False
            self.changed.emit()
        worker.deleteLater()
        self._launch()

    def shutdown(self):
        self._closed = True
        self.clear()
        if self._worker is not None:
            self._worker.wait()
            self._worker.deleteLater()
            self._worker = None
