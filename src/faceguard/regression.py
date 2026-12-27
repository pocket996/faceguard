"""Isolated, in-memory two-profile photo evaluation for the desktop client."""
from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, Property, QThread, Qt, Signal, Slot
from PySide6.QtWidgets import QFileDialog


LABELS = {'unknown': '未标注', 'real': '真实', 'fake': '生成'}
STATUS = {'missing': '文件缺失', 'error': '处理失败', 'changed': '原片变化', 'unaligned': '无法对齐',
          'conflict': '标注冲突', 'duplicate': '重复内容', 'no_face': '未检出脸'}


def _describe(row, conflict):
    if not row:
        return '待评测', 'pending'
    if row['status'] != 'paired':
        return STATUS.get(row['status'], '未配对'), 'excluded'
    a, b = row['left']['alert'], row['right']['alert']
    if a == b:
        if not conflict and row['label'] == 'real' and a:
            return '均误报', 'both_fp'
        if not conflict and row['label'] == 'fake' and not a:
            return '均漏报', 'both_fn'
        return ('均有提示' if a else '均无提示'), 'same'
    if not conflict and row['label'] == 'real':
        return ('新增误报', 'new_fp') if b else ('消除误报', 'fixed_fp')
    if not conflict and row['label'] == 'fake':
        return ('消除漏报', 'fixed_fn') if b else ('新增漏报', 'new_fn')
    return ('新增提示', 'added') if b else ('减少提示', 'removed')


class SampleList(QAbstractListModel):
    """Only materialize visible rows, retaining their original manifest numbers."""
    ROLE = Qt.ItemDataRole.UserRole + 1

    def __init__(self, session):
        super().__init__(session)
        self.session = session
        self.visible = []
        self.indices = {}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.visible)

    def roleNames(self):
        return {self.ROLE: b'sample'}

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or role != self.ROLE or not 0 <= index.row() < len(self.visible):
            return None
        return self.session.describe(self.visible[index.row()])

    def refresh(self, category='', search='', *, replace=None):
        self.beginResetModel()
        if replace is not None:
            self.session.items = replace
        self.visible = []
        search = search.strip().casefold()
        for i, item in enumerate(self.session.items):
            if search and search not in Path(item['path']).name.casefold() and search != str(i + 1):
                continue
            if category and category not in self.session.categories(i):
                continue
            self.visible.append(i)
        self.indices = {i: n for n, i in enumerate(self.visible)}
        self.endResetModel()

    def update(self, i):
        if i in self.indices:
            index = self.index(self.indices[i])
            self.dataChanged.emit(index, index, [self.ROLE])


class RegressionJob(QThread):
    advanced = Signal(object)

    def __init__(self, action, *args):
        super().__init__()
        self.action, self.args = action, args
        self.result, self.error = None, ''

    def run(self):
        try:
            from . import regression_io as files
            if self.action == 'run':
                from .regression_engine import run_regression
                self.result = run_regression(*self.args, progress=self.advanced.emit,
                                             cancelled=self.isInterruptionRequested)
            elif self.action in ('load', 'save'):
                task = files.load_manifest if self.action == 'load' else files.save_manifest
                self.result = task(*self.args, cancelled=self.isInterruptionRequested, progress=self.advanced.emit)
            else:
                files.export_report(*self.args)
        except InterruptedError:
            self.error = '已停止清单操作，原有清单保留。'
        except ValueError as exc:
            self.error = str(exc) or '请核对清单与本机模型。'
        except OSError:
            self.error = '文件操作未完成，请检查本机文件和读写权限。'
        except Exception:
            self.error = '操作未完成，请检查本机模型、运行环境与输入文件。'


