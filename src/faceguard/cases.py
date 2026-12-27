"""Local, cross-batch case index. A case is a view of one existing review note."""
from collections import defaultdict
import csv
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
from uuid import uuid4

from PySide6.QtCore import QObject, Property, Signal, Slot, QIODevice, QSaveFile, QUrl
from PySide6.QtWidgets import QFileDialog

from . import round_progress
from .case_analysis import batch_scope, build_analysis, problem_key
from .case_preview import CasePreview
from .data_locations import resolve_data_path
from .round_export import RoundExport


LABELS = {
    'task': dict(location='人脸定位', generation='整脸生成', manipulation='面部篡改',
                 sampling='视频采样', general='整体意见'),
    'issue': dict(false_positive='疑似误报', false_negative='疑似漏报', wrong_box='框错对象',
                  shifted_box='框偏了', missed_face='疑似漏脸', uncertain='不确定',
                  none='无异议', request='请求复查', supplement='补查结果', other='其他'),
    'status': dict(pending='待核实', verified='已核实', insufficient='依据不足'),
    'stage': dict(open='待处理', followup='跟进中', archived='已归档'),
    'pool': dict(regression='问题回归', candidate='独立评测候选'),
    'kind': dict(image='照片', video='视频'),
    'permission': dict(eval='允许评测', train='允许训练', neither='均未授权'),
}
_ISSUES = {v: k for k, v in LABELS['issue'].items()}
_LIMITS = dict(scene=120, source=120, group=80, reason=500)
_PERMISSIONS = ('allowEval', 'allowTrain')
_BLIND_CHOICES = ['无脸', '未见异常', '疑似生成', '疑似篡改', '无法确认']
_EDITABLE = {'issue', 'stage', 'pool', 'status', *_LIMITS, *_PERMISSIONS}
_PATH = re.compile(r'(?:file:[\\/]+|[A-Za-z]:[\\/]|[\\/]{2}|(?:~|\.{1,2})[\\/]|(?<![\w:/])/(?!\s)|/[^/\s]+/)[^\r\n，。；]*', re.I)


def case_code(note_id):
    """Stable public reference shared by CSV exports and the review report."""
    return 'FG-' + hashlib.blake2s(note_id.encode('utf-8'), digest_size=8).hexdigest().upper()


def redact_paths(text):
    return _PATH.sub('［路径已隐藏］', str(text))


def case_metadata(note):
    """Supply conservative defaults for pre-library notes without rewriting history."""
    data = note.get('case') or {}
    defaults = dict(issue=_ISSUES.get(note.get('opinion'), 'other'), stage='open', pool='regression')
    info = {k: data[k] if data.get(k) in LABELS[k] else v for k, v in defaults.items()}
    info.update({k: data.get(k, '') for k in ('scene', 'source', 'group')})
    info.update({k: data.get(k) is True for k in _PERMISSIONS})
    return info


def issue_label(note):
    return LABELS['issue'][case_metadata(note)['issue']]


def _row(entry, note):
    task = note.get('task')
    second = (note.get('case') or {}).get('second') or {}
    if task not in LABELS['task']:
        task = {'manual': 'location', 'region': 'location', 'interval': 'sampling'}.get(
            note.get('kind'), 'sampling' if entry['kind'] == 'video' else 'general')
    row = dict(id=entry['batch_id'] + '/' + note['id'], code=case_code(note['id']), _origin=entry['origin'],
               revision=hashlib.blake2s(json.dumps(note, sort_keys=True).encode(), digest_size=16).hexdigest(),
               recordId=entry['record_id'], batchId=entry['batch_id'], noteId=note['id'],
               batchNo=entry['batch_no'], fileName=entry['file_name'], kind=entry['kind'],
               time=(note.get('created') or entry['created_at'])[:19].replace('T', ' '),
               task=task, title=note.get('title', ''), opinion=note.get('opinion', ''),
               secondOpinion=second.get('opinion', ''), secondReason=second.get('reason', ''),
               reason=note.get('reason', ''), status=note['status'], **case_metadata(note))
    for key in ('task', 'issue', 'status', 'stage', 'pool', 'kind'):
        row[key + 'Label'] = LABELS[key][row[key]]
    return row


