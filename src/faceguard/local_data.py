"""Local records, session isolation, backup jobs and explicit source checks."""
from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from PySide6.QtCore import QObject, Property, QThread, Signal, Slot, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog

from .data_locations import resolve_data_path
from .history import HistoryStore


class SessionHistory(HistoryStore):
    """Use the regular schema, with one in-memory connection owned by the GUI thread."""

    def __init__(self):
        self._connection = sqlite3.connect(':memory:')
        self._connection.row_factory = sqlite3.Row
        self._connection.execute('PRAGMA foreign_keys = ON')
        self._connection.execute('PRAGMA temp_store = MEMORY')
        super().__init__(':memory:')

    @contextmanager
    def connect(self):
        with self._connection:
            yield self._connection

    def close(self):
        self._connection.close()


def _signature(path):
    stat = path.stat()
    return dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns)


def _local(path):
    # Do not probe UNC shares or device names from a restored history.
    return path.is_absolute() and not str(path).startswith(('\\\\', '//'))


def _stored_version(payload):
    try:
        result = json.loads(payload or '{}')
        signature = result.get('source_signature')
        if isinstance(signature, dict) and all(type(signature.get(k)) is int for k in ('size','mtime_ns')):
            return signature
    except (ValueError, TypeError, AttributeError, RecursionError):
        pass
    return None


def inspect_sources(history, cancelled=lambda: False):
    """Read metadata only. The current stored result represents each import."""
    checked = 0
    issues = []
    with history.connect() as db:
        for row in db.execute('''SELECT r.id,r.file_name,r.file_path,r.result_json,r.created_at,
                                    COALESCE(b.batch_id,'') AS batch
                                 FROM records r LEFT JOIN detection_batches b
                                 ON b.record_id=r.id AND b.archived_json IS NULL
                                 ORDER BY r.created_at DESC'''):
            if cancelled():
                return {}
            checked += 1
            version = _stored_version(row['result_json'])
            raw = Path(row['file_path'])
            reason = ''
            try:
                if not _local(raw):
                    reason = '跳过非本机路径'
                else:
                    path = resolve_data_path(raw)
                    if not _local(path):
                        reason = '跳过非本机路径'
                    elif not path.is_file():
                        reason = '原件已移走或不可读'
                    elif version and _signature(path) != version:
                        reason = '大小或修改时间已变化'
                    elif not version:
                        reason = '缺少版本信息' if row['batch'] else ''
            except (ValueError, OSError, RuntimeError):
                reason = '暂时无法访问'
            if reason:
                issues.append(dict(record=row['id'], name=row['file_name'], batch=row['batch'],
                                   day=row['created_at'][:10], reason=reason,
                                   canRelink=bool(row['batch'] and version)))
    return dict(checked=checked, issues=issues)


def relink_source(history, identifier, batch_id, filename, extensions):
    """Change one import's source reference, keeping its detection snapshots intact."""
    chosen = Path(filename)
    if not _local(chosen):
        raise ValueError('请选择本机文件。')
    path = chosen.resolve(strict=True)
    if not _local(path) or not path.is_file() or path.suffix.lower() not in extensions:
        raise ValueError('请选择与该记录类型一致的本机原件。')
    with history.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('''SELECT r.file_path,COALESCE(b.archived_json,r.result_json) AS payload
                            FROM records r JOIN detection_batches b ON b.record_id=r.id
                            WHERE r.id=? AND b.batch_id=?''', (identifier, batch_id)).fetchone()
        if not row:
            raise ValueError('找不到对应批次，请刷新历史。')
        expected = _stored_version(row['payload'])
        if expected is None:
            raise ValueError('该批次缺少原件版本信息，请重新检测。')
        if _signature(path) != expected:
            raise ValueError('文件大小或修改时间不符，已保留原关联。请找回原件或重新检测。')
        prior = Path(row['file_path'])
        if _local(prior) and resolve_data_path(prior) == path:
            raise ValueError('所选文件就是原路径，无需重新关联。')
        # Keep the path embedded in each saved payload consistent for future backups.
        # Only the path changes. Historical scores and source signatures stay intact.
        db.execute("""UPDATE records SET file_name=?, file_path=?,
                      result_json=CASE WHEN json_type(result_json,'$.path') IS NOT NULL
                                    THEN json_set(result_json,'$.path',?) ELSE result_json END
                      WHERE id=?""", (path.name, str(path), str(path), identifier))
        db.execute("""UPDATE detection_batches SET archived_json=json_set(archived_json,'$.path',?)
                      WHERE record_id=? AND json_type(archived_json,'$.path') IS NOT NULL""",
                   (str(path), identifier))
    return path


