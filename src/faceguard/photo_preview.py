"""Debounced photo localization. Only geometry and quality hints leave the thread."""
from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal, Slot

from faceguard.model_registry import checked_resource


def _locate(path, cancelled):
    # Keep preview optional on machines with only the Qt dependencies installed.
    import cv2
    import numpy as np
    from PIL import Image, ImageOps
    from faceguard.inference.media_faces import create_face_detector, detect_face_crops

    if cancelled():
        return None
    model = checked_resource('yunet.onnx')
    detector = create_face_detector(model)
    with Image.open(path) as original:
        image = ImageOps.exif_transpose(original).convert('RGB')
    if cancelled():
        return None
    size = image.size
    frame = cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)
    image.close()
    if cancelled():
        return None
    records, total = detect_face_crops(frame, detector, max_faces=32)
    faces = [{key: row[key] for key in ('face_id', 'detected_bbox', 'landmarks', 'quality')}
             for row in records]
    status = f'已定位 {len(faces)} 张人脸' if faces else '未找到人脸'
    if total > len(faces):
        status = f'已定位 {total} 张，显示 {len(faces)} 张'
    return faces, size, status


class _PreviewWorker(QThread):
    def __init__(self, path, revision, parent):
        super().__init__(parent)
        self.path = path
        self.revision = revision
        self.result = None

    def run(self):
        try:
            self.result = _locate(self.path, self.isInterruptionRequested)
        except Exception:
            # A preview failure must never prevent running the full detector.
            self.result = [], (0, 0), '预览不可用'


class PhotoPreview(QObject):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.faces, self.size, self.status = [], (0, 0), ''
        self._worker = self._pending = None
        self._revision = 0
        self._closed = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._launch)

    def _invalidate(self):
        self._timer.stop()
        self._pending = None
        self._revision += 1
        if self._worker is not None:
            self._worker.requestInterruption()
        self.faces, self.size, self.status = [], (0, 0), ''

    def start(self, path):
        if self._closed:
            return
        self._invalidate()
        self._pending = path
        self.status = '正在定位人脸'
        self._timer.start()
        self.changed.emit()

    def clear(self):
        self._invalidate()
        self.changed.emit()

    @Slot()
    def _launch(self):
        if self._pending is None or self._worker is not None or self._timer.isActive():
            return
        self._worker = _PreviewWorker(self._pending, self._revision, self)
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
        if worker.revision == self._revision and worker.result is not None:
            self.faces, self.size, self.status = worker.result
            self.changed.emit()
        # The debounce timer may have elapsed while a previous photo was decoding.
        self._launch()

    def shutdown(self):
        self._closed = True
        self._invalidate()
        if self._worker is not None:
            self._worker.wait()
            self._worker.deleteLater()
            self._worker = None