def _group_key(value):
    return ''.join(unicodedata.normalize('NFKC', value).casefold().split())


def _flag_groups(rows):
    """Compare paths and explicit family labels, never inferred identity."""
    parents, labels, families, pools = {}, {}, {}, {}

    def root(key):
        while parents[key] != key:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    for row in rows:
        origin = row['_origin']
        parents.setdefault(origin, origin)
        group = _group_key(row['group'])
        if group:
            parents[root(origin)] = root(labels.setdefault(group, origin))
    for row in rows:
        family = families[row['id']] = root(row.pop('_origin'))
        pools.setdefault(family, set()).add(row['pool'])
    for row in rows:
        row['warning'] = ''
        if len(pools[families[row['id']]]) > 1:
            row['warning'] = '同一文件路径或同源组跨两种用途，独立评测前须隔离。'
        elif row['pool'] == 'candidate' and not (row['group'].strip() and row['source'].strip()):
            row['warning'] = '请补充来源、抽样方式和同源组，候选仍需独立盲标。'
    return families


def _scene_tags(text):
    """One opinion may have several tags. Filter on whole tags, not substrings."""
    tags = {}
    text = redact_paths(unicodedata.normalize('NFKC', text))
    for token in re.split(r'[、,;·\r\n]+', text):
        label = ' '.join(token.split())
        if label:
            tags.setdefault('tag:' + label.casefold(), label)
    return tags or {'untagged': '未标场景'}


def _family_codes(rows, families):
    """Opaque drill-down keys, independent of SQLite dense ranks and active filters."""
    labels, records = defaultdict(set), defaultdict(set)
    for row in rows:
        family = families[row['id']]
        records[family].add(row['recordId'])
        if name := _group_key(row['group']):
            labels[family].add(name)
    codes = {}
    for family, ids in records.items():
        token = 'group:' + min(labels[family]) if labels[family] else 'record:' + min(ids)
        codes[family] = hashlib.blake2s(token.encode('utf-8'), digest_size=12).hexdigest().upper()
    return codes


def _statistics(rows, origins, families, tags, codes):
    """Counts refer exclusively to review opinions, never all tested media.

    Families are resolved on the complete library *before* filtering. Two linked
    files remain together when the connecting opinion is hidden by a filter.
    """
    def counts(items):
        return dict(notes=len(items), files=len({origins[r['id']] for r in items}),
                    families=len({families[r['id']] for r in items}))

    stats = counts(rows)
    stats['batches'] = len({r['batchId'] for r in rows})
    for dimension in ('status', 'issue', 'task', 'kind', 'sceneTag', 'family'):
        buckets = defaultdict(list)
        labels = dict(LABELS.get(dimension, {}))
        for row in rows:
            key = row['id']
            if dimension == 'sceneTag':
                for tag, label in tags[key].items():
                    labels.setdefault(tag, label)
                    buckets[tag].append(row)
            elif dimension == 'family':
                code = codes[families[key]]
                labels[code] = '来源组 ' + code[:8]
                buckets[code].append(row)
            else:
                buckets[row[dimension]].append(row)
        entries = [dict(key=key, label=label, **counts(buckets[key]))
                   for key, label in labels.items() if dimension == 'status' or buckets[key]]
        if dimension != 'status':
            entries.sort(key=lambda item: (-item['notes'], -item['files'], item['label']))
        stats[dimension] = entries
    return stats


