"""Batch browsing and comparison using saved results only. Never opens original media."""
from datetime import datetime
import json
import os
import re
import sqlite3

from PySide6.QtCore import QObject, Property, Signal, Slot

from .cases import redact_paths
from .report_model import build_document, build_evidence


def _name(row):
    return row['file_name'].replace('\\', '/').rsplit('/', 1)[-1]


def _project(row):
    """Do not transfer file paths, review payloads or raw JSON to the history view."""
    item = {key: row[key] for key in ('id', 'batch_id', 'batch_no', 'kind', 'status', 'display_time')}
    item.update(file_name=_name(row), favorite=bool(row['favorite']), category=redact_paths(row['category']),
                metadata=redact_paths(row['metadata']), comparable=bool(row['batch_id'] and row['batch_status'] == 'completed'),
                reviews=[dict(n, title=redact_paths(n['title'])) for n in row['reviews']])
    return item


def _matching(row, filters):
    if filters.get('favorite') and not row['favorite']:
        return False
    if filters.get('kind', 'all') not in ('all', row['kind']):
        return False
    if filters.get('category', '') not in ('', 'c:' + row['category']):
        return False
    status = filters.get('review', 'all')
    if status != 'all' and not any(n['status'] == status for n in row['reviews']):
        return False
    words = filters.get('query', '').casefold().split()
    if not words:
        return True
    text = ' '.join([row['file_name'], row['category'], row['display_time'], row['batch_id'],
                     f"第{row['batch_no']}批", *(n['title'] for n in row['reviews'])]).casefold()
    return all(word in text for word in words)


def _models(result):
    tasks = result.get('results')
    if tasks is None:
        key = 'generation' if result.get('task') == 'whole_face_generation' else 'manipulation'
        tasks = {key: result}
    hashes, labels = {}, []
    for key, name in [('generation', '生成'), ('manipulation', '篡改')]:
        if key not in tasks:
            continue
        task = tasks[key]
        identity = task.get('model_sha256') or ''
        hashes[key] = identity.lower() if re.fullmatch('[0-9a-fA-F]{64}', identity) else ''
        label = redact_paths(task.get('model_label') or '')
        labels.append(' '.join(x for x in (name, label, hashes[key][:10] or '版本未记录') if x))
    return hashes, '  ·  '.join(labels)


def _side(row, result):
    doc, _ = build_document(result, row['batch_id'])
    points = []
    for point in build_evidence(result, doc):
        label = point['label'] + ' · ' + point['title']
        if point['tone'] == 'alert':
            label += ' · 需复核'
        scores = [dict(score, verdict=redact_paths(score['verdict'])) for score in point['scores']]
        points.append(dict(label=label, tone=point['tone'], condition=point['condition'],
                           quality=redact_paths(point['quality']), context=point['context'], scores=scores))
    stamp = datetime.fromisoformat(row['batch_time']).strftime('%Y-%m-%d %H:%M:%S')
    return dict(fileName=_name(row), batch=doc['batch'], number=row['batch_no'], time=stamp,
                media=doc['media'], coverage=doc['coverage'], conclusions=doc['conclusions'],
                notes=len(row['reviews']), points=points)


def compare_batches(left, right):
    """Do not pair faces, equate matching file names or derive a score delta."""
    if not left or not right or left['batch_id'] == right['batch_id'] or any(
            not r['batch_id'] or r['batch_status'] != 'completed' for r in (left, right)):
        raise ValueError('请选择两个不同的已完成批次。')
    a, b = (json.loads(row['result_json']) for row in (left, right))
    if not a or not b:
        raise ValueError('批次结果不完整。')
    path_a, path_b = (os.path.normcase(os.path.normpath(row['file_path'])) for row in (left, right))
    first, second = (result.get('source_signature') or {} for result in (a, b))
    if path_a != path_b:
        origin = '原片路径不同，请分别解读'
    elif not all(isinstance(signature, dict) and type(signature.get(k)) is int
                 for signature in (first, second) for k in ('size', 'mtime_ns')):
        origin = '同一路径，缺少文件版本记录'
    elif first != second:
        origin = '同一路径，原片版本记录不同'
    else:
        origin = '同一路径，记录的大小和修改时间一致'
    sides = [_side(left, a), _side(right, b)]
    hashes = []
    for side, result in zip(sides, (a, b)):
        versions, side['models'] = _models(result)
        hashes.append(versions)
    if sides[0]['media'] != sides[1]['media']:
        model = '媒体类型不同，检测项和阈值不能直接比较'
    elif hashes[0].keys() != hashes[1].keys():
        model = '检测项目不同，请分别核对'
    elif any(v and hashes[1][k] and v != hashes[1][k] for k, v in hashes[0].items()):
        model = '模型版本不同，请分别核对分数和阈值'
    elif not hashes[0] or not all(all(h.values()) for h in hashes):
        model = '模型版本记录不足，无法确认是否一致'
    else:
        model = '对应分类模型一致，阈值以各批次为准'
    return dict(origin=origin, model=model, sides=sides)


