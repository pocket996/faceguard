"""Versioned, local history backups made exclusively of UTF-8 JSON lines.

One header, fixed-schema rows in dependency order, then a checksum of all
preceding bytes. The checksum detects damage, not authorship. Restore only
trusted packages. Original media, models and SQLite schema are never copied.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import wraps
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import sqlite3
from uuid import uuid4

from .data_locations import resolve_data_path


MAX_BYTES = 256 * 1024 * 1024
MAX_LINE = 8 * 1024 * 1024
MAX_ROWS = 100_000
FORMAT = 'faceguard.history'
VERSION = 1
TZ = timezone(timedelta(hours=8))

# Both SQL identifiers and column order are defined here, never by the file.
_TABLES = {
    'records': ('id', 'file_path', 'file_name', 'kind', 'metadata', 'created_at', 'status',
                'result_json', 'favorite', 'category'),
    'detection_batches': ('batch_id', 'record_id', 'batch_no', 'created_at', 'status',
                          'archived_json', 'read_keys_json'),
    'review_notes': ('batch_id', 'id', 'position', 'status', 'title', 'payload_json'),
}
_ORDER = ('id', 'record_id,batch_no', 'batch_id,position')
_MEDIA = {'image': {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tif', '.tiff'},
          'video': {'.mp4', '.mov', '.avi', '.mkv', '.webm', '.m4v', '.wmv'}}


class BackupError(ValueError):
    """A message safe to present directly in the backup dialog."""


def _public(func):
    @wraps(func)
    def call(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except BackupError:
            raise
        except FileExistsError:
            raise BackupError('已存在同名文件，请换一个新的备份文件名。') from None
        except OSError:
            raise BackupError('无法读写备份，请检查文件、目录权限与可用磁盘空间。') from None
        except sqlite3.Error:
            raise BackupError('历史库不可用或写入失败，未替换原有记录。') from None
        except (TypeError, ValueError, KeyError, IndexError, OverflowError, RecursionError):
            raise BackupError('备份内容无效，请选择完整的谛听备份文件。') from None
    return call


def _require(condition, message='备份中的记录格式或关联无效。'):
    if not condition:
        raise BackupError(message)


def _text(value, limit=4096, *, required=False):
    _require(isinstance(value, str) and len(value) <= limit and '\0' not in value)
    _require(not required or value.strip())
    value.encode('utf-8')  # Reject unpaired surrogate escapes before SQLite sees them.


def _id(value):
    _text(value, 128, required=True)
    _require('/' not in value and '\\' not in value)


def _date(value):
    _text(value, 64, required=True)
    datetime.fromisoformat(value)


def _integer(value, minimum=0):
    _require(type(value) is int and minimum <= value < 2**63)


def _number(value):
    _require(type(value) in (int, float) and math.isfinite(value))


def _unique(pairs):
    result = dict(pairs)
    _require(len(pairs) == len(result), '备份含有重复字段。')
    return result


def _finite(value):
    number = float(value)
    _number(number)
    return number


def _json(text, expected=dict):
    # Bound pathological collections as well as the raw byte size per line.
    _require(isinstance(text, str) and text.count(',') <= 400_000
             and text.count('{') + text.count('[') <= 65_536, '单条备份数据过大或格式不正确。')
    value = json.loads(text, object_pairs_hook=_unique, parse_float=_finite, parse_constant=_finite)
    _require(isinstance(value, expected))
    return value


def _box(value):
    _require(isinstance(value, list) and len(value) == 4)
    for coordinate in value:
        _number(coordinate)


def _media_path(value):
    _text(value, 32767, required=True)
    source = PureWindowsPath(value) if PureWindowsPath(value).drive else PurePosixPath(value)
    _require(source.is_absolute() and not value.startswith(('//', '\\\\'))
             and '..' not in source.parts, '备份中的原片路径无效。')
    return source


def _faces(items, video):
    _require(isinstance(items, list) and len(items) <= 32)
    for face in items:
        _require(isinstance(face, dict))
        _integer(face['face_id'], 1)
        if face.get('track_id') is not None:
            _integer(face['track_id'])
        _text(face['decision'], 128, required=True)
        for key in ('score', 'threshold'):
            _number(face[key])
        _require(0 <= face['score'] <= 1)
        if video or face.get('bbox') is not None:
            _box(face['bbox'])
            x, y, right, bottom = face['bbox']
            _require(all(type(n) is int for n in face['bbox']) and
                     0 <= x < right and 0 <= y < bottom and (right-x)*(bottom-y) <= 80_000_000)
        if face.get('detected_bbox') is not None:
            _box(face['detected_bbox'])
        points = face.get('landmarks') or []
        _require(isinstance(points, list) and len(points) <= 5)
        for point in points:
            _require(isinstance(point, list) and len(point) == 2)
            for coordinate in point:
                _number(coordinate)
        quality = face.get('quality', {})
        _require(isinstance(quality, dict) and isinstance(quality.get('metrics', {}), dict))
        for metric in quality.get('metrics', {}).values():
            _number(metric)
        _require(isinstance(quality.get('issues', []), list))
        for issue in quality.get('issues', []):
            _text(issue)
        _text(quality.get('summary', ''))
        if face.get('heatmap') is not None:
            heatmap = face['heatmap']
            _require(isinstance(heatmap, dict))
            grid = heatmap['grid']
            _require(isinstance(grid, list) and 1 <= len(grid) <= 32)
            for line in grid:
                _require(isinstance(line, list) and 1 <= len(line) == len(grid[0]) <= 32)
                for value in line:
                    _number(value)
                    _require(0 <= value <= 1)


def _video_details(result):
    for key in ('legacy_baseline', 'temporal_review', 'review_policy'):
        record = result.get(key, {})
        _require(isinstance(record, dict))
        for name in ('score', 'threshold', 'max_gap_seconds'):
            if record.get(name) is not None:
                _number(record[name])
        if 'decision' in record:
            _text(record['decision'], 128, required=True)
    windows = result.get('review_windows', [])
    _require(isinstance(windows, list) and len(windows) <= 144)
    window_pairs = 0
    for window in windows:
        _require(isinstance(window, dict))
        for key in ('evidence_frames', 'track_ids'):
            indices = window.get(key, [])
            limit = 144 if key == 'evidence_frames' else 144 * 32
            _require(isinstance(indices, list) and len(indices) <= limit)
            for n in indices:
                _integer(n)
        window_pairs += len(window.get('evidence_frames', [])) * len(window.get('track_ids', []))
        _require(window_pairs <= 144 * 144 * 32)
        for key in ('start_seconds', 'end_seconds', 'peak_score'):
            if key in window:
                _number(window[key])
    total = 0
    observations = result.get('observations', [])
    _require(isinstance(observations, list) and len(observations) <= 144)
    for row in observations:
        _require(isinstance(row, dict))
        for key in ('detected_faces', 'unanalysed_faces'):
            _integer(row.get(key, 0))
        _integer(row['frame_index'])
        if row.get('seconds') is not None:
            _number(row['seconds'])
        _faces(row['faces'], True)
        total += len(row['faces'])
    return total


def _result(payload, kind, source):
    result = _json(payload)
    _require(result.keys() & {'media_type', 'task', 'score', 'decision', 'results', 'face_results',
                              'faces', 'observations'} and result.get('media_type', kind) == kind)
    if 'path' in result:
        # Permit only case aliases on Windows or a known historical data-root
        # migration. This translation never follows or opens either media path.
        actual = _media_path(result['path'])
        _require(actual == source or resolve_data_path(str(actual)) == resolve_data_path(str(source)),
                 '原片路径与检测结果不匹配。')
    if 'source_signature' in result:
        signature = result['source_signature']
        _require(isinstance(signature, dict) and result.get('media_type') == kind)
        _integer(signature['size'])
        _integer(signature['mtime_ns'], -(2**63))
    for key in ('faces', 'sampled_frames', 'detected_faces', 'unanalysed_faces'):
        if key in result:
            _integer(result[key])
    for key in ('score', 'threshold', 'fps', 'duration_seconds'):
        if result.get(key) is not None:
            _number(result[key])
    if 'decision' in result:
        _text(result['decision'], 128, required=True)
    if 'errors' in result:
        _require(isinstance(result['errors'], dict) and all(isinstance(msg, str) for msg in result['errors'].values()))
    if kind == 'video':
        return _video_details(result)
    branches = result.get('results', {})
    _require(isinstance(branches, dict) and set(branches) <= {'generation', 'manipulation'})
    _faces(result.get('face_results', []), False)
    total = 0 if branches else len(result.get('face_results', []))
    for branch in branches.values():
        _require(isinstance(branch, dict))
        _text(branch['decision'], 128, required=True)
        _faces(branch.get('face_results', []), False)
        total += len(branch.get('face_results', []))
    return total


def _note(row, kind, total):
    note = _json(row['payload_json'])
    _require(note['id'] == row['id'] and note['status'] == row['status'] and note['title'] == row['title'])
    _require(row['status'] in ('pending', 'verified', 'insufficient'))
    _text(row['title'], required=True)
    _require(note['kind'] in ('feedback', 'manual', 'interval', 'region'))
    _text(note['opinion'], required=True)
    _text(note.get('task', ''))
    _text(note.get('reason', ''), 500)
    _require(note['status'] != 'verified' or note.get('reason', '').strip())
    for key in ('created', 'updated'):
        if key in note:
            _date(note[key])
    for key in ('detail', 'frame'):
        _integer(note[key], -1)
    _require(note['detail'] < total and (note['frame'] >= 0) == (kind == 'video'))
    if note.get('detected_bbox') is not None:
        _box(note['detected_bbox'])
    rect = note.get('rect', {})
    _require(isinstance(rect, dict))
    if rect or note.get('kind') in ('manual', 'region'):
        _require(set(rect) == {'x', 'y', 'w', 'h'})
        for value in rect.values():
            _number(value)
        _require(0 <= rect['x'] < rect['x'] + rect['w'] <= 1.000001 and
                 0 <= rect['y'] < rect['y'] + rect['h'] <= 1.000001)
    for key in ('start', 'end'):
        _number(note.get(key, -1))
    if note.get('kind') == 'interval':
        _require(kind == 'video' and 0 <= note['start'] < note['end'])
    case = note.get('case', {})
    _require(isinstance(case, dict))
    for key in ('source', 'scene', 'group', 'issue', 'stage', 'pool'):
        _text(case.get(key, ''))
    for key in ('allowEval', 'allowTrain'):
        _require(type(case.get(key, False)) is bool)
    second = case.get('second', {})
    _require(isinstance(second, dict))
    for key in ('opinion', 'reason'):
        _text(second.get(key, ''))
    if 'supplement' in note:
        extra = note['supplement']
        _require(isinstance(extra, dict) and extra['kind'] == note['kind'])
        if extra['kind'] == 'region':
            _require(isinstance(extra['markers'], list))
        else:
            _require(extra['kind'] == 'interval' and isinstance(extra['observations'], list)
                     and len(extra['observations']) <= 192)
            for sample in extra['observations']:
                _require(isinstance(sample, dict) and type(sample['added']) is bool)
                _integer(sample['frame_index'])
                _number(sample['seconds'])
                _faces(sample['faces'], True)


class _Index:
    """Retain links and counts only. Never hold all predictions in memory."""

    def __init__(self):
        self.records, self.batches, self.notes = {}, {}, set()
        self.batch_numbers, self.positions = Counter(), Counter()
        self.total = 0
        self.favorites = 0
        self.current = set()

    def accept(self, table, row):
        _require(table in _TABLES and isinstance(row, dict) and row.keys() == set(_TABLES[table]))
        self.total += 1
        _require(self.total <= MAX_ROWS, '备份记录数超过上限。')
        if table == 'records':
            key, path, kind = row['id'], row['file_path'], row['kind']
            _id(key)
            _require(key not in self.records and kind in _MEDIA)
            source = _media_path(path)
            _require(source.name == row['file_name'] and source.suffix.lower() in _MEDIA[kind],
                     '原片路径与媒体类型不匹配。')
            _date(row['created_at'])
            _text(row['metadata'])
            _text(row['category'], 30)
            _require(row['category'] == row['category'].strip() and all(
                c.isprintable() and c not in '/\\<>' for c in row['category']))
            _integer(row['favorite'])
            _require(row['favorite'] <= 1 and row['status'] in
                     ('pending', 'running', 'cancelled', 'failed', 'completed', 'partial'))
            self.favorites += row['favorite']
            payload = row['result_json']
            self.records[key] = kind, source, _result(payload, kind, source) if payload is not None else None
        elif table == 'detection_batches':
            key, record = row['batch_id'], row['record_id']
            _id(key)
            _integer(row['batch_no'], 1)
            _require(key not in self.batches and record in self.records and record not in self.current)
            self.batch_numbers[record] += 1
            _require(row['batch_no'] == self.batch_numbers[record])
            _date(row['created_at'])
            _require(row['status'] in ('completed', 'partial', 'failed', 'cancelled', 'running'))
            keys = _json(row['read_keys_json'], list)
            for item in keys:
                _text(item, required=True)
            _require(len(keys) == len(set(keys)))
            kind, source, total = self.records[record]
            _require(total is not None)
            if row['archived_json'] is None:
                self.current.add(record)
            else:
                total = _result(row['archived_json'], kind, source)
            self.batches[key] = kind, total
        else:
            key = row['batch_id']
            pair = key, row['id']
            _id(row['id'])
            _integer(row['position'])
            _require(pair not in self.notes and key in self.batches and row['position'] == self.positions[key])
            _note(row, *self.batches[key])
            self.notes.add(pair)
            self.positions[key] += 1

    def summary(self):
        _require(self.current == {key for key, (_, _, total) in self.records.items() if total is not None},
                 '备份缺少当前检测批次。')
        return dict(records=len(self.records), batches=len(self.batches),
                    reviews=len(self.notes), favorites=self.favorites)


def _line(value):
    line = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode() + b'\n'
    _require(len(line) <= MAX_LINE, '单条记录超过备份大小上限。')
    return line


def _write(database, stream):
    created = datetime.now(TZ).isoformat(timespec='seconds')
    digest = hashlib.sha256()
    index = _Index()

    def emit(value):
        line = _line(value)
        _require(stream.tell() + len(line) <= MAX_BYTES, '备份大小超过上限。')
        stream.write(line)
        digest.update(line)

    emit(dict(format=FORMAT, version=VERSION, created=created))
    for (table, fields), order in zip(_TABLES.items(), _ORDER):
        for record in database.execute(f"SELECT {','.join(fields)} FROM {table} ORDER BY {order}"):
            row = dict(record)
            index.accept(table, row)
            emit(dict(table=table, row=row))
    summary = index.summary()
    emit(dict(checksum=digest.hexdigest()))
    stream.flush()
    os.fsync(stream.fileno())
    return dict(created=created, sha256=digest.hexdigest(), **summary)


def _read(stream, database=None):
    """Validate on both preview and import, including bytes read during import."""
    stream.seek(0)
    _require(0 < os.fstat(stream.fileno()).st_size <= MAX_BYTES, '备份为空或超过大小上限。')
    index = _Index()
    digest = hashlib.sha256()
    header = None
    inserts = {name: f"INSERT INTO {name} ({','.join(fields)}) VALUES ({','.join('?' for _ in fields)})"
               for name, fields in _TABLES.items()}
    while True:
        line = stream.readline(MAX_LINE + 1)
        _require(line.endswith(b'\n') and len(line) <= MAX_LINE and stream.tell() <= MAX_BYTES,
                 '备份不完整或超过大小上限。')
        item = _json(line.decode('utf-8'))
        if header is None:
            _require(set(item) == {'format', 'version', 'created'} and item['format'] == FORMAT,
                     '请选择谛听的历史备份文件。')
            _require(type(item['version']) is int and item['version'] == VERSION, '不支持此备份版本。')
            _date(item['created'])
            header = item
        elif 'checksum' in item:
            _require(item == dict(checksum=digest.hexdigest()) and not stream.read(1),
                     '备份校验失败，文件可能已损坏或被修改。')
            digest.update(line)
            return dict(created=header['created'], sha256=digest.hexdigest(), **index.summary())
        else:
            _require(set(item) == {'table', 'row'})
            table, row = item['table'], item['row']
            index.accept(table, row)
            if database is not None:
                database.execute(inserts[table], tuple(row[field] for field in _TABLES[table]))
        digest.update(line)


def _snapshot(database, path):
    _require(path.suffix.lower() == '.fgbackup' and ':' not in path.name, '请使用 .fgbackup 扩展名。')
    # Exclusive create protects existing exports, links and unrelated files.
    def exclusive(name, flags):
        return os.open(name, flags, 0o600)

    with open(path, 'x+b', opener=exclusive) as stream:
        identity = os.fstat(stream.fileno())
        try:
            info = _write(database, stream)
            _require(info == _read(stream), '备份写入后校验失败。')
        except BaseException:
            stream.close()
            if path.is_file() and os.path.samestat(identity, path.stat()):
                path.unlink()
            raise
    return dict(path=str(path), **info)


@_public
def create_backup(history, path):
    """Export a single consistent database snapshot to a new file."""
    with history.connect() as database:
        database.execute('BEGIN')
        return _snapshot(database, Path(path).absolute())


@_public
def preview_backup(path):
    """Return counts and a file digest, without opening any database or media."""
    path = Path(path).absolute()
    _require(path.is_file(), '备份文件不存在或不可读取。')
    with path.open('rb') as stream:
        return dict(path=str(path), **_read(stream))


@_public
def restore_backup(history, path, expected_sha256):
    """Restore only the exact previewed bytes, preserving a verified rescue copy."""
    path = Path(path).absolute()
    _require(path.is_file(), '备份文件不存在或不可读取。')
    changed = '备份与预览时不一致，请重新选择并确认。'
    with path.open('rb') as stream:
        before = _read(stream)
        _require(before['sha256'] == expected_sha256, changed)
        with history.connect() as database:
            # Hold the writer lock across the rescue snapshot and replacement.
            database.execute('BEGIN IMMEDIATE')
            stamp = datetime.now(TZ).strftime('%Y%m%d-%H%M%S')
            safety = Path(history.path).absolute().with_name(
                f'before-restore-{stamp}-{uuid4().hex[:12]}.fgbackup')
            _snapshot(database, safety)
            # A checkpoint belongs only to the local history, even if restored IDs match.
            database.execute('DELETE FROM review_round')
            for table in reversed(_TABLES):
                database.execute(f'DELETE FROM {table}')
            restored = _read(stream, database)
            _require(restored == before, changed)
            _require(database.execute('PRAGMA foreign_key_check').fetchone() is None,
                     '恢复时发现历史记录关联异常。')
    return dict(path=str(path), safety_path=str(safety), **restored)