def _matches(row, filters):
    for key, value in filters.items():
        if key == 'batchIds':
            if value is None or (value and row['batchId'] not in value):
                return False
            continue
        if not value:
            continue
        if key in ('sceneTag', 'family'):
            continue  # These two use the private deduplicated indices in _filter.
        if key == 'query':
            text = ' '.join(row[k] for k in ('code', 'fileName', 'title', 'scene', 'source',
                                             'group', 'reason', 'taskLabel', 'issueLabel', 'opinion'))
            if value.strip().casefold() not in text.casefold():
                return False
        elif key == 'problem':
            if problem_key(row['issue']) != value:
                return False
        elif key == 'permission':
            if not {'eval': row['allowEval'], 'train': row['allowTrain'],
                    'neither': not (row['allowEval'] or row['allowTrain'])}.get(value):
                return False
        elif row.get(key) != value:
            return False
    return True


def _cell(value):
    """Quote possible spreadsheet formulas, including prefixed whitespace/control marks."""
    text = redact_paths(value)
    text = ''.join(' ' if unicodedata.category(c) in ('Cc', 'Cf') else c for c in text).strip()
    if unicodedata.normalize('NFKC', text).lstrip().startswith(('=', '+', '-', '@')):
        return "'" + text
    return text


def _csv_bytes(rows, notes):
    stream = io.StringIO(newline='')
    writer = csv.writer(stream, quoting=csv.QUOTE_ALL)
    writer.writerow(['案例编号', '批次代号', '批次序号', '记录时间（北京时间）', '媒体', '任务', '原始意见',
                     '位置说明', '人脸编号', '帧号（从0开始）', '开始秒', '结束秒', '检测框（像素 x y w h）',
                     '人工选区（相对坐标 x y w h）', '问题类别', '场景标签', '来源与抽样说明', '同源组',
                     '核实状态', '核实依据或备注', '处理状态', '用途', '评测许可', '训练许可', '分组提示',
                     '盲看第二意见', '第二意见依据', '说明'])
    for row in rows:
        note = notes[row['id']]
        rect = note.get('rect') or {}
        values = [row['code'], 'B-' + row['batchId'], row['batchNo'], row['time'], row['kindLabel'],
                  row['taskLabel'], row['opinion'], row['title'], note.get('face_id', '')]
        values.extend(note[k] if note.get(k, -1) >= 0 else '' for k in ('frame', 'start', 'end'))
        values.extend([' '.join(str(v) for v in (note.get('detected_bbox') or [])),
                       ' '.join(str(rect[k]) for k in ('x', 'y', 'w', 'h')) if rect else ''])
        values.extend(row[k] for k in ('issueLabel', 'scene', 'source', 'group', 'statusLabel',
                                       'reason', 'stageLabel', 'poolLabel'))
        values.extend('允许' if row[k] else '未授权' for k in _PERMISSIONS)
        values.extend([row['warning'], row['secondOpinion'], row['secondReason'],
                       '盲看复查不能替代独立抽样与盲标，不能作为独立评测成绩。'])
        writer.writerow([_cell(value) for value in values])
    return stream.getvalue().encode('utf-8-sig')