class DataJob(QThread):
    def __init__(self, parent, history, operation, path=None, expected=''):
        super().__init__(parent)
        self.history, self.operation = history, operation
        self.path, self.expected = path, expected
        self.result, self.error = {}, ''

    def run(self):
        try:
            if self.operation == 'scan':
                self.result = inspect_sources(self.history, self.isInterruptionRequested)
                return
            from .backup import create_backup, preview_backup, restore_backup
            if self.operation == 'backup':
                self.result = create_backup(self.history, self.path)
            elif self.operation == 'preview':
                self.result = preview_backup(self.path)
            elif self.operation == 'restore':
                self.result = restore_backup(self.history, self.path, self.expected)
        except ValueError as exc:
            self.error = str(exc)
        except (sqlite3.Error, OSError):
            self.error = '本机文件或历史库暂时不可用，请检查权限和磁盘空间。'
        except Exception:
            self.error = '未能完成操作，请检查文件格式和应用版本。'


class LocalData(QObject):
    changed = Signal()
    workspaceReset = Signal()
    previewReady = Signal()

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self._normal = app.history
        self._session = None
        self._job = None
        self._message, self._error = '', False
        self._pending = {}
        self._scan = {}
        self._last_file = None
        self._closing = False
        app.historyChanged.connect(self.invalidate)

    temporary = Property(bool, lambda s: s._session is not None, notify=changed)
    busy = Property(bool, lambda s: s._job is not None, notify=changed)
    message = Property(str, lambda s: s._message, notify=changed)
    error = Property(bool, lambda s: s._error, notify=changed)
    issues = Property('QVariantList', lambda s: s._scan.get('issues', []), notify=changed)
    checked = Property(int, lambda s: s._scan.get('checked', -1), notify=changed)
    lastFile = Property(str, lambda s: s._last_file.name if s._last_file else '', notify=changed)

    @Property('QVariantMap', notify=changed)
    def preview(self):
        if not self._pending:
            return {}
        p = self._pending
        return dict(name=Path(p['path']).name, records=p['records'], batches=p['batches'],
                    reviews=p['reviews'], favorites=p['favorites'], created=p['created'][:19].replace('T',' '))

    @Property('QVariantMap', notify=changed)
    def counts(self):
        try:
            with self.app.history.connect() as db:
                row = db.execute('''SELECT COUNT(*), COALESCE(SUM(favorite),0),
                                           (SELECT COUNT(*) FROM detection_batches),
                                           (SELECT COUNT(*) FROM review_notes) FROM records''').fetchone()
            return dict(records=row[0], favorites=row[1], batches=row[2], reviews=row[3])
        except sqlite3.Error:
            return {}

    def _tell(self, message='', error=False):
        self._message, self._error = message, error
        self.changed.emit()
        return not error

    def ready(self):
        app = self.app
        if (self.busy or self._closing or app.busy or app.review.busy or app.report.busy
                or app.cases.roundReport.busy or app.detailBusy or app._preview_workers or app.review.decoding):
            return self._tell('请等当前检测、预览或保存结束后再操作。', True)
        return True

    @Slot()
    def invalidate(self):
        self._pending = {}
        self._scan = {}
        self.changed.emit()

    @Slot()
    def discardPreview(self):
        self._pending = {}
        self._tell()

    def _reset_feedback(self, message, cleaned):
        self.workspaceReset.emit()
        if not cleaned:
            message += ' 部分预览文件被占用，请稍后重新清理。'
        self._tell(message, not cleaned)

    @Slot(result=bool)
    def switchMode(self):
        if not self.ready():
            return False
        previous = self._session
        try:
            self._session = None if previous else SessionHistory()
        except sqlite3.Error:
            return self._tell('无法建立临时库，请稍后重试。', True)
        target = self._session or self._normal
        self._last_file = None
        cleaned = self.app.replace_history(target)
        if previous:
            previous.close()
        self._reset_feedback('已进入临时模式，当前历史只保留在内存中。' if self.temporary else '已结束临时模式，已切回本机历史。', cleaned)
        return True

    @Slot(result=bool)
    def clearView(self):
        if not self.ready():
            return False
        cleaned = self.app.clear_workspace()
        self._reset_feedback('已关闭素材并清空队列。历史和原件保留。', cleaned)
        return cleaned

    @Slot()
    def chooseBackup(self):
        if self.temporary or not self.ready():
            return
        name = datetime.now().strftime('谛听-%Y%m%d-%H%M%S.fgbackup')
        target, _ = QFileDialog.getSaveFileName(None, '保存本机备份', name, '谛听备份 (*.fgbackup)')
        if target:
            self.begin('backup', Path(target) if Path(target).suffix else Path(target + '.fgbackup'))

    @Slot()
    def chooseRestore(self):
        if self.temporary or not self.ready():
            return
        path, _ = QFileDialog.getOpenFileName(None, '选择本人可信的备份', '', '谛听备份 (*.fgbackup)')
        if path:
            self.begin('preview', Path(path))

    @Slot()
    def confirmRestore(self):
        if self._pending:
            self.begin('restore', Path(self._pending['path']), self._pending['sha256'])

    @Slot()
    def checkFiles(self):
        self.begin('scan')

    @Slot(str, str)
    def reconnect(self, identifier, batch):
        if self.app.relinkRecord(identifier, batch):
            self.checkFiles()
        elif self.app.errorText:
            self._tell(self.app.errorText, True)

    @Slot()
    def openFolder(self):
        if not self.temporary and not self.busy:
            folder = self._last_file.parent if self._last_file else self._normal.path.parent
            if not folder.is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
                self._tell('无法打开该文件夹，请确认位置仍然可用。', True)

    def begin(self, operation, path=None, expected=''):
        if self.temporary or not self.ready():
            return False
        if operation == 'restore' and (not self._pending or self._pending['sha256'] != expected
                                       or Path(self._pending['path']) != path):
            return self._tell('请先选择并检查备份。', True)
        if path and (path.suffix.lower() != '.fgbackup' or not _local(path)):
            return self._tell('请使用本机的 .fgbackup 文件。', True)
        self._pending = {}
        self._last_file = None
        self._job = DataJob(self, self.app.history, operation, path, expected)
        self._job.finished.connect(self._finish)
        self._tell({'scan':'正在检查原件…', 'backup':'正在备份本机记录…',
                    'preview':'正在核对备份内容…', 'restore':'正在保存恢复前副本并恢复记录…'}[operation])
        self._job.start()
        return True

    @Slot()
    def _finish(self):
        job, self._job = self._job, None
        job.deleteLater()
        if self._closing:
            return
        if job.error:
            self._tell(job.error, True)
            return
        data = job.result
        if job.operation == 'scan':
            self._scan = data
            self._tell(f"已检查 {self.checked} 条导入记录，{len(self.issues)} 条需要核对。")
        elif job.operation == 'backup':
            self._last_file = Path(data['path'])
            self._tell(f"已备份 {data['batches']} 个批次和 {data['reviews']} 条复核意见。")
        elif job.operation == 'preview':
            self._pending = data
            self._tell()
            self.previewReady.emit()
        else:
            self._last_file = Path(data['safety_path'])
            cleaned = self.app.replace_history(self._normal)
            self._reset_feedback('已恢复本机历史。恢复前的副本已另存，可用它回退。', cleaned)

    def shutdown(self):
        self._closing = True
        if self._job:
            self._job.requestInterruption()
            self._job.wait()
        if self._session:
            self._session.close()
