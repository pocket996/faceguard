"""Local YuNet geometry from a VideoOutput sink. Never save camera pixels."""
import threading
import time

from PySide6.QtCore import QObject, Property, QThread, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QImage, QTransform
from PySide6.QtMultimedia import QVideoFrame, QVideoSink

from faceguard.detection import face_markers
from faceguard.model_registry import checked_resource


def _display_image(frame):
    # Qt 6.8 toImage handles surface rotation, scan direction and surface mirror.
    # VideoOutput also applies the frame's display rotation, then its mirror.
    image = frame.toImage()
    if image.isNull():
        return image
    fmt = frame.surfaceFormat()
    viewport = fmt.viewport()
    if viewport.isValid() and viewport.size() != frame.size():
        transform = QTransform().rotate(fmt.rotation().value)
        viewport = QImage.trueMatrix(transform, frame.width(), frame.height()).mapRect(viewport)
        if fmt.isMirrored():
            viewport.moveLeft(image.width() - viewport.x() - viewport.width())
        image = image.copy(viewport)
    if frame.rotation().value:
        image = image.transformed(QTransform().rotate(frame.rotation().value))
    return image.mirrored(True, False) if frame.mirrored() else image


def _locate(frame, detector):
    import numpy as np
    from faceguard.inference.media_faces import detect_face_crops

    image = _display_image(frame).convertToFormat(QImage.Format.Format_BGR888)
    if image.isNull():
        raise ValueError('Invalid video frame')
    # BGR scan lines can have padding when width is not a multiple of four.
    pixels = np.ndarray((image.height(), image.width(), 3), dtype=np.uint8,
                        buffer=image.constBits(), strides=(image.bytesPerLine(), 3, 1))
    records, total = detect_face_crops(pixels, detector, max_faces=32)
    markers = face_markers(records, (image.width(), image.height()))
    status = f'已定位 {len(markers)} 张人脸' if markers else '未找到人脸'
    if total > len(markers):
        status = f'已定位 {total} 张，显示 {len(markers)} 张'
    for marker in markers:
        hint = records[marker['detail']].get('quality', {}).get('summary')
        if hint:
            status += f' · {hint}'
            break
    return markers, status


class _Locator(QObject):
    completed = Signal(int, object, str)
    failed = Signal(int, str)

    def __init__(self):
        super().__init__()
        self._detector = None

    @Slot(int, QVideoFrame)
    def locate(self, session, frame):
        failure = '人脸定位模型不可用，请检查本机模型文件'
        try:
            if self._detector is None:
                from faceguard.inference.media_faces import create_face_detector
                model = checked_resource('yunet.onnx')
                self._detector = create_face_detector(model)
            if not self.thread().isInterruptionRequested():
                failure = '无法处理当前画面，请检查视频来源或格式'
                self.completed.emit(session, *_locate(frame, self._detector))
        except ImportError:
            self.failed.emit(session, '定位组件不可用，请检查本机依赖')
        except Exception:
            self.failed.emit(session, failure)


