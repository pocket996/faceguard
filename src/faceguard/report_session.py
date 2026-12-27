"""Local, opt-in report illustrations, background rendering and paged PDF preview."""
from contextlib import contextmanager
from math import ceil, floor, isfinite
from pathlib import Path

from PySide6.QtCore import QObject, Property, QThread, QUrl, QSize, Slot, Signal, QBuffer, QIODevice
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QFileDialog

from .report_model import build_document, build_evidence, edition


@contextmanager
def _reader(path, video):
    from PIL import Image, ImageOps
    if not video:
        with Image.open(path) as src:
            image = ImageOps.exif_transpose(src).convert('RGB')
            yield lambda index: image
        return
    import cv2
    capture = cv2.VideoCapture(str(path))
    try:
        def frame(index):
            if index < 0 or not capture.set(cv2.CAP_PROP_POS_FRAMES, index):
                raise ValueError('无法定位选中的采样帧。')
            ok, raw = capture.read()
            pos = capture.get(cv2.CAP_PROP_POS_FRAMES) - 1
            if not ok or not isfinite(pos) or abs(pos-index) > .5:
                raise ValueError('未能准确读取原视频帧，请关闭配图后重试。')
            return Image.fromarray(cv2.cvtColor(raw, cv2.COLOR_BGR2RGB))
        yield frame
    finally:
        capture.release()


def _illustration(image, target, protect):
    from PIL import Image, ImageDraw
    w, h = image.size
    rect = target.get('rect')
    box = (rect['x']*w, rect['y']*h, rect['w']*w, rect['h']*h) if rect else target['bbox']

    def bounds(b):
        x, y, width, height = b
        return max(0, floor(x)), max(0, floor(y)), min(w, ceil(x+width)), min(h, ceil(y+height))

    left, top, right, bottom = bounds(box)
    if right <= left or bottom <= top:
        raise ValueError('选区与原画面不符，无法生成配图。')
    if protect:
        # Information outside the selected box is never embedded in the PDF.
        visible = image.crop((left, top, right, bottom))
        draw = ImageDraw.Draw(visible)
        for other in target['others']:
            x0, y0, x1, y1 = bounds(other)
            if x1 > x0 and y1 > y0:
                draw.rectangle((x0-left, y0-top, x1-left, y1-top), fill='#263e37')
    else:
        visible = image.copy()
        draw = ImageDraw.Draw(visible)
        stroke = max(2, round(max(w, h) / 300))
        draw.rectangle((left, top, right-1, bottom-1), outline='#224738', width=stroke*2)
        draw.rectangle((left, top, right-1, bottom-1), outline='#ffe0a0', width=stroke)
    visible.thumbnail((1100, 850), Image.Resampling.LANCZOS)
    # Copy raw pixels only, excluding filename, EXIF, GPS and embedded thumbnails.
    return QImage(visible.tobytes(), visible.width, visible.height, visible.width*3,
                  QImage.Format.Format_RGB888).copy()


def render_images(path, signature, targets, protect=True):
    if not targets:
        return {}

    def verify():
        stat = Path(path).stat()
        if signature != dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns):
            raise ValueError('原文件已变化，取消附图。请重新检测或改用纯文字。')

    verify()
    images = {}
    with _reader(path, next(iter(targets.values()))['frame'] >= 0) as read:
        for code, target in targets.items():
            images[code] = _illustration(read(target['frame']), target, protect)
    verify()
    return images


def _same_file(path, signature):
    try:
        stat = Path(path).stat()
    except OSError:
        return False
    return signature == dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns)


class _EvidenceFrame(QThread):
    """One original frame, kept in memory and never added to report attachments."""
    def __init__(self, ticket, frame, source, signature):
        super().__init__()
        self.ticket, self.frame = ticket, frame
        self.source, self.signature = source, signature
        self.url, self.size = QUrl(), (0, 0)

    def run(self):
        try:
            if not _same_file(self.source, self.signature):
                return
            with _reader(self.source, self.frame >= 0) as read:
                image = read(self.frame)
                self.size = image.size
                image.thumbnail((1600, 1150))
                # Strip metadata and any embedded preview before handing the pixels to QML.
                preview = QImage(image.tobytes(), image.width, image.height, image.width * 3,
                                 QImage.Format.Format_RGB888).copy()
                buffer = QBuffer()
                buffer.open(QIODevice.WriteOnly)
                if preview.save(buffer, 'PNG') and _same_file(self.source, self.signature):
                    self.url = QUrl.fromEncoded(b'data:image/png;base64,' + bytes(buffer.data().toBase64()))
        except Exception:
            # The report remains readable when the file has moved or a codec is unavailable.
            self.url = QUrl()


