"""In-memory work list. Only attempted detections are written to regular history."""
from collections import Counter
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot

from .data_locations import resolve_data_path
from .detection import task_state, coverage_text


STATES = dict(pending='待检测', running='检测中', completed='已完成',
              partial='部分完成', failed='失败', cancelled='已取消')
RETRY = ('failed', 'cancelled', 'partial')
OUTCOMES = dict(attention='需复核', clear='未提示', no_face='未检出脸', unknown='无法判断')


def _outcome(result):
    """Keep detection coverage separate from the worker's completion state."""
    tasks = [('generation', '整脸生成'), ('manipulation', '面部篡改')]
    states = {label: task_state(result, key) for key, label in tasks}
    flags = [label for label, state in states.items() if state == 'attention']
    coverage = coverage_text(result)
    if flags:
        return 'attention', coverage + '  ·  ' + '、'.join(flags) + '有提示'
    if result.get('unanalysed_faces'):
        return 'unknown', coverage
    if result.get('faces') == 0:
        if result.get('media_type') == 'video':
            return 'no_face', f"采样 {result.get('sampled_frames', 0)} 帧，未找到可分析的人脸"
        return 'no_face', '未找到人脸，无法判断'
    if 'clear' in states.values():
        return 'clear', coverage
    return 'unknown', coverage or '缺少有效判定'


def _project(row, position):
    category = row['outcome'] if row['state'] == 'completed' else row['state']
    return dict(row, position=position, folder=Path(row['path']).parent.name,
                stateLabel=STATES[row['state']], category=category,
                displayLabel=OUTCOMES.get(category, STATES[row['state']]))


