"""Batch browsing and comparison using saved results only. Never opens original media."""
from datetime import datetime
import json
from math import isfinite
import os
from pathlib import Path
import re
import sqlite3

from PySide6.QtCore import QObject, Property, Signal, Slot
from PySide6.QtWidgets import QFileDialog

from .batch_diff import batch_diff, video_counts_match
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


def _display_face(face):
    # detail_records expects a crop and formats both numbers. The report layer
    # suppresses non-finite readings. Never substitute a numeric score or a box.
    changes = {}
    if 'bbox' not in face:
        changes['bbox'] = None
    for key in ('score', 'threshold'):
        if type(face.get(key)) not in (int, float) or not isfinite(face[key]):
            changes[key] = float('nan')
    if not isinstance(face.get('decision'), str):
        changes['decision'] = '未记录判定'
    return dict(face, **changes) if changes else face


def _display_result(result):
    """Adapt old records for the existing report reader, leaving the diff input untouched."""
    if result.get('media_type') != 'video':
        def branch(item):
            return dict(item, face_results=[_display_face(f) for f in item.get('face_results', [])],
                        decision=item.get('decision') or '')

        if 'results' in result:
            return dict(result, results={key: branch(item) for key, item in result['results'].items()})
        return branch(result)
    display = dict(result)
    # Earlier video baselines stored the whole-clip score at the top level.
    if 'legacy_baseline' not in result and result.get('decision') in (
            'no_face', 'suspected_manipulation', 'no_manipulation_detected'):
        display['legacy_baseline'] = {k: result.get(k) for k in ('decision', 'score', 'threshold')}
    observations = result.get('observations', [])
    # An observation's list index is never a frame number.
    if not isinstance(observations, list) or any(
            not isinstance(s, dict) or type(s.get('frame_index')) is not int
            or s['frame_index'] < 0 or not isinstance(s.get('faces'), list) for s in observations):
        observations = []
    display['observations'] = [dict(s, faces=[_display_face(f) for f in s['faces']]) for s in observations]
    if observations and len(observations) == result.get('sampled_frames', len(observations)):
        display['sampled_frames'] = len(observations)
        if 'face_frames' not in result and 'no_face_frames' not in result:
            display['face_frames'] = sum(bool(s['faces']) for s in observations)
    return display


def _side(row, result):
    result = _display_result(result)
    doc, _ = build_document(result, row['batch_id'])
    incomplete = doc['media'] == '视频' and result['observations'] and not video_counts_match(result)
    if incomplete:
        doc['coverage'] = '视频汇总计数与逐帧记录不一致'
    elif doc['media'] == '视频' and 'face_frames' not in result and 'no_face_frames' not in result:
        total = result.get('sampled_frames')
        doc['coverage'] = (f'采样 {total} 帧' if total is not None else '采样帧数未记录') + '，含脸帧数未记录'
    points = []
    evidence = build_evidence(result, doc)
    for point in evidence:
        if incomplete and point['tone'] == 'empty':
            point = dict(point, title='人脸记录不完整', condition='无法确认该帧是否有人脸', tone='muted')
        label = point['label'] + ' · ' + point['title']
        if point['tone'] == 'alert':
            label += ' · 需复核'
        scores = [dict(score, verdict=redact_paths(score['verdict'])) for score in point['scores']]
        points.append(dict(label=label, tone=point['tone'], condition=point['condition'],
                           quality=redact_paths(point['quality']), context=point['context'], scores=scores))
    stamp = datetime.fromisoformat(row['batch_time']).strftime('%Y-%m-%d %H:%M:%S')
    side = dict(fileName=_name(row), batch=doc['batch'], number=row['batch_no'], time=stamp,
                media=doc['media'], coverage=doc['coverage'], conclusions=doc['conclusions'],
                notes=len(row['reviews']), points=points)
    return side, evidence