class RegressionSession(QObject):
    changed = Signal()
    runningChanged = Signal()
    resetFilters = Signal()

    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self._list = SampleList(self)
        self._job = None
        self._closing = False
        self._models = owner.generationModels
        self._left, self._right = 0, len(self._models) - 1
        self.items = []
        self._manifest = None
        self._reset()

    def _reset(self, items=None):
        self._rows, self._conflicts = {}, set()
        self._report = None
        self._notice, self._error, self._stopping = '', False, False
        self._list.refresh(replace=items)
        self._labelled = sum(item['label'] != 'unknown' for item in self.items)
        self.resetFilters.emit()
        self.changed.emit()

    def _tell(self, notice, error=False):
        self._notice, self._error = notice, error
        self.changed.emit()

    rows = Property(QObject, lambda self: self._list, constant=True)
    count = Property(int, lambda self: len(self.items), notify=changed)
    labelled = Property(int, lambda self: self._labelled, notify=changed)
    processed = Property(int, lambda self: len(self._rows), notify=changed)
    left = Property(int, lambda self: self._left, notify=changed)
    right = Property(int, lambda self: self._right, notify=changed)
    notice = Property(str, lambda self: self._notice, notify=changed)
    error = Property(bool, lambda self: self._error, notify=changed)
    running = Property(bool, lambda self: self._job is not None, notify=runningChanged)
    evaluating = Property(bool, lambda self: bool(self._job and self._job.action == 'run'), notify=runningChanged)
    preparing = Property(bool, lambda self: bool(self._job and self._job.action in ('load', 'save')), notify=runningChanged)
    stopping = Property(bool, lambda self: self._stopping, notify=changed)
    hasResult = Property(bool, lambda self: self._report is not None, notify=changed)
    summary = Property('QVariantMap', lambda self: self._report['summary'] if self._report else {}, notify=changed)
    stopped = Property(bool, lambda self: bool(self._report and self._report['cancelled']), notify=changed)
    thresholds = Property('QVariantList', lambda self: [self._report[k]['threshold'] for k in ('left', 'right')]
                          if self._report else [], notify=changed)

    def describe(self, i):
        item = self.items[i]
        row = self._rows.get(i)
        conflict = bool(row and row['status'] in ('paired', 'conflict', 'duplicate', 'unaligned', 'no_face')
                        and row['sha256'] in self._conflicts)
        text, kind = _describe(row, conflict)
        info = row.get('reason', '') if row else ''
        if conflict:
            info = '相同内容的真假标注冲突，不计入误报和漏报。'
        elif row and row['status'] == 'paired':
            info = f"{row['left']['faces']} 张人脸 · 显示最高分"
        return dict(number=i+1, name=Path(item['path']).name, path=item['path'],
                    label=item['label'], labelText=LABELS[item['label']], conflict=conflict,
                    verdict=text, kind=kind, info=info,
                    left=row and row['left'], right=row and row['right'])

    def categories(self, i):
        row = self._rows.get(i)
        if not row or row['status'] != 'paired':
            return {'excluded' if row else 'pending'}
        conflict = row['sha256'] in self._conflicts
        kind = _describe(row, conflict)[1]
        keys = {kind}
        if row['left']['alert'] != row['right']['alert']:
            keys.update(('different', 'added' if row['right']['alert'] else 'removed'))
        if kind.startswith('new_'):
            keys.add('worse')
        elif kind.startswith('fixed_'):
            keys.add('fixed')
        if not conflict and row['label'] in ('real', 'fake') and row['right']['alert'] != (row['label'] == 'fake'):
            keys.add('right_errors')
        return keys

    @Slot(str, str)
    def filterRows(self, category, search):
        if not self.evaluating:
            self._list.refresh(category, search)

    @Slot()
    def fromQueue(self):
        if self.running:
            return
        from .regression_io import MAX_ITEMS
        rows = self.owner.taskQueue.rows
        items = [dict(path=r['path'], sha256='', label='unknown') for r in rows if r['kind'] == '照片']
        if not items or len(items) > MAX_ITEMS:
            self._tell(f'队列中请保留 1 至 {MAX_ITEMS} 张照片，或打开已有清单。视频请用普通批量检测。', True)
            return
        self._manifest = None
        self._reset(items)
        skipped = len(rows) - len(items)
        self._tell(f'已读取全部 {len(items)} 张队列照片。' + (f'{skipped} 个视频保留在普通队列。' if skipped else '')
                   + ' 仅按已知来源标注，未知可留空。')

    @Slot(int, str)
    def setLabel(self, index, label):
        if self.running or self.hasResult or not 0 <= index < self.count or label not in LABELS:
            return
        old = self.items[index]['label']
        self.items[index]['label'] = label
        self._labelled += int(label != 'unknown') - int(old != 'unknown')
        self._list.update(index)
        self._tell('标注仅保留在当前窗口。保存清单可供以后复跑。')

    @Slot(int, int)
    def select(self, left, right):
        if (not self.running and not self.hasResult and 0 <= left < len(self._models)
                and 0 <= right < len(self._models)):
            self._left, self._right = left, right
            self.changed.emit()

    def _ready(self):
        app = self.owner
        return not (self._closing or self.running or app.busy or app.localData.busy or app.review.busy or app.report.busy
                    or app.cases.roundReport.busy)

    def _launch(self, action, *args):
        self._job = RegressionJob(action, *args)
        self._job.advanced.connect(self._progress)
        self._job.finished.connect(self._finish)
        self.runningChanged.emit()
        self._tell(dict(run='正在校验模型与清单，首次加载需要一些时间…', load='正在校验清单…',
                        save='正在核对文件并保存本机清单…', export='正在导出评测结果…')[action])
        self._job.start()

    @Slot()
    def start(self):
        if not self._ready() or self.hasResult or not self.items or self.left == self.right:
            return
        self._reset()
        self._launch('run', [dict(item) for item in self.items],
                     self._models[self.left]['id'], self._models[self.right]['id'])

    @Slot(object)
    def _progress(self, row):
        if self.preparing and not self._closing and not self._stopping:
            self._tell(f'正在核对本机清单，已检查 {row[0]} / {row[1]} 项…')
            return
        if self._closing or not self.evaluating:
            return
        i = row['index']
        self._rows[i] = row
        self._list.update(i)
        if not self._stopping:
            self._notice = f'已检查 {self.processed} / {self.count} 张，结束后统一核对重复内容与标注。'
        self.changed.emit()

    @Slot()
    def _finish(self):
        job = self._job
        if self._closing or not job:
            return
        self._job = None
        job.deleteLater()
        self._stopping = False
        self.runningChanged.emit()
        if job.error:
            if job.action == 'run':
                self._reset()
            self._tell(job.error, True)
        elif job.action == 'run':
            if not job.result:
                self._reset()
                self._tell('已停止，未产生评测结果。')
                return
            self._report = job.result
            self._rows = {row['index']: row for row in job.result['rows']}
            self._conflicts = {r['sha256'] for r in self._rows.values() if r['status'] == 'conflict'}
            for i, row in self._rows.items():
                if not self.items[i]['sha256'] and row['status'] not in ('error', 'missing', 'changed'):
                    self.items[i]['sha256'] = row['sha256']
            self._list.refresh()
            paired = self.summary['paired']
            state = '已停止，仅统计已处理部分' if self.stopped else '评测完成'
            self._tell(f'{state}。共同有效 {paired} 张，未配对 {self.processed-paired} 张，'
                       f'未运行 {self.count-self.processed} 张。结果仅在本次会话中保留。')
        elif job.action == 'load':
            self._manifest = job.args[0]
            self._reset(job.result)
            self._tell(f'已打开 {self.count} 张照片的本机清单。运行时逐张核对文件内容。')
        elif job.action == 'save':
            self.items, self._manifest = job.result, job.args[0]
            self._tell('本机清单已保存，包含原片路径和标注，请妥善保管。')
        else:
            self._tell('评测结果已导出，明细按清单序号排列，不含文件名和路径。')

    @Slot(str)
    def fileAction(self, action):
        if not self._ready() or action not in ('load', 'save', 'export'):
            return
        if (action == 'save' and not self.items) or (action == 'export' and not self.hasResult):
            return
        if action == 'load':
            name, _ = QFileDialog.getOpenFileName(None, '打开本机评测清单', '', '评测清单 (*.json)')
        else:
            title, default = (('保存本机清单（含原片路径与标注，请勿公开）', '谛听-本机清单.fgmanifest.json')
                              if action == 'save' else ('导出匿名评测结果', '谛听-回归结果.json'))
            name, _ = QFileDialog.getSaveFileName(None, title, default, 'JSON 文件 (*.json)')
        if not name or not self._ready():
            return
        path = Path(name)
        if path.suffix.lower() != '.json':
            self._tell('请选择扩展名为 .json 的文件。', True)
            return
        if action == 'export' and path == self._manifest:
            self._tell('结果与本机清单需要分开保存，请换一个文件名。', True)
            return
        if action == 'load':
            self._launch(action, path)
        else:
            self._launch(action, path, self.items if action == 'save' else self._report)

    @Slot()
    def cancel(self):
        if (self.evaluating or self.preparing) and not self._stopping:
            self._stopping = True
            self._job.requestInterruption()
            self._tell('正在停止，等待当前文件处理结束…')

    @Slot()
    def edit(self):
        if not self.running:
            self._reset()
            self._tell('保留清单及已核对的文件指纹，可调整标注与模型后重新评测。')

    @Slot()
    def clear(self):
        if not self.running:
            self._manifest = None
            self._reset([])

    def shutdown(self):
        self._closing = True
        if self._job:
            self._job.requestInterruption()
            self._job.wait()
            self._job.deleteLater()
            self._job = None