class TaskQueue(QObject):
    changed = Signal()
    viewChanged = Signal()
    runningChanged = Signal()
    openRequested = Signal()

    def __init__(self, controller, photos, videos):
        super().__init__(controller)
        self._owner = controller
        self._photos, self._videos = photos, videos
        self._items = []
        self._current = None
        self._selection = None
        self._filters = ('', '', '')
        self.changed.connect(self.viewChanged)
        self._running = False
        self._notice = ''
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._advance)

    rows = Property('QVariantList', lambda self: [_project(r, i) for i, r in enumerate(self._items, 1)],
                    notify=changed)
    count = Property(int, lambda self: len(self._items), notify=changed)
    pending = Property(int, lambda self: self._count('pending'), notify=changed)
    completed = Property(int, lambda self: self._count('completed'), notify=changed)
    processed = Property(int, lambda self: len(self._items) - self._count('pending', 'running'), notify=changed)
    retryable = Property(int, lambda self: self._count(*RETRY), notify=changed)
    running = Property(bool, lambda self: self._running, notify=runningChanged)
    notice = Property(str, lambda self: self._notice, notify=changed)
    current = Property(str, lambda self: self._current['id'] if self._current else '', notify=changed)
    summary = Property(str, lambda self: self._summary(), notify=changed)

    @Slot(str, str, str)
    def setFilters(self, query, kind, status):
        filters = (query.strip().casefold(), kind, status)
        if filters != self._filters:
            self._filters = filters
            self.viewChanged.emit()

    @Property('QVariantMap', notify=viewChanged)
    def view(self):
        """Status counts follow the file filters; actions target only the displayed rows."""
        query, kind, status = self._filters
        rows = []
        counts = Counter()
        for index, row in enumerate(self._items, 1):
            if (kind and row['kind'] != kind) or (query and query not in row['name'].casefold()):
                continue
            item = _project(row, index)
            categories = [item['category']]
            # A partially completed photo can still have a positive result in the other task.
            if item['category'] == 'partial' and item['attention']:
                categories.append('attention')
            counts['all'] += 1
            counts.update(categories)
            if not status or status in categories:
                rows.append(item)
        return dict(rows=rows, counts=dict(counts), pending=sum(r['state']=='pending' for r in rows),
                    retryable=sum(r['state'] in RETRY for r in rows))

    def _count(self, *states):
        return sum(r['state'] in states for r in self._items)

    def _summary(self):
        parts = Counter(r['state'] for r in self._items)
        return '  ·  '.join(f'{STATES[k]} {parts[k]}' for k in STATES if parts[k]) or '暂无任务'

    def _find(self, key):
        return next((r for r in self._items if r['id']==key), None)

    def relinked(self, identifier, path):
        # Another queued copy may already use the new path. Keep one entry per path.
        for row in list(self._items):
            if row['record'] == identifier:
                if any(r is not row and Path(r['path']) == path for r in self._items):
                    self._items.remove(row)
                else:
                    row.update(path=str(path), name=path.name)
        self.changed.emit()

    def forget_history(self, identifier=None):
        kept = []
        for row in self._items:
            if row['record'] and (identifier is None or row['record']==identifier):
                if row['state']=='completed':
                    continue
                row.update(record='', batch='', attention=False, outcome='', info='旧记录已删除，重试将建立新记录')
            kept.append(row)
        self._items = kept
        self.changed.emit()

    def _set_running(self, active):
        self._running = active
        self.runningChanged.emit()
        self.changed.emit()

    def add_files(self, paths):
        known = {Path(r['path']) for r in self._items}
        skipped = duplicate = added = 0
        for item in paths:
            if not item:
                skipped += 1
                continue
            try:
                path = resolve_data_path(item).resolve()
            except (OSError, ValueError, RuntimeError):
                skipped += 1
                continue
            suffix = path.suffix.lower()
            if suffix not in self._photos | self._videos:
                skipped += 1
            elif path in known:
                duplicate += 1
            else:
                self._items.append(dict(id=uuid4().hex, path=str(path), name=path.name,
                                        kind='照片' if suffix in self._photos else '视频',
                                        state='pending', record='', batch='', info='', attention=False, outcome=''))
                known.add(path)
                added += 1
        parts = [f'已加入 {added} 个文件']
        if duplicate:
            parts.append(f'重复 {duplicate} 个')
        if skipped:
            parts.append(f'已略过 {skipped} 个不支持的项目')
        self._notice = '，'.join(parts)
        self.changed.emit()
        return added

    @Slot(str)
    def remove(self, key):
        row = self._find(key)
        if row and row is not self._current:
            self._items.remove(row)
            self._notice = '已移出队列，历史记录和原文件不受影响'
            self.changed.emit()

    @Slot()
    def clear(self):
        if not self._running and not self._current:
            self._items.clear()
            self._filters = ('', '', '')
            self._notice = ''
            self.changed.emit()

    @Slot(str)
    def retry(self, key):
        self._requeue({key} if key else None)

    @Slot()
    def retryFiltered(self):
        self._requeue({r['id'] for r in self.view['rows']})

    def _requeue(self, keys):
        if self._running or self._current:
            return
        targets = [r for r in self._items if (keys is None or r['id'] in keys) and r['state'] in RETRY]
        for row in targets:
            row.update(state='pending', attention=False, outcome='', info='', batch='')
        if targets:
            self._notice = f'已将 {len(targets)} 项放回待检测列表'
            self.changed.emit()

    @Slot(str, result=bool)
    def openItem(self, key):
        row = self._find(key)
        if self._owner.busy or not row:
            return False
        if row['batch']:
            ok = self._owner.reopenBatch(row['record'], row['batch'], '', workspace=True)
        else:
            ok = self._owner.load_file(row['path'], record_history=False)
            if ok:
                self._owner.queue_preview(key)
        if not ok:
            self._notice = self._owner.errorText or '原记录已失效，请在历史中检查。'
            self.changed.emit()
        return ok

    @Slot()
    def start(self):
        self.start_item('')

    @Slot()
    def startFiltered(self):
        if not any(self._filters):
            self.start()
            return
        keys = {r['id'] for r in self.view['rows'] if r['state'] == 'pending'}
        if keys:
            self.start_item('', selection=keys)

    def start_preview(self, key):
        row = self._find(key)
        if not row or row['state'] not in ('pending', 'failed', 'cancelled'):
            return False
        self.start_item(key)
        return True

    @Slot(str)
    def runOne(self, key):
        if not self._owner.busy and self._find(key):
            self.start_item(key)

    def start_item(self, key, *, selection=None):
        app = self._owner
        if app.busy or app.review.busy or app.report.busy or app.localData.busy or (not key and not self.pending):
            return
        if not app.check_engine():
            self._notice = app.engineStatus
            self.changed.emit()
            return
        if key:
            self.retry(key)
        self._notice = ''
        # Closing the dialog resets the visible filters, never an in-flight selection.
        self._selection = {key} if key else selection
        self._set_running(True)
        self._advance()

    def _advance(self):
        if not self._running or self._current is not None:
            return
        row = next((r for r in self._items if r['state']=='pending'
                    and (self._selection is None or r['id'] in self._selection)), None)
        if not row:
            self._selection = None
            self._notice = '本轮已结束。' + (f'还有 {self.pending} 项待检测。' if self.pending else
                           '未完成的项目可单独重试。' if self.retryable else '可点击“看结果”查看原批次。')
            self._set_running(False)
            return
        self._current = row
        row.update(state='running', info='', attention=False, outcome='', batch='')
        self.changed.emit()
        if not self._owner.run_queued(row):
            self.resolve('failed', row['info'] or self._owner.errorText or '未能打开文件')
            self.finished()

    def resolve(self, state, info='', *, result=None, record='', batch=''):
        row = self._current
        if row is None:
            return
        if result:
            outcome, info = _outcome(result)
            row.update(outcome=outcome, attention=outcome == 'attention')
            if not record or not batch:
                info = '未保存至历史，请重试  ·  ' + info
                state = 'partial'
            elif state == 'partial':
                info = '部分检测项未完成  ·  ' + info
        row.update(state=state, info=info, record=record or row['record'], batch=batch)
        self.changed.emit()

    def finished(self):
        self._current = None
        if self._running:
            self._timer.start(0)
        self.changed.emit()

    @Slot()
    def stop(self):
        if self._running:
            self._timer.stop()
            self._selection = None
            self._notice = '已停止，尚未开始的任务保留在队列中'
            self._set_running(False)
            if self._current:
                self._owner.cancelDetection()

    def shutdown(self):
        self._timer.stop()
        self._running = False