class LiveFaces(QObject):
    """Observe an explicitly attached sink. The caller owns camera start/stop."""
    markersChanged = Signal()
    statusChanged = Signal()
    activeChanged = Signal()
    unavailable = Signal(str)
    _submit = Signal(int, QVideoFrame)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sink = self._display = self._thread = self._worker = None
        self._frame = QVideoFrame()
        self._connections = []
        self._markers, self._status = [], ''
        self._closed = self._busy = False
        self._session = 0
        self._timer = QTimer(self)
        self._timer.setInterval(50)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._sample)

    @Property('QVariantList', notify=markersChanged)
    def markers(self):
        return self._markers

    @Property(str, notify=statusChanged)
    def status(self):
        return self._status

    @Property(bool, notify=activeChanged)
    def active(self):
        return self._sink is not None

    def _update(self, markers, status):
        if markers != self._markers:
            self._markers = markers
            self.markersChanged.emit()
        if status != self._status:
            self._status = status
            self.statusChanged.emit()

    @Slot(QObject)
    @Slot(QObject, QObject)
    def attach(self, sink, display_sink=None):
        """Optionally feed the exact analyzed frame to a second VideoOutput."""
        if self._closed or (self._sink is sink and self._display is display_sink):
            return
        self.detach()
        if not isinstance(sink, QVideoSink) or (display_sink is not None and
                (display_sink is sink or not isinstance(display_sink, QVideoSink))):
            self._update([], '无法读取画面')
            self.unavailable.emit(self._status)
            return
        self._sink, self._display = sink, display_sink
        # Producers may emit on a camera thread. Set one flag there instead of
        # queueing every frame (and its underlying buffer) on the GUI thread.
        self._fresh = threading.Event()
        self._connections = [
            sink.videoFrameChanged.connect(self._fresh.set, Qt.ConnectionType.DirectConnection),
            sink.destroyed.connect(self.detach),
        ]
        if self._display is not None:
            self._connections.append(self._display.destroyed.connect(self._display_destroyed))
        self._last_sample = time.monotonic()
        self._timer.start()
        self._clear('等待画面')
        self.activeChanged.emit()

    @Slot()
    def _display_destroyed(self):
        self._display = None
        self.detach()

    def _clear(self, status):
        self._frame = QVideoFrame()
        if self._display is not None and self._display.videoFrame().isValid():
            self._display.setVideoFrame(QVideoFrame())
        self._update([], status)

    @Slot()
    def _sample(self):
        if self._sink is None:
            return
        if self._busy or not self._fresh.is_set():
            if time.monotonic() - self._last_sample > 1:
                self._clear('等待画面')
            return
        self._fresh.clear()
        frame = self._sink.videoFrame()
        if not frame.isValid():
            self._clear('等待画面')
            return
        if self._thread is None:
            self._thread = QThread(self)
            self._worker = _Locator()
            self._worker.moveToThread(self._thread)
            self._submit.connect(self._worker.locate)
            self._worker.completed.connect(self._publish)
            self._worker.failed.connect(self._failed)
            self._thread.finished.connect(self._worker.deleteLater)
            self._thread.finished.connect(self._released)
            self._thread.start()
            self._update([], '正在定位人脸')
        self._busy = True
        self._last_sample = time.monotonic()
        if self._display is not None:
            self._frame = frame
        self._submit.emit(self._session, frame)

    @Slot(int, object, str)
    def _publish(self, session, markers, status):
        if session != self._session:
            return
        self._busy = False
        if time.monotonic() - self._last_sample > 1 or not self._sink.videoFrame().isValid():
            self._clear('等待画面')
        else:
            if self._display is not None:
                self._display.setVideoFrame(self._frame)
                self._frame = QVideoFrame()
            self._update(markers, status)

    @Slot(int, str)
    def _failed(self, session, message):
        if session == self._session:
            self._timer.stop()
            self._busy = False
            self._clear(message)
            self.unavailable.emit(message)

    @Slot()
    def detach(self):
        self._timer.stop()
        self._session += 1
        for connection in self._connections:
            QObject.disconnect(connection)
        self._connections.clear()
        if self._thread is not None:
            # An immediate reattach waits for this worker to finish, without
            # blocking the UI or sharing a detector between threads.
            self._busy = True
            self._thread.requestInterruption()
            self._thread.quit()
        was_active = self.active
        self._sink = None
        self._clear('')
        self._display = None
        if was_active:
            self.activeChanged.emit()

    @Slot()
    def _released(self):
        if self._thread is not None:
            # finished precedes deferred QObject and TLS cleanup on the worker.
            # Keep the UI responsive until that cleanup has really completed.
            if not self._thread.wait(0):
                QTimer.singleShot(10, self._released)
                return
            self._thread.deleteLater()
            self._thread = self._worker = None
            self._busy = False

    @Slot()
    def shutdown(self):
        self._closed = True
        self.detach()
        if self._thread is not None:
            self._thread.wait()
        self._released()
