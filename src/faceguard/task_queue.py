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


class TaskQueue(QObject):
    changed = Signal()
    runningChanged = Signal()
    openRequested = Signal()

    def __init__(self, controller, photos, videos):
        super().__init__(controller)
        self._owner = controller
        self._photos, self._videos = photos, videos
        self._items = []
        self._current = None
        self._single = ''
        self._running = False
        self._notice = ''
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._advance)

    rows = Property('QVariantList', lambda self: [dict(r, stateLabel=STATES[r['state']])
                                                for r in self._items], notify=changed)
    count = Property(int, lambda self: len(self._items), notify=changed)
    pending = Property(int, lambda self: self._count('pending'), notify=changed)
    completed = Property(int, lambda self: self._count('completed'), notify=changed)
    retryable = Property(int, lambda self: self._count(*RETRY), notify=changed)
    running = Property(bool, lambda self: self._running, notify=runningChanged)
    notice = Property(str, lambda self: self._notice, notify=changed)
    current = Property(str, lambda self: self._current['id'] if self._current else '', notify=changed)
    summary = Property(str, lambda self: self._summary(), notify=changed)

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
                row.update(record='', batch='', info='旧记录已删除，重试将建立新记录')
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
                                        state='pending', record='', batch='', info='', attention=False))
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
            self._notice = ''
            self.changed.emit()

    @Slot(str)
    def retry(self, key):
        if self._running:
            return
        targets = [r for r in self._items if (not key or r['id']==key) and r['state'] in RETRY]
        for row in targets:
            row.update(state='pending', attention=False, info='', batch='')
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

    def start_item(self, key):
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
        self._single = key
        self._set_running(True)
        self._advance()

    def _advance(self):
        if not self._running or self._current is not None:
            return
        row = next((r for r in self._items if r['state']=='pending'
                    and (not self._single or self._single==r['id'])), None)
        if not row:
            self._notice = '本轮已结束。' + ('未完成的项目可单独重试。' if self.retryable else '点击已完成的任务可查看原批次结果。')
            self._set_running(False)
            return
        self._current = row
        row.update(state='running', info='', attention=False, batch='')
        self.changed.emit()
        if not self._owner.run_queued(row):
            self.resolve('failed', row['info'] or self._owner.errorText or '未能打开文件')
            self.finished()

    def resolve(self, state, info='', *, result=None, record='', batch=''):
        row = self._current
        if row is None:
            return
        if result:
            flags = [label for task, label in [('generation','生成'),('manipulation','篡改')]
                     if task_state(result, task)=='attention']
            row['attention'] = bool(flags)
            if not record or not batch:
                info = '未保存至历史，请打开原文件重试'
                state = 'partial'
            elif state == 'partial':
                info = '部分项目未能检测，请复查'
            elif not result.get('faces'):
                info = '未找到人脸，无法判断'
            elif flags:
                info = '、'.join(flags) + '有提示，请复核'
            else:
                info = coverage_text(result) or '未触发提示'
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
            self._notice = '已停止，尚未开始的任务保留在队列中'
            self._set_running(False)
            if self._current:
                self._owner.cancelDetection()

    def shutdown(self):
        self._timer.stop()
        self._running = False