class CaseLibrary(QObject):
    changed = Signal()
    blindChanged = Signal()
    feedbackChanged = Signal()
    stored = Signal()

    def __init__(self, history, review, parent=None):
        super().__init__(parent)
        self.history, self.review = history, review
        self._all, self._notes, self._filters, self._rows = {}, {}, {}, []
        self._families, self._eligible, self._queue = {}, [], []
        self._origins, self._tags, self._codes = {}, {}, {}
        self._stats = self._analysis = None
        self._round = self._checkpoint = None
        self._read_error = ''
        self._export = RoundExport(self)
        self._preview = CasePreview(self)
        self._preview_key = ''
        self._step, self._url, self._kind = 0, QUrl(), ''
        self._saving_blind = False
        self._message, self._error = '', False
        self.refresh()

    rows = Property('QVariantList', lambda self: self._rows, notify=changed)
    preview = Property(QObject, lambda self: self._preview, constant=True)
    roundReport = Property(QObject, lambda self: self._export, constant=True)
    total = Property(int, lambda self: len(self._all), notify=changed)
    message = Property(str, lambda self: self._message, notify=feedbackChanged)
    error = Property(bool, lambda self: self._error, notify=feedbackChanged)
    readError = Property(str, lambda self: self._read_error, notify=changed)
    blindCount = Property(int, lambda s: len(s._eligible), notify=changed)
    blindTotal = Property(int, lambda s: len(s._queue), notify=blindChanged)
    blindIndex = Property(int, lambda s: s._step + 1 if s._queue else 0, notify=blindChanged)
    blindUrl = Property(QUrl, lambda s: s._url, notify=blindChanged)
    blindKind = Property(str, lambda s: s._kind, notify=blindChanged)
    blindChoices = Property('QStringList', lambda s: _BLIND_CHOICES, constant=True)

    @Property('QVariantMap', constant=True)
    def options(self):
        return {key: [dict(key=k, label=v) for k, v in labels.items()] for key, labels in LABELS.items()}

    @Property('QVariantMap', notify=changed)
    def statistics(self):
        if self._stats is None:
            self._stats = _statistics(self._rows, self._origins, self._families, self._tags, self._codes)
        return self._stats

    @Property('QVariantMap', notify=changed)
    def analysis(self):
        if self._analysis is None:
            self._analysis = build_analysis(self._rows, self._origins, self._families, self._tags,
                                            self._filters.get('sceneTag'), self._filters.get('batchIds') or ())
        return self._analysis

    def _tell(self, message, error=True):
        self._message, self._error = message, error
        self.feedbackChanged.emit()
        return not error

    @Slot()
    def refresh(self):
        self._load_cases()

    def _load_cases(self):
        rows, notes = {}, {}
        error = ''
        checkpoint = None
        try:
            for entry, note in self.history.case_entries():
                row = _row(entry, note)
                rows[row['id']], notes[row['id']] = row, note
            origins = {key: row['_origin'] for key, row in rows.items()}
            families = _flag_groups(rows.values())
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
            error = '案例读取失败，请检查本机历史记录后重新载入。'
            # Keep an active round read-only until both reads succeed. A store
            # switch calls resetView first, so it never inherits these rows.
            if self._round:
                rows, notes, families, origins = self._all, self._notes, self._families, self._origins
            else:
                rows, notes, families, origins = {}, {}, {}, {}
        else:
            try:
                checkpoint = self.history.load_round()
            except (OSError, ValueError, sqlite3.Error):
                error = '本轮进度读取失败，请检查本机历史记录后重新载入。'
        progress_changed = checkpoint != self._checkpoint or error != self._read_error
        previous_error, self._read_error = self._read_error, error
        self._checkpoint = checkpoint
        if error:
            self._tell(error)
        elif previous_error and self._message == previous_error:
            self._tell('', False)
        if self._preview_key and self._preview_key not in notes:
            self.clearPreview()
        self._notes = notes
        if rows != self._all or families != self._families or origins != self._origins:
            self._all, self._families, self._origins = rows, families, origins
            self._tags = {key: _scene_tags(row['scene']) for key, row in rows.items()}
            self._codes = _family_codes(rows.values(), families)
            self._filter()
        elif progress_changed:
            self.changed.emit()
        return not error

    def _filter(self):
        self._stats = self._analysis = None
        tag, group = self._filters.get('sceneTag'), self._filters.get('family')
        self._rows = [row for key, row in self._all.items()
                      if (not tag or tag in self._tags[key])
                      and (not group or self._codes[self._families[key]] == group)
                      and _matches(row, self._filters)]
        seen = {self._families[r['id']] for r in self._all.values() if r['secondOpinion']}
        self._eligible = []
        for row in self._rows:
            family = self._families[row['id']]
            if (row['pool'] == 'candidate' and row['allowEval'] and not row['warning']
                    and family not in seen):
                self._eligible.append(row['id'])
                seen.add(family)
        if self._queue and not self._saving_blind and self._queue[self._step] not in self._eligible:
            self.stopBlind()
            self._tell('该条已不符合盲看条件，已结束本次复查。')
        self.changed.emit()

    @Slot('QVariantMap')
    def setFilters(self, filters):
        self._filters = {k: v for k, v in filters.items()
                         if k in LABELS or k in ('query', 'sceneTag', 'family', 'problem', 'batchIds')}
        if 'batchIds' in self._filters:
            self._filters['batchIds'] = batch_scope(self._filters['batchIds'])
        self._filter()

    @Slot()
    def resetView(self):
        """Reset transient state on a store switch without opening any database."""
        self.clearPreview()
        self._round = None
        self._export.clear()
        self.stopBlind()
        self._tell('', False)
        self.setFilters({})

    @Property('QVariantMap', notify=changed)
    def roundInfo(self):
        return round_progress.summary(self._round, self._all)

    @Property('QVariantMap', notify=changed)
    def savedRound(self):
        state = self._checkpoint
        if not state or self._round:
            return {}
        actions = state['actions']
        return dict(total=len(actions), started=state['started'],
                    remaining=len(round_progress.remaining(actions, self._all)))

    @Property(bool, notify=changed)
    def roundConflict(self):
        return bool(self._round and self._round != self._checkpoint)

    def _store_round(self, state):
        if self._read_error:
            return self._tell(self._read_error)
        try:
            self.history.store_round(state, self._round['token'] if self._round else '')
        except ValueError as exc:
            self.refresh()
            return self._tell(str(exc))
        except (OSError, sqlite3.Error):
            return self._tell('复核进度写入失败，原进度已保留。')
        self._round = self._checkpoint = state
        self.changed.emit()
        return True

    @Slot(result=bool)
    def startRound(self):
        if self._queue or self._round or not self._load_cases():
            return False
        if self._checkpoint:
            return self._tell('请先继续上轮复核，结束后可开始新一轮。')
        state = round_progress.start(self._rows)
        if not state:
            return self._tell('当前筛选没有待核实的意见。')
        return self._store_round(state) and self._tell('', False)

    @Slot(result=bool)
    def resumeRound(self):
        if self._queue or self._round or not self._load_cases():
            return False
        if not self._checkpoint:
            return self._tell('没有可继续的复核进度。')
        self._round = self._checkpoint
        self.changed.emit()
        return self._tell('', False)

    @Slot(str, result=bool)
    def positionRound(self, key):
        if not self._outstanding(key) or self.roundConflict:
            return self._tell('复核进度已变化，请重新载入。')
        if self._round['current'] == key:
            return True
        return self._store_round(dict(self._round, current=key, token=uuid4().hex))

    @Slot(str, result=bool)
    def pauseRound(self, key):
        if not self._round:
            return False
        if key and not self.positionRound(key):
            return False
        self._round = None
        self.clearPreview()
        self.changed.emit()
        return self._tell('', False)

    @Slot(result=bool)
    def endRound(self):
        if not self._round or not self._store_round(None):
            return False
        self.clearPreview()
        return self._tell('', False)

    def roundReportRows(self):
        """Safe export projection. Free text, source information and paths stay in the library."""
        rows = []
        if self._round and not self._read_error:
            for key, action in self._round['actions'].items():
                row = self._all.get(key, {})
                rows.append(dict(code=case_code(key.split('/', 1)[1]), kindLabel=row.get('kindLabel', ''),
                                 taskLabel=row.get('taskLabel', ''), issueLabel=row.get('issueLabel', ''),
                                 action=round_progress.outcome(action, row)))
        return rows

    @Slot(result=bool)
    def prepareRoundReport(self):
        if not self._round or not self._load_cases():
            return False
        if self.roundConflict:
            return self._tell('复核进度已变化，请重新载入后导出。')
        return self._export.prepare(self.roundReportRows(), self._round['started'])

    @Slot(result=bool)
    def revisitSkipped(self):
        if not self._round or not self._load_cases():
            return False
        actions = self._round['actions'].copy()
        skipped = [key for key, action in actions.items()
                   if action == 'skipped' and self._all.get(key, {}).get('status') == 'pending']
        if not skipped:
            return self._tell('跳过的意见已移除或状态有变。')
        actions.update(dict.fromkeys(skipped))
        state = dict(self._round, actions=actions, current=skipped[0], token=uuid4().hex)
        return self._store_round(state) and self._tell('', False)

    def _outstanding(self, key):
        return bool(self._round and self._round['actions'].get(key, '') is None
                    and self._all.get(key, {}).get('status') == 'pending')

    @Slot(str, result=bool)
    def skipRound(self, key):
        if not self._outstanding(key):
            return self._tell('该意见已不在本轮待核实列表中。')
        return self._store_round(round_progress.advance(self._round, self._all, key, 'skipped'))

    @Slot(str, 'QVariantMap', result=bool)
    @Slot(str, 'QVariantMap', str, result=bool)
    def save(self, key, edits, revision=None):
        if self._round and self._read_error:
            return self._tell(self._read_error)
        if self._round and not self._outstanding(key):
            return self._tell('该意见已不在本轮待核实列表中。')
        row = self._all.get(key)
        if not row:
            return self._tell('找不到该条意见，请重新选择。')
        # A history refresh can replace _notes while a draft is open. In that
        # case the transaction's comparison alone would protect the wrong version.
        if revision is not None and row['revision'] != revision:
            return self._tell('原意见已变化，请先重新载入。')
        if set(edits) - _EDITABLE:
            return self._tell('不能在案例库中修改原始检测或意见。')
        values = {field: edits.get(field, row[field]) for field in _EDITABLE}
        for field in ('issue', 'stage', 'pool', 'status'):
            if not isinstance(values[field], str) or values[field] not in LABELS[field]:
                return self._tell('请选择有效的问题类别、状态和用途。')
        for field, limit in _LIMITS.items():
            if not isinstance(values[field], str) or len(values[field]) > limit:
                label = dict(scene='场景标签', source='来源', group='同源组', reason='核实依据')[field]
                return self._tell(f'{label}限 {limit} 字。')
            values[field] = values[field].strip()
        if any(type(values[k]) is not bool for k in _PERMISSIONS):
            return self._tell('请分别确认评测许可和训练许可。')
        status, reason = values.pop('status'), values.pop('reason')
        if status == 'verified' and not reason:
            return self._tell('标为已核实时，请填写核实依据。')
        metadata = {**self._notes[key].get('case', {}), **values}
        if not self._persist(row, metadata, status, reason):
            return False
        return self._tell('已保存。' + self._all.get(key, {}).get('warning', ''), False)

    def _persist(self, row, values, status, reason):
        key = row['id']
        change = None
        if self._round:
            change = (round_progress.advance(self._round, self._all, key, status), self._round['token'])
        try:
            note = self.history.update_case(row['recordId'], row['batchId'], self._notes[key],
                                            values, status, reason, round_change=change)
        except ValueError as error:
            self.refresh()
            return self._tell(str(error))
        except (OSError, sqlite3.Error):
            return self._tell('案例写入失败，原有意见保持不变。')
        if change:
            self._round = self._checkpoint = change[0]
        self.review.apply_case_edit(row['recordId'], row['batchId'], note)
        self.stored.emit()
        # The desktop controller normally refreshes us through historyChanged.
        if self._notes.get(key, {}).get('updated') != note['updated']:
            self.refresh()
        return True

    @Slot()
    def clearPreview(self):
        self._preview_key = ''
        self._preview.clear()

    @Slot(str)
    def previewCase(self, key):
        row = self._all.get(key)
        self.clearPreview()
        if not row or self._queue:
            return
        try:
            path, signature = self.history.case_source(row['recordId'], row['batchId'], row['noteId'])
            self._preview_key = key
            self._preview.show(resolve_data_path(path), signature, self._notes[key], row['kind'])
        except (OSError, ValueError, TypeError, sqlite3.Error):
            self._preview.clear('找不到原意见或文件版本，仍可整理文字。')

    def _media(self, row):
        try:
            record = self.history.get(row['recordId'], row['batchId'])
            if record:
                path = resolve_data_path(record['file_path'])
                stat = path.stat()
                expected = json.loads(record['result_json']).get('source_signature')
                if expected == dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns) and path.is_file():
                    return QUrl.fromLocalFile(str(path))
        except (OSError, ValueError, TypeError, sqlite3.Error):
            pass
        return QUrl()

    @Slot(result=bool)
    def startBlind(self):
        if self._round:
            return self._tell('请先结束连续复核。')
        self.clearPreview()
        self.refresh()
        self._queue, self._step = list(self._eligible), 0
        if self._advance():
            return self._tell('', False)
        return self._tell('没有可盲看的原片，请检查许可、来源分组及原文件版本。')

    def _advance(self):
        while self._step < len(self._queue):
            key = self._queue[self._step]
            if key in self._eligible:
                row = self._all[key]
                url = self._media(row)
                if not url.isEmpty():
                    self._url, self._kind = url, row['kind']
                    self.blindChanged.emit()
                    return True
            self._queue.pop(self._step)
        self.stopBlind()
        return False

    @Slot()
    def stopBlind(self):
        self._queue, self._step = [], 0
        self._url, self._kind = QUrl(), ''
        self.blindChanged.emit()

    @Slot(str, str, result=bool)
    def saveBlind(self, opinion, reason):
        self.refresh()
        if not self._queue:
            return self._tell('当前盲看已结束。')
        if opinion not in _BLIND_CHOICES or len(reason) > 500:
            return self._tell('请选择第二意见，依据限 500 字。')
        key = self._queue[self._step]
        row = self._all[key]
        if self._media(row) != self._url:
            self.stopBlind()
            return self._tell('原文件已变化，本次意见未保存。')
        second = dict(opinion=opinion, reason=reason.strip(),
                      created=datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds'))
        metadata = dict(self._notes[key]['case'], second=second)
        self._saving_blind = True
        try:
            if not self._persist(row, metadata, row['status'], row['reason']):
                self.stopBlind()
                return False
        finally:
            self._saving_blind = False
        self._step += 1
        advanced = self._advance()
        return self._tell('第二意见已保存。' if advanced else '本次盲看结束，第二意见已单独保存。', False)

    def export_csv(self, path):
        self.refresh()
        if not self._rows:
            return self._tell('当前筛选没有可导出的记录。')
        if Path(path).suffix.lower() != '.csv':
            return self._tell('请保存为 CSV 文件。')
        data = _csv_bytes(self._rows, self._notes)
        target = QSaveFile(str(path))
        if not target.open(QIODevice.WriteOnly) or target.write(data) != len(data) or not target.commit():
            return self._tell('导出失败，请检查保存位置或文件是否被占用。')
        return self._tell(f'已导出 {len(self._rows)} 条记录，省略原文件名与路径。', False)

    @Slot(result=bool)
    def exportCsv(self):
        if not self._rows:
            return self._tell('当前筛选没有可导出的记录。')
        filename, _ = QFileDialog.getSaveFileName(None, '导出筛选后的案例', 'FaceGuard-案例.csv', 'CSV 文件 (*.csv)')
        if not filename:
            self._tell('已取消导出。', False)
            return False
        return self.export_csv(filename if Path(filename).suffix else filename + '.csv')