class LibrarySession(QObject):
    changed = Signal()
    categoriesChanged = Signal()
    selectionChanged = Signal()
    comparisonChanged = Signal()
    messageChanged = Signal()

    def __init__(self, app):
        super().__init__(app)
        self._app = app
        self._store_id = None
        self._filters, self._comparison = {}, {}
        self._rows, self._selected = [], []
        self._message = ''
        app.historyChanged.connect(self.refresh)
        self.refresh()

    # Counts on the workbench and history page refer to all batches, even when filtered.
    total = Property(int, lambda self: len(self._rows), notify=changed)
    rows = Property('QVariantList', lambda self: [r for r in self._rows if _matching(r, self._filters)],
                    notify=changed)
    selected = Property('QStringList', lambda self: [batch for _, batch in self._selected], notify=selectionChanged)
    comparison = Property('QVariantMap', lambda self: self._comparison, notify=comparisonChanged)
    message = Property(str, lambda self: self._message, notify=messageChanged)

    @Property('QVariantList', notify=categoriesChanged)
    def categories(self):
        names = sorted({r['category'] for r in self._rows if r['category']}, key=str.casefold)
        return [dict(key='c:', label='未分类')] + [dict(key='c:' + n, label=n) for n in names]

    def _say(self, text=''):
        self._message = text
        self.messageChanged.emit()
        return not text

    @Slot(str, result=str)
    def safeError(self, text):
        return redact_paths(text)

    @Slot()
    def refresh(self):
        store = self._app.history
        if self._store_id != id(store):
            self._filters = {}
            self._selected = []
            self._store_id = id(store)
            self._say()
        try:
            self._rows = [_project(row) for row in store.list()]
        except (sqlite3.Error, OSError, ValueError):
            self._rows = []
            self._say('无法读取本地历史，请检查数据库。')
        valid = {(r['id'], r['batch_id']) for r in self._rows if r['comparable']}
        self._selected = [pair for pair in self._selected if pair in valid]
        self.clearComparison()
        self.selectionChanged.emit()
        self.categoriesChanged.emit()
        self.changed.emit()

    @Slot('QVariantMap')
    def setFilters(self, filters):
        if self._filters != filters:
            self._filters = dict(filters)
            self.changed.emit()

    @Slot()
    def reset(self):
        self.clearSelection()
        self._filters = {}
        self.changed.emit()

    def _update(self, setter, identifier, value):
        try:
            if not setter(identifier, value):
                return self._say('记录已删除，请重新选择。')
        except ValueError as error:
            return self._say(str(error))
        except (sqlite3.Error, OSError):
            return self._say('无法保存，请检查本地历史库。')
        self._app.historyChanged.emit()
        return self._say()

    @Slot(str, bool, result=bool)
    def setFavorite(self, identifier, favorite):
        return self._update(self._app.history.set_favorite, identifier, favorite)

    @Slot(str, str, result=bool)
    def setCategory(self, identifier, category):
        return self._update(self._app.history.set_category, identifier, category)

    @Slot(str, str, result=bool)
    def toggleBatch(self, identifier, batch):
        pair = (identifier, batch)
        if pair in self._selected:
            self._selected.remove(pair)
        elif len(self._selected) == 2:
            return self._say('已勾选两个批次。请先取消一项。')
        elif any(r['comparable'] and (r['id'], r['batch_id']) == pair for r in self._rows):
            self._selected.append(pair)
        else:
            return self._say('仅能选择已完成的检测批次。')
        self.clearComparison()
        self.selectionChanged.emit()
        return self._say()

    @Slot()
    def clearSelection(self):
        self._selected = []
        self.clearComparison()
        self.selectionChanged.emit()
        self._say()

    @Slot()
    def clearComparison(self):
        if self._comparison:
            self._comparison = {}
            self.comparisonChanged.emit()

    @Slot(result=bool)
    def compare(self):
        self.clearComparison()
        if len(self._selected) != 2:
            return self._say('请勾选两个已完成的批次。')
        try:
            self._comparison = compare_batches(*(self._app.history.get(*pair) for pair in self._selected))
        except (ValueError, KeyError, AttributeError, TypeError, IndexError, sqlite3.Error, OSError):
            return self._say('无法读取这两个批次的结果。请检查记录是否完整。')
        self.comparisonChanged.emit()
        return self._say()
