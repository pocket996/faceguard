"""In-memory summary of one review round and its background file export."""
from collections import Counter
from pathlib import Path

from PySide6.QtCore import QObject, Property, QThread, Qt, Signal, Slot
from PySide6.QtWidgets import QFileDialog


_STATUS = dict(verified='已核实', insufficient='依据不足', pending='保留待核实',
               skipped='已跳过', remaining='未处理', unavailable='已变更或移除')


class _Writer(QThread):
    def __init__(self, parent, path, rows, started):
        super().__init__(parent)
        self.path, self.rows, self.started = path, rows, started
        self.success = False

    def run(self):
        try:
            from .round_report import export_round_report
            export_round_report(self.path, self.rows, self.started)
            self.success = True
        except Exception:
            # Never include a destination path in the UI, including on failure.
            self.success = False


class RoundExport(QObject):
    changed = Signal()
    snapshotChanged = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self._writer = None
        self._rows = []
        self._summary = {}
        self._message = ''
        self._error = False

    busy = Property(bool, lambda self: self._writer is not None, notify=changed)
    message = Property(str, lambda self: self._message, notify=changed)
    error = Property(bool, lambda self: self._error, notify=changed)
    summary = Property('QVariantMap', lambda self: self._summary, notify=snapshotChanged)

    def _tell(self, text, error=False):
        self._message, self._error = text, error
        self.changed.emit()

    def prepare(self, rows, started):
        if self.busy or not rows:
            return False
        self._rows = rows
        counts = Counter(row['action'] for row in rows)
        issues = Counter(row['issueLabel'] or '未记录' for row in rows)
        self._summary = dict(
            total=len(rows), started=started,
            statuses=[dict(key=k, label=v, count=counts[k]) for k, v in _STATUS.items()],
            issues=[dict(label=label, count=count)
                    for label, count in sorted(issues.items(), key=lambda pair: (-pair[1], pair[0]))])
        self.snapshotChanged.emit()
        self._tell('')
        return True

    @Slot(str, result='QVariantList')
    def details(self, issue):
        """Keep the ordinal in the full report and in the active remaining list."""
        entries = []
        index = 0
        for number, row in enumerate(self._rows, 1):
            remaining = row['action'] == 'remaining'
            if (row['issueLabel'] or '未记录') == issue:
                entries.append(dict(number=number, code=row['code'], kind=row['kindLabel'] or '未记录',
                                    task=row['taskLabel'] or '未记录', status=_STATUS[row['action']],
                                    remainingIndex=index if remaining else -1))
            if remaining:
                index += 1
        return entries

    @Slot()
    def clear(self):
        if not self.busy:
            self._rows, self._summary = [], {}
            self.snapshotChanged.emit()
            self._tell('')

    @Slot(str, result=bool)
    def save(self, fmt):
        if self.busy or not self._rows or fmt not in ('pdf', 'txt'):
            return False
        date = self._summary['started'][:16].replace(':', '').replace('T', '-')
        name, _ = QFileDialog.getSaveFileName(None, '导出本轮复核报告',
            f'谛听-复核-{date}.{fmt}', f'{fmt.upper()} 文档 (*.{fmt})')
        if not name:
            self._tell('已取消导出。')
            return False
        path = Path(name)
        if not path.suffix:
            path = path.with_suffix('.' + fmt)
            if path.exists():
                self._tell('补全后缀后文件已存在，请另取一个名称。', True)
                return False
        if path.suffix.lower() != '.' + fmt:
            self._tell(f'请使用 .{fmt} 后缀。', True)
            return False
        self._writer = _Writer(self, path, self._rows, self._summary['started'])
        self._writer.finished.connect(self._finish, Qt.ConnectionType.QueuedConnection)
        self._tell('正在生成报告…')
        self._writer.start()
        return True

    @Slot()
    def _finish(self):
        worker, self._writer = self._writer, None
        if worker is None:
            return
        worker.deleteLater()
        if worker.success:
            self._tell(f'已导出 {len(worker.rows)} 条意见的 {worker.path.suffix[1:].upper()} 报告。')
        else:
            self._tell('导出失败，请检查保存位置和文件占用。', True)

    def shutdown(self):
        if self._writer:
            self._writer.wait()
            self._finish()
