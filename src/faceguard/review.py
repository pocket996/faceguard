"""Local review of one immutable detection batch, separate from model predictions."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import time
from uuid import uuid4

from PySide6.QtCore import QObject, Property, Signal, Slot, QUrl

from .cases import LABELS, case_metadata
from .detection import DetailPreviewWorker, detail_records, face_markers
from .timeline import clip_range, unclassified_count, video_review_groups
from .video_sequence import build_sequence

STATUS = LABELS['status']
TASK = {'generation': '整脸生成', 'manipulation': '面部篡改'}
NEUTRAL = ['不确定', '无异议']
LOCATION = ['框错对象', '框偏了']
DB_ERRORS = (OSError, ValueError, sqlite3.Error)


def _rect(value):
    """Normalized visible image coordinates. Reject off-image or empty selections."""
    if not value:
        return {}
    try:
        x, y, w, h = (float(value[k]) for k in ('x', 'y', 'w', 'h'))
    except (KeyError, TypeError, ValueError):
        raise ValueError('请选择有效区域。') from None
    if not (0 <= x < x + w <= 1.000001 and 0 <= y < y + h <= 1.000001):
        raise ValueError('选区超出画面，请重新框选。')
    return dict(x=x, y=y, w=min(1-x, w), h=min(1-y, h))


def photo_groups(records):
    groups = {}
    for index, row in enumerate(records):
        group = groups.setdefault(row['face_id'], dict(number=row['face_id'], items=[]))
        group['items'].append(dict(index=index, label=TASK[row['task']], attention=row['attention'],
                                   verdict=row['text'].splitlines()[0]))
    return list(groups.values())


def _now():
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')


class ReviewSession(QObject):
    changed = Signal()
    listChanged = Signal()
    groupsChanged = Signal()
    readChanged = Signal()
    stored = Signal()
    openRequested = Signal()
    progressChanged = Signal()
    contextChanged = Signal()

    def __init__(self, history, parent=None):
        super().__init__(parent)
        self.history = history
        self._decoder = self._worker = self._folder = None
        self._wanted = self._loading = None
        self._revision = 0
        self._closed = False
        self.reset()

    def reset(self):
        self._revision += 1
        if self._worker:
            self._worker.cancel()
        if self._decoder:
            self._decoder.cancel()
        self._wanted = None
        self._path, self._result = '', {}
        self._identifier, self._batch = None, ''
        self._notes, self._records, self._groups, self._photos = [], [], [], []
        self._read, self._samples = set(), {}
        self._sequence = None
        self._video, self._fps, self._duration = False, 0, 0
        self._selected, self._frame = -1, -1
        self._focus, self._message, self._progress = '', '', ''
        self._failed = False
        self._url, self._size = QUrl(), (0, 0)
        self._undo = None
        self._notify_context()

    def bind(self, path, result, identifier, batch, photo_size, notes=(), read_keys=()):
        self.reset()
        self._path, self._result = path, result
        self._identifier, self._batch = identifier, batch
        self._notes, self._read = list(notes), set(read_keys)
        self._size = photo_size
        self._records = detail_records(result)
        self._video = result.get('media_type') == 'video'
        if self._video:
            self._fps, self._duration = result.get('fps') or 0, result.get('duration_seconds') or 0
            self._samples = {item['frame_index']: item for item in result.get('observations', [])}
            self._groups = video_review_groups(result)
        else:
            self._photos = photo_groups(self._records)
        self._notify_context()

    def _notify_context(self):
        self.contextChanged.emit()
        self.groupsChanged.emit()
        self.listChanged.emit()
        self.readChanged.emit()
        self.changed.emit()
        self.progressChanged.emit()

    def forget(self):
        # The file may still be open. Deleted reviews must never be written back.
        self._revision += 1
        if self._worker:
            self._worker.cancel()
        self._batch, self._identifier, self._focus = '', None, ''
        self._notes, self._read, self._undo = [], set(), None
        self._notify_context()

    def _tell(self, message, error=True):
        self._message, self._failed = message, error
        self.changed.emit()
        return not error

    @Slot(result=bool)
    def checkSource(self):
        try:
            stat = Path(self._path).stat()
            if self._result.get('source_signature') == dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns):
                return True
        except OSError:
            pass
        self._url = QUrl()
        return self._tell('原文件已被替换或移走，请重新选择并检测。')

    def _writable(self):
        if not self._identifier or not self._batch:
            return self._tell('当前批次没有可用的历史记录。请重新导入并检测后再保存意见。')
        return self.checkSource()

    video = Property(bool, lambda s: s._video, notify=groupsChanged)

    @Property('QVariantMap', notify=contextChanged)
    def sequenceData(self):
        # Calculate on first opening, never on frame changes or during batch inference.
        if self._sequence is None:
            self._sequence = build_sequence(self._result)
        return self._sequence

    videoReviewGroups = Property('QVariantList', lambda s: s._groups, notify=groupsChanged)
    photoGroups = Property('QVariantList', lambda s: s._photos, notify=groupsChanged)
    readReviewKeys = Property('QStringList', lambda s: sorted(s._read), notify=readChanged)
    selectedDetailIndex = Property(int, lambda s: s._selected, notify=changed)
    reviewFrame = Property(int, lambda s: s._frame, notify=changed)
    imageUrl = Property(QUrl, lambda s: s._url, notify=changed)
    message = Property(str, lambda s: s._message, notify=changed)
    error = Property(bool, lambda s: s._failed, notify=changed)
    ready = Property(bool, lambda s: not s._url.isEmpty(), notify=changed)
    busy = Property(bool, lambda s: s._worker is not None, notify=progressChanged)
    progress = Property(str, lambda s: s._progress, notify=progressChanged)
    duration = Property(float, lambda s: s._duration, notify=groupsChanged)
    fps = Property(float, lambda s: s._fps, notify=groupsChanged)
    seconds = Property(float, lambda s: s._frame / s._fps if s._frame >= 0 and s._fps else -1., notify=changed)
    focusId = Property(str, lambda s: s._focus, notify=changed)
    canUndo = Property(bool, lambda s: s._undo is not None, notify=listChanged)
    batchLabel = Property(str, lambda s: (s._result.get('detected_at_beijing') or '')[:19].replace('T', ' '), notify=groupsChanged)

    @property
    def record(self):
        return self._records[self._selected] if self._selected >= 0 else {}

    @property
    def note(self):
        return next((n for n in self._notes if n['id'] == self._focus), {})

    @property
    def supplement(self):
        return self.note.get('supplement', {})

    @Property('QVariantMap', notify=changed)
    def clip(self):
        if self.seconds < 0:
            return {}
        if self.note.get('end', -1) > self.note.get('start', -1) >= 0:
            if self.note['start'] <= self.seconds <= self.note['end']:
                return dict(start=self.note['start'], end=self.note['end'], center=self.seconds)
        return clip_range(self._result, self.record or dict(seconds=self.seconds))

    @Property('QVariantList', notify=changed)
    def markers(self):
        if self.supplement:
            if self.supplement['kind'] == 'region':
                return self.supplement['markers']
            row = self._extra_row()
            return row.get('markers', [])
        if self._video and self._selected < 0:
            return []
        return face_markers(self._records, self._size, self._selected)

    @Property('QVariantList', notify=changed)
    def regions(self):
        if self.supplement:
            return [dict(**self.note['rect'], id=self._focus, number=0, selected=True)] if self.note.get('rect') else []
        return [dict(**n['rect'], id=n['id'], number=i, selected=n['id'] == self._focus)
                for i, n in enumerate(self.manual, 1) if n['frame'] == self._frame]

    @property
    def manual(self):
        return [n for n in self._notes if n['kind'] == 'manual']

    @Property(str, notify=listChanged)
    def counts(self):
        if self._video:
            return f"采样 {len(self._samples)} 帧 · {self._result.get('face_frames', 0)} 帧有人脸"
        return f'模型分析 {len(self._photos)} 张 · 人工补标 {len(self.manual)} 张'

    @Property('QStringList', notify=changed)
    def choices(self):
        if self.record:
            return ['疑似误报' if self.record['attention'] else '疑似漏报', *LOCATION, *NEUTRAL]
        return NEUTRAL

    @Property(str, notify=changed)
    def positionLabel(self):
        if not self._video:
            return self.record.get('title', '原始照片')
        return f'{self.seconds:.2f} 秒 · 帧 {self._frame}' if self.seconds >= 0 else f'帧 {self._frame}'

    @Property(str, notify=changed)
    def selectionText(self):
        if self.supplement:
            if self.supplement['kind'] == 'region':
                return '区域补查 · 标记仅表示定位结果，未做真假分类'
            row = self._extra_row()
            faces = row.get('faces', [])
            prefix = '新增采样' if row.get('added') else '原有采样'
            skipped = unclassified_count(row)
            if skipped:
                prefix += f" · {skipped} 张人脸未分类"
            scores = '   '.join(f"#{f['face_id']}  {f['score']:.3f} / {f['threshold']:.3f}" for f in faces)
            if faces:
                return prefix + ' · 模型分 / 阈值   ' + scores
            return prefix if skipped else prefix + ' · 未检出可分析的人脸'
        if self.note.get('kind') == 'manual':
            return '人工补标 · 尚未分析，不计入模型结果'
        if self.note.get('kind') == 'interval':
            return f"人工标记区间 {self.note['start']:.2f} – {self.note['end']:.2f} 秒 · 不改变检测结论"
        if self.record:
            return (f"人脸 #{self.record['face_id']} · {TASK[self.record['task']]} · "
                    + self.record['text'].replace(chr(10), '  '))
        if self._video:
            if self._frame not in self._samples:
                return '原检测未在此帧采样，可标记区间后单独补查'
            sample = self._samples[self._frame]
            if skipped := unclassified_count(sample):
                return f"有 {skipped} 张人脸未分类，可能超过上限或裁剪无效"
            if sample.get('faces'):
                return '此帧已采样，请在清单中选择人脸'
        return '未检出可分析的人脸，可在画面中补标'

    @Slot(int, result=bool)
    def enter(self, detail):
        if not self._result or not self.checkSource():
            return False
        if detail < 0 and self._records:
            detail = 0
        if detail >= len(self._records):
            return False
        frame = self._records[detail]['frame_index'] if detail >= 0 else min(self._samples, default=-1)
        return self._go(frame, detail)

    @Slot(int, int, result=bool)
    def selectReviewFrame(self, frame, detail):
        if self._video and frame not in self._samples:
            return False
        return self._go(frame, detail)

    @Slot(int, int, result=bool)
    def previewSample(self, frame, detail):
        """Use the same checked decoder without opening the editor or recomputing a heatmap."""
        if not self._video or self.busy or frame not in self._samples:
            return False
        return self._go(frame, detail, open_desk=False)

    @Slot(int)
    def selectDetail(self, detail):
        if 0 <= detail < len(self._records):
            self._go(self._records[detail]['frame_index'], detail)

    @Slot(float, result=bool)
    def seek(self, seconds):
        if not self._fps or not 0 <= seconds <= self._duration:
            return self._tell('请输入有效的视频时间。')
        frame = self._nearest(seconds)
        detail = next((i for i, r in enumerate(self._records) if r['frame_index'] == frame), -1)
        return self._go(frame, detail)

    def _nearest(self, seconds):
        return max(0, min(round(self._duration * self._fps) - 1, round(seconds * self._fps)))

    def _go(self, frame, detail, focus='', *, open_desk=True):
        if (not self._result or not self.checkSource() or detail < -1 or detail >= len(self._records)
                or (detail >= 0 and self._records[detail]['frame_index'] != frame)
                or (self._video and frame < 0) or (not self._video and frame != -1)):
            return False
        previous = self._frame
        self._selected, self._frame, self._focus = detail, frame, focus
        self._message, self._failed = '', False
        if not self._video:
            self._url = QUrl.fromLocalFile(self._path)
        elif previous != frame or self._url.isEmpty():
            self._url = QUrl()
            self._wanted = (self._revision, frame)
            if self._decoder and self._loading != self._wanted:
                self._decoder.cancel()
            self._decode()
        self.changed.emit()
        if open_desk:
            self.openRequested.emit()
        return True

    def _decode(self):
        # Coalesce rapid clicks; reuse the same checked seek as the heatmap viewer.
        if self._decoder or not self._wanted or self._closed:
            return
        job, self._wanted = self._wanted, None
        self._loading = job
        if self._folder is None:
            self._folder = tempfile.TemporaryDirectory(prefix='faceguard-review-')
        dest = Path(self._folder.name) / (uuid4().hex + '.png')
        worker = DetailPreviewWorker(self._path, dict(frame_index=job[1]), dest,
                                     source_signature=self._result.get('source_signature'), frame_only=True)
        self._decoder = worker
        def current():
            return not self._closed and job == (self._revision, self._frame)
        def ready(_, filename):
            if current() and self.checkSource():
                self._size = worker.frame_size
                self._url = QUrl.fromLocalFile(filename)
                self._wanted = None
                self.changed.emit()
        def failed(message):
            if current():
                self._tell('采样帧读取失败，请重新定位。' + message)
        def done():
            self._decoder = self._loading = None
            worker.deleteLater()
            if self._closed:
                return
            # Keep only the displayed preview, never archive decoded pixels.
            for path in Path(self._folder.name).glob('*.png'):
                if path != Path(self._url.toLocalFile()):
                    try:
                        path.unlink()
                    except OSError:
                        pass
            self._decode()
        worker.ready.connect(ready)
        worker.failed.connect(failed)
        worker.finished.connect(done)
        worker.start()

    @Slot(str, bool)
    def setReviewRead(self, key, read):
        if not any(g['key'] == key for g in self._groups) or not self._writable():
            return
        updated = self._read | {key} if read else self._read - {key}
        try:
            if not self.history.set_read_keys(self._identifier, self._batch, sorted(updated)):
                self._tell('该批次已删除。')
                return
        except DB_ERRORS:
            self._tell('已读状态保存失败。')
            return
        self._read = updated
        self.readChanged.emit()

    @Property('QVariantList', notify=listChanged)
    def notes(self):
        return [dict(id=n['id'], status=STATUS[n['status']], title=n['title'],
                     reason=n.get('reason', ''), kind=n['kind']) for n in reversed(self._notes)]

    @property
    def report_notes(self):
        return tuple(self._notes)

    def apply_case_edit(self, identifier, batch_id, updated):
        """Merge edits into the active batch and keep permissions current across undo."""
        if (identifier, batch_id) != (self._identifier, self._batch):
            return
        key = updated['id']
        existing = next((n for n in self._notes if n['id'] == key), None)
        if not existing:
            return
        self._notes = [updated if n['id'] == key else n for n in self._notes]
        if self._undo:
            old, focus, frame, detail = self._undo
            patch = dict(case=updated['case'], updated=updated['updated'])
            if any(existing.get(k) != updated.get(k) for k in ('status', 'reason')):
                patch.update(status=updated['status'], reason=updated['reason'])
            old = [dict(n, **patch) if n['id'] == key else n for n in old]
            # Undoing the creation would delete a later case edit, including permissions.
            safe = old != self._notes and any(n['id'] == key for n in old)
            self._undo = (old, focus, frame, detail) if safe else None
        self.listChanged.emit()
        self.changed.emit()

    @Property('QVariantMap', notify=changed)
    def currentNote(self):
        n = self.note
        if not n:
            return {}
        return dict(id=n['id'], status=n['status'], title=n['title'], reason=n.get('reason', ''),
                    kind=n['kind'], opinion=n['opinion'], rect=n.get('rect', {}),
                    start=n.get('start', -1), end=n.get('end', -1),
                    summary=self.supplement.get('summary', ''), elapsed=self.supplement.get('elapsed_ms', 0))

    @Property('QVariantList', notify=changed)
    def addedSamples(self):
        return [dict(frame=r['frame_index'], title=f"{r['seconds']:.2f} 秒 · " +
                     ('新增' if r['added'] else '原采样') + f" · {len(r['faces'])} 张已分类" +
                     (f" · {skipped} 张未分类" if (skipped := unclassified_count(r)) else ""),
                     alert=any(f['decision'].startswith('suspected') for f in r['faces']))
                for r in self.supplement.get('observations', [])]

    def _extra_row(self):
        return next((r for r in self.supplement.get('observations', []) if r['frame_index'] == self._frame), {})

    @Property(bool, notify=changed)
    def addedFrame(self):
        return bool(self._extra_row().get('added'))

    @Slot(int)
    def seeSample(self, frame):
        if any(r['frame_index'] == frame for r in self.supplement.get('observations', [])):
            self._go(frame, -1, self._focus)

    @Slot(str, result=bool)
    def focusNote(self, key):
        n = next((v for v in self._notes if v['id'] == key), None)
        if not n:
            return self._tell('这条意见已不存在。')
        return self._go(n['frame'], n['detail'], key)

    def _write(self, updated, undo=True):
        if not self._writable():
            return False
        try:
            if not self.history.set_reviews(self._identifier, self._batch, updated, expected=self._notes):
                return self._tell('这条记录已被删除。')
        except ValueError as exc:
            return self._tell(str(exc))
        except (OSError, sqlite3.Error):
            return self._tell('复核记录写入失败，原有记录保持不变。')
        self._undo = (self._notes, self._focus, self._frame, self._selected) if undo else None
        self._notes = updated
        self.listChanged.emit()
        self.stored.emit()
        return True

    def _add(self, entry, message):
        entry.update(id=uuid4().hex, created=_now(), case=case_metadata(entry))
        if not self._write([*self._notes, entry]):
            return False
        if not self.focusNote(entry['id']):
            return False
        return self._tell(message, False)

    @staticmethod
    def _validation(status, reason):
        if status not in STATUS or len(reason) > 500:
            return '请选择复核状态，依据限 500 字。'
        if status == 'verified' and not reason.strip():
            return '标为已核实时，请填写原片、编辑记录或其他核实依据。'
        return ''

    def _interval_error(self, start, end):
        if not self._video or not self._fps:
            return '缺少可靠帧率，不能按秒查看区间。'
        if not 0 <= start < end <= self._duration + .000001:
            return f'请在 0 到 {self._duration:.3f} 秒内选取区间，终点须晚于起点。'
        return ''

    @Slot(str, str, str, 'QVariantMap', float, float, result=bool)
    def saveNote(self, opinion, status, reason, rect, start, end):
        error = self._validation(status, reason)
        if error or not self.ready:
            return self._tell(error or '请等待画面载入。')
        try:
            rect = _rect(rect)
        except ValueError as exc:
            return self._tell(str(exc))
        kind, frame, detail = 'feedback', self._frame, self._selected
        prefix = self.positionLabel
        source = self.record
        if rect:
            if opinion not in ('疑似漏脸', '不确定'):
                return self._tell('请选择人工标注类型。')
            kind, detail = 'manual', -1
            prefix = '人工补标' + (f' · 帧 {frame}' if self._video else '')
        elif start != -1 or end != -1:
            error = self._interval_error(start, end)
            if error or opinion not in ('疑似漏报', '不确定', '请求复查'):
                return self._tell(error or '请选择片段意见。')
            kind, frame, detail = 'interval', self._nearest((start+end)/2), -1
            prefix = f'{start:.2f} – {end:.2f} 秒'
        elif opinion not in self.choices:
            return self._tell('请先选中对应人脸和检测项目。')
        elif source:
            prefix = source['title']
            if opinion in LOCATION:
                prefix = ('定位' if frame < 0 else f'帧 {frame}') + f" · 人脸 #{source['face_id']}"
            elif self._video:
                prefix = '篡改 · ' + prefix
        note = dict(kind=kind, title=prefix+' · '+opinion, frame=frame, detail=detail,
                    rect=rect, start=start, end=end, opinion=opinion, status=status, reason=reason.strip())
        if detail >= 0:
            note.update(task='location' if opinion in LOCATION else source['task'],
                        face_id=source['face_id'], detected_bbox=source.get('detected_bbox'))
        return self._add(note, '复核意见已保存，原始检测结论保持不变。')

    @Slot(str, str, str, result=bool)
    def updateNote(self, key, status, reason):
        error = self._validation(status, reason)
        if error or not key or key != self._focus or not self.note:
            return self._tell(error or '请选择要修改的记录。')
        updated = [dict(n, status=status, reason=reason.strip(), updated=_now()) if n['id'] == key else n
                   for n in self._notes]
        if not self._write(updated):
            return False
        return self._tell('已更新复核状态与依据。', False)

    @Slot()
    def removeNote(self):
        if not self.note or not self._write([n for n in self._notes if n['id'] != self._focus]):
            return
        self._go(self._frame, self._selected)
        self._tell('已移除该条记录，可撤销。', False)

    @Slot()
    def undo(self):
        if self._undo:
            old, focus, frame, detail = self._undo
            if self._write(old, undo=False):
                self._go(frame, detail, focus)
                self._tell('已撤销上一次修改。', False)

    @Slot('QVariantMap', float, float, result=bool)
    def recheck(self, rect, start, end):
        if self._closed or self.busy or not self.ready or not self._writable():
            return False
        try:
            from .recheck import RecheckWorker
            rect = _rect(rect)
            if rect:
                args = dict(rect=rect, frame_index=self._frame)
            else:
                error = self._interval_error(start, end)
                if error:
                    return self._tell(error)
                args = dict(start_seconds=start, end_seconds=min(end, self._duration))
            worker = RecheckWorker(self._path, self._result, **args)
        except (ImportError, OSError, ValueError) as exc:
            return self._tell('暂时无法补查。' + str(exc))
        revision = self._revision
        self._worker = worker
        self._progress = '准备补查'
        self._cancel_requested = False
        self._tell('', False)
        self.progressChanged.emit()

        def valid():
            return not self._closed and revision == self._revision and self._worker is worker

        def progress(stage, done, total):
            if valid() and not self._cancel_requested:
                self._progress = stage + (f' · {done}/{total}' if total else '')
                self.progressChanged.emit()

        def completed(payload):
            if not valid() or self._cancel_requested or not self.checkSource():
                return
            frame = payload.get('frame_index', -1)
            if rect:
                title = '区域补查' + (f' · 帧 {frame}' if frame >= 0 else '') + f" · 定位 {len(payload['markers'])} 张"
            else:
                title = f"区间补查 · {start:.2f} – {end:.2f} 秒"
                rows = payload['observations']
                first = next((r for r in rows if r['added']), rows[0] if rows else None)
                frame = first['frame_index'] if first else self._nearest((start+end)/2)
            entry = dict(kind=payload['kind'], title=title, opinion='补查结果', status='pending',
                         frame=frame, detail=-1, reason='', rect=rect, start=start, end=end, supplement=payload)
            self._add(entry, '补查已完成，结果单独保存在本批次。')

        def finished():
            if self._worker is worker:
                if valid() and self._cancel_requested:
                    self._tell('补查已取消。', False)
                self._worker = None
                self._progress = ''
                self.progressChanged.emit()
            worker.deleteLater()

        worker.progress.connect(progress)
        worker.completed.connect(completed)
        worker.failed.connect(lambda msg: self._tell('补查失败。' + msg) if valid() else None)
        worker.finished.connect(finished)
        worker.start()
        return True

    @Slot()
    def cancelRecheck(self):
        if self._worker:
            self._cancel_requested = True
            self._worker.cancel()
            self._progress = '正在取消'
            self.progressChanged.emit()

    @property
    def decoding(self):
        return self._decoder is not None

    def clear_previews(self):
        if self._folder and not self._decoder:
            try:
                self._folder.cleanup()
                self._folder = None
            except OSError:
                return False
        return True

    def shutdown(self):
        self._closed = True
        self.reset()
        for worker in (self._decoder, self._worker):
            if worker:
                worker.wait()
        if self._folder:
            # Qt may still be closing the PNG on its image loader thread on Windows.
            for delay in (.02, .04, .08, .16, .32, None):
                try:
                    self._folder.cleanup()
                    break
                except PermissionError:
                    if delay is None:
                        raise
                    time.sleep(delay)
            self._folder = None