class _Export(QThread):
    failed = Signal(str)
    completed = Signal(object)

    def __init__(self, output, doc, source, signature, targets, protect):
        super().__init__()
        self.args = output, doc, source, signature, targets, protect

    def run(self):
        try:
            from .report_export import export_document, preview_bytes
            output, doc, source, signature, targets, protect = self.args
            images = render_images(source, signature, targets, protect)
            if output is None:
                self.completed.emit(preview_bytes(doc, images))
            else:
                export_document(output, doc, images)
                self.completed.emit(str(output))
        except Exception as exc:
            self.failed.emit('生成报告失败。' + str(exc))


class ReportSession(QObject):
    contentChanged = Signal()
    evidenceChanged = Signal()
    frameChanged = Signal()
    changed = Signal()
    previewReady = Signal()

    def __init__(self, controller):
        super().__init__(controller)
        self.app = controller
        self._doc = self._targets = {}
        self._worker = None
        self._data = QBuffer(self)
        self._closed = False
        self._pdf = None
        self._page = 0
        self._url = QUrl()
        self._message, self._error = '', False
        self._source, self._signature = '', {}
        self._points, self._index, self._detail = [], -1, -1
        self._frame_worker, self._requested, self._ticket = None, None, 0
        self._frame_url, self._frame_hint, self._dimensions = QUrl(), '', (0, 0)

    document = Property('QVariantMap', lambda s: s._doc, notify=contentChanged)
    busy = Property(bool, lambda s: s._worker is not None, notify=changed)
    message = Property(str, lambda s: s._message, notify=changed)
    error = Property(bool, lambda s: s._error, notify=changed)
    pageCount = Property(int, lambda s: s._pdf.pageCount() if s._pdf is not None else 0, notify=changed)
    page = Property(int, lambda s: s._page, notify=changed)
    pageUrl = Property(QUrl, lambda s: s._url, notify=changed)
    evidenceIndex = Property(int, lambda s: s._index, notify=evidenceChanged)
    evidenceDetail = Property(int, lambda s: s._detail, notify=evidenceChanged)
    evidence = Property('QVariantMap', lambda s: s._points[s._index] if s._index >= 0 else {},
                        notify=evidenceChanged)
    frameUrl = Property(QUrl, lambda s: s._frame_url, notify=frameChanged)
    frameHint = Property(str, lambda s: s._frame_hint, notify=frameChanged)

    @Property('QVariantList', notify=contentChanged)
    def evidencePoints(self):
        return [{key: p[key] for key in ('code', 'frame', 'members', 'tone', 'title', 'label', 'link')}
                for p in self._points]

    @Property('QVariantList', notify=evidenceChanged)
    def evidenceMarkers(self):
        w, h = self._dimensions
        if self._index < 0 or not w or not h or self._frame_url.isEmpty():
            return []
        markers = []
        for i, point in enumerate(self._points):
            if not point['box'] or point['frame'] != self._points[self._index]['frame']:
                continue
            x, y, width, height = point['box']
            x0, y0, x1, y1 = max(0, x), max(0, y), min(w, x + width), min(h, y + height)
            if x1 > x0 and y1 > y0:
                markers.append(dict(x=x0/w, y=y0/h, w=(x1-x0)/w, h=(y1-y0)/h,
                                    number=point['number'], detail=i, selected=self._index == i,
                                    attention=point['tone'] == 'alert', points=[]))
        return markers

    def _clear_frame(self, hint=''):
        self._ticket += 1
        self._requested = None
        self._frame_url, self._dimensions, self._frame_hint = QUrl(), (0, 0), hint
        self.frameChanged.emit()

    @Slot()
    def closeEvidence(self):
        self._index, self._detail = -1, -1
        self._clear_frame()
        self.evidenceChanged.emit()

    @Slot(int, int, result=bool)
    def selectEvidence(self, index, detail):
        if self._closed or not 0 <= index < len(self._points):
            return False
        point = self._points[index]
        if detail != -1 and detail not in point['members']:
            return False
        same = self._index >= 0 and self._points[self._index]['frame'] == point['frame']
        self._index, self._detail = index, point['detail'] if detail == -1 else detail
        if not point['available']:
            self._clear_frame('这条记录没有可定位的原帧。')
        elif not _same_file(self._source, self._signature):
            self._clear_frame('原件已变化或缺少版本记录。请重新导入后检测。')
        elif not same or self._frame_url.isEmpty() and self._requested is None:
            self._clear_frame('正在读取原画面…')
            self._requested = point['frame']
            self._start_frame()
        self.evidenceChanged.emit()
        return True

    def _start_frame(self):
        if self._frame_worker or self._requested is None or self._closed:
            return
        self._frame_worker = _EvidenceFrame(self._ticket, self._requested, self._source, self._signature)
        self._frame_worker.finished.connect(self._finish_frame)
        self._frame_worker.start()

    @Slot()
    def _finish_frame(self):
        worker, self._frame_worker = self._frame_worker, None
        worker.deleteLater()
        if self._closed:
            return
        if worker.ticket == self._ticket:
            self._requested = None
            if worker.url.isEmpty() or not _same_file(self._source, self._signature):
                self._clear_frame('无法读取对应画面。请确认原件可用且版本一致。')
            else:
                self._frame_url, self._dimensions, self._frame_hint = worker.url, worker.size, ''
                self.frameChanged.emit()
            self.evidenceChanged.emit()
        self._start_frame()

    def _tell(self, message, error=False):
        self._message, self._error = message, error
        self.changed.emit()
        return not error

    @Slot(result=bool)
    def prepare(self):
        if self._closed or self.busy or self.app.busy or not self.app.hasResult:
            return False
        self.closePreview()
        self.closeEvidence()
        try:
            doc, targets = build_document(self.app._result, self.app._batch_id, self.app.review.report_notes)
            points = build_evidence(self.app._result, doc)
        except (KeyError, TypeError, IndexError, ValueError) as exc:
            self.app.showError('这条旧记录缺少生成报告的必要字段。' + str(exc))
            return False
        self._doc, self._targets, self._points = doc, targets, points
        self._source = self.app.previewUrl.toLocalFile()
        self._signature = self.app._result.get('source_signature')
        self.contentChanged.emit()
        return self._tell('')

    @Slot('QVariantMap', bool, result=bool)
    def generate(self, options, preview):
        if self.busy or not self._doc:
            return False
        fmt = options.get('format', 'pdf')
        if fmt not in ('pdf', 'txt') or preview and fmt != 'pdf':
            return self._tell('请选择 PDF 或 TXT。', True)
        try:
            selected = options.get('pictures', []) if fmt == 'pdf' else []
            protect = options.get('protect') is not False
            doc = edition(self._doc, options.get('alias', ''), bool(options.get('includeNotes')), selected, protect)
            if preview:
                self.closePreview()
                if self._pdf is None:
                    try:
                        from PySide6.QtPdf import QPdfDocument
                        self._pdf = QPdfDocument(self)
                    except ImportError:
                        return self._tell('无法加载 PDF 预览组件，仍可直接导出 PDF 或 TXT。', True)
                output = None
            else:
                name, _ = QFileDialog.getSaveFileName(None, '保存检测报告',
                    f"谛听-{doc['batch']}-检测报告.{fmt}", f'{fmt.upper()} 文档 (*.{fmt})')
                if not name:
                    return self._tell('已取消保存。')
                output = Path(name)
                if not output.suffix:
                    output = output.with_suffix('.' + fmt)
                if output.suffix.lower() != '.' + fmt:
                    return self._tell(f'请使用 .{fmt} 后缀，或先切换导出格式。', True)
                if output.resolve() == Path(self._source).resolve():
                    return self._tell('报告不能覆盖原始文件。', True)
            targets = {code: self._targets[code] for code in selected}
        except (OSError, ValueError, KeyError) as exc:
            return self._tell(str(exc), True)
        worker = _Export(output, doc, self._source, self._signature, targets, protect)
        self._worker = worker
        self._tell('正在排版报告…' if not targets else '正在核对原文件，生成选中的配图…')

        def completed(payload):
            if self._closed:
                return
            if preview:
                self._data.setData(payload)
                self._data.open(QIODevice.ReadOnly)
                self._pdf.load(self._data)
                if self._pdf.pageCount() == 0:
                    self._tell('预览载入失败。', True)
                    self.closePreview()
                elif self.gotoPage(1):
                    self._tell('')
                    self.previewReady.emit()
            else:
                self._tell('已保存到 ' + payload)

        def failed(message):
            if preview:
                self.closePreview()
            self._tell(message, True)

        def finished():
            self._worker = None
            self.changed.emit()
            worker.deleteLater()

        worker.completed.connect(completed)
        worker.failed.connect(failed)
        worker.finished.connect(finished)
        worker.start()
        return True

    @Slot(int, result=bool)
    def gotoPage(self, page):
        if not self._data.isOpen() or not 1 <= page <= self._pdf.pageCount():
            return False
        image = self._pdf.render(page - 1, QSize(1190, 1684))
        buffer = QBuffer()
        buffer.open(QIODevice.WriteOnly)
        if image.isNull() or not image.save(buffer, 'PNG'):
            return self._tell('无法预览此页。', True)
        self._page = page
        self._url = QUrl.fromEncoded(b'data:image/png;base64,' + bytes(buffer.data().toBase64()))
        self.changed.emit()
        return True

    @Slot()
    def closePreview(self):
        self._url = QUrl()
        self._page = 0
        if self._pdf is not None:
            self._pdf.close()
        self._data.close()
        self._data.setData(b'')
        self.changed.emit()

    def reset(self):
        self.closeEvidence()
        self.closePreview()
        self._source, self._signature = '', {}
        self._points, self._doc, self._targets = [], {}, {}
        self.contentChanged.emit()
        self._tell('')

    def shutdown(self):
        self._closed = True
        self.closeEvidence()
        if self._frame_worker:
            self._frame_worker.wait()
        if self._worker:
            self._worker.wait()
        self.closePreview()