def compare_batches(left, right):
    """Compare recorded positions only when path, version and media agree."""
    if not left or not right or left['batch_id'] == right['batch_id'] or any(
            not r['batch_id'] or r['batch_status'] != 'completed' for r in (left, right)):
        raise ValueError('请选择两个不同的已完成批次。')
    a, b = (json.loads(row['result_json']) for row in (left, right))
    if not a or not b:
        raise ValueError('批次结果不完整。')
    path_a, path_b = (os.path.normcase(os.path.normpath(row.get('file_path') or '')) for row in (left, right))
    first, second = (result.get('source_signature') or {} for result in (a, b))
    comparable = False
    if any(not p.strip() or p == '.' for p in (path_a, path_b)):
        origin = '缺少原片路径记录'
    elif path_a != path_b:
        origin = '原片路径不同，请分别解读'
    elif not all(isinstance(signature, dict) and type(signature.get(k)) is int
                 for signature in (first, second) for k in ('size', 'mtime_ns')):
        origin = '同一路径，缺少文件版本记录'
    elif first != second:
        origin = '同一路径，原片版本记录不同'
    else:
        origin = '同一路径，记录的大小和修改时间一致'
        comparable = True
    side_a, points_a = _side(left, a)
    side_b, points_b = _side(right, b)
    sides = [side_a, side_b]
    hashes = []
    for side, result in zip(sides, (a, b)):
        versions, side['models'] = _models(result)
        side['modelIds'] = versions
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
    reason = '' if comparable else origin
    media = a.get('media_type')
    if (media not in ('image', 'video') or b.get('media_type') != media
            or any(r.get('kind', media) != media for r in (left, right))):
        reason = '媒体类型不同或缺少类型记录，无法对齐。'
    diff = batch_diff((a, b), (points_a, points_b), sides, reason)
    return dict(origin=origin, model=model, sides=sides, diff=diff)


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
            # A shortcut may reach a batch hidden by a filter but never a separate
            # import with a similar filename. Skip interrupted and partial runs.
            previous = {}
            for row in sorted(self._rows, key=lambda row: row['batch_no']):
                if row['comparable']:
                    row['priorBatch'] = previous.get(row['id'], '')
                    previous[row['id']] = row['batch_id']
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
        if len(self._selected) != 2:
            self.clearComparison()
            return self._say('请勾选两个已完成的批次。')
        try:
            self._comparison = compare_batches(*(self._app.history.get(*pair) for pair in self._selected))
        except (ValueError, KeyError, AttributeError, TypeError, IndexError, sqlite3.Error, OSError):
            self.clearComparison()
            return self._say('无法读取这两个批次的结果。请检查记录是否完整。')
        self.comparisonChanged.emit()
        return self._say()

    @Slot(result=bool)
    def swapComparison(self):
        if len(self._selected) == 2:
            self._selected.reverse()
            self.selectionChanged.emit()
        return self.compare()

    @Slot(str, str, result=bool)
    def comparePrevious(self, identifier, batch):
        prior = next((row.get('priorBatch') for row in self._rows
                      if (row['id'], row['batch_id']) == (identifier, batch)), None)
        if not prior:
            return self._say('找不到此前已完成的批次。')
        self._selected = [(identifier, prior), (identifier, batch)]
        self.selectionChanged.emit()
        return self.compare()

    @Slot(result=str)
    def exportComparison(self):
        from .diff_export import export_diff

        data = self._comparison
        if not data.get('diff', {}).get('available'):
            return '这两个批次缺少可对齐的位置。'
        name, _ = QFileDialog.getSaveFileName(None, '导出全部对比项', '谛听-批次对比.txt', 'TXT 文档 (*.txt)')
        if not name:
            return '已取消导出。'
        path = Path(name)
        try:
            if not path.suffix:
                path = path.with_suffix('.txt')
                if path.exists():
                    return '补全后缀后文件已存在，请另取一个名称。'
            if path.suffix.lower() != '.txt':
                return '请使用 .txt 后缀。'
            if self._comparison is not data:
                return '对比批次已变化，请重新选择。'
            export_diff(path, data)
        except (OSError, ValueError, RuntimeError):
            return '导出失败，请检查保存位置、可用空间和批次内容。'
        return f"已导出全部 {len(data['diff']['rows'])} 项，不含文件名、路径或手写意见。"
