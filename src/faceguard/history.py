"""Local history with independent detection batches, review notes and read state."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import json
from uuid import uuid4


def _now():
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='microseconds')


def _encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def _prune_round(database):
    """Keep missing entries for the summary while at least one original note survives."""
    # Test the composite note key, not just the ID (which can recur in another batch).
    return database.execute('''DELETE FROM review_round WHERE NOT EXISTS (
        SELECT 1 FROM json_each(CASE WHEN json_valid(actions_json) THEN actions_json ELSE '{}' END) AS item
        JOIN review_notes AS note
          ON note.batch_id = substr(item.key, 1, instr(item.key, '/') - 1)
         AND note.id = substr(item.key, instr(item.key, '/') + 1)
    )''').rowcount


def _validate_round(state):
    if not isinstance(state, dict):
        raise ValueError('本轮复核进度格式无效。')
    token, started = state.get('token'), state.get('started')
    actions, current = state.get('actions'), state.get('current')
    if (not isinstance(token, str) or not token.strip()
            or not isinstance(started, str) or not started.strip()
            or not isinstance(actions, dict) or not actions
            or not isinstance(current, str) or (current and current not in actions)):
        raise ValueError('本轮复核版本、时间或位置无效。')
    for key, action in actions.items():
        if (not isinstance(key, str) or not key.isprintable() or key.count('/') != 1
                or not all(part.strip() for part in key.split('/')) or '\\' in key
                or action not in (None, 'pending', 'verified', 'insufficient', 'skipped')):
            raise ValueError('本轮复核编号或操作无效。')


def _ordered_actions(pairs):
    # A duplicate would otherwise silently replace a verdict while keeping its old position.
    actions = dict(pairs)
    if len(actions) != len(pairs):
        raise ValueError('本轮复核编号重复。')
    return actions


def _write_round(database, state, expected_token):
    """The caller holds a write transaction across this check and any opinion edit."""
    row = database.execute('SELECT token FROM review_round WHERE singleton=1').fetchone()
    if (row['token'] if row else '') != expected_token:
        raise ValueError('本轮复核进度已变化，请刷新后再试。')
    if state is None:
        database.execute('DELETE FROM review_round')
        return
    _validate_round(state)
    if state['token'] == expected_token:
        raise ValueError('本轮复核进度未更新版本。')
    # Persist only the explicit fields. Python's JSON encoder/decoder retain insertion order.
    database.execute('''INSERT OR REPLACE INTO review_round
        (singleton, token, actions_json, current, started) VALUES (1, ?, ?, ?, ?)''',
        (state['token'], _encode(state['actions']), state['current'], state['started']))
    if _prune_round(database):
        raise ValueError('本轮关联的复核意见已全部删除，请刷新后再试。')


class HistoryStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as database:
            database.execute('''CREATE TABLE IF NOT EXISTS records (
                id TEXT PRIMARY KEY, file_path TEXT NOT NULL, file_name TEXT NOT NULL,
                kind TEXT NOT NULL, metadata TEXT NOT NULL, created_at TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
            )''')
            columns = {row['name'] for row in database.execute('PRAGMA table_info(records)')}
            if 'result_json' not in columns:
                database.execute('ALTER TABLE records ADD COLUMN result_json TEXT')
            if 'favorite' not in columns:
                database.execute('ALTER TABLE records ADD COLUMN favorite INTEGER NOT NULL DEFAULT 0')
            if 'category' not in columns:
                database.execute("ALTER TABLE records ADD COLUMN category TEXT NOT NULL DEFAULT ''")
            # records.result_json always holds the latest result, so existing readers
            # still work. Only a successful retest moves its payload into the archive.
            database.execute('''CREATE TABLE IF NOT EXISTS detection_batches (
                batch_id TEXT PRIMARY KEY,
                record_id TEXT NOT NULL REFERENCES records(id) ON DELETE CASCADE,
                batch_no INTEGER NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL,
                archived_json TEXT, read_keys_json TEXT NOT NULL DEFAULT '[]',
                UNIQUE(record_id, batch_no)
            )''')
            database.execute('''CREATE UNIQUE INDEX IF NOT EXISTS current_batch
                ON detection_batches(record_id) WHERE archived_json IS NULL''')
            database.execute('''CREATE TABLE IF NOT EXISTS review_notes (
                batch_id TEXT NOT NULL REFERENCES detection_batches(batch_id) ON DELETE CASCADE,
                id TEXT NOT NULL, position INTEGER NOT NULL, status TEXT NOT NULL, title TEXT NOT NULL,
                payload_json TEXT NOT NULL, PRIMARY KEY(batch_id, id)
            )''')
            database.execute('''CREATE TABLE IF NOT EXISTS review_round (
                singleton INTEGER PRIMARY KEY CHECK(singleton = 1), token TEXT NOT NULL,
                actions_json TEXT NOT NULL, current TEXT NOT NULL, started TEXT NOT NULL
            )''')
            # Migrate legacy completed results in place, without parsing or changing them.
            database.execute('''INSERT INTO detection_batches(batch_id, record_id, batch_no, created_at, status)
                SELECT lower(hex(randomblob(16))), id, 1, created_at, status FROM records
                WHERE result_json IS NOT NULL AND NOT EXISTS
                    (SELECT 1 FROM detection_batches WHERE record_id = records.id)''')

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute('PRAGMA foreign_keys = ON')
            with connection:
                yield connection
        finally:
            connection.close()

    def add(self, path, kind, metadata):
        path = Path(path).resolve()
        identifier = uuid4().hex
        created = _now()
        with self.connect() as database:
            database.execute('INSERT INTO records (id, file_path, file_name, kind, metadata, created_at, status) VALUES (?, ?, ?, ?, ?, ?, ?)',
                             (identifier, str(path), path.name, kind, metadata, created, 'pending'))
        return identifier

    def list(self):
        """One row per batch, or one row for an import without a result."""
        with self.connect() as database:
            records = [dict(row) for row in database.execute('''
                SELECT r.id,r.file_path,r.file_name,r.kind,r.metadata,r.created_at,
                    r.favorite,r.category,COALESCE(b.status,'') AS batch_status,
                    CASE WHEN b.archived_json IS NULL THEN r.status ELSE b.status END AS status,
                    COALESCE(b.batch_id,'') AS batch_id, COALESCE(b.batch_no,0) AS batch_no,
                    COALESCE(b.created_at,r.created_at) AS batch_time
                FROM records r LEFT JOIN detection_batches b ON b.record_id = r.id
                ORDER BY batch_time DESC, batch_no DESC, r.id DESC''')]
            summaries = {}
            for note in database.execute('SELECT batch_id,id,status,title FROM review_notes ORDER BY batch_id,position'):
                summaries.setdefault(note['batch_id'], []).append(
                    dict(id=note['id'], status=note['status'], title=note['title']))
        for record in records:
            record['display_time'] = datetime.fromisoformat(record['batch_time']).strftime('%Y-%m-%d %H:%M:%S')
            record['reviews'] = summaries.get(record['batch_id'], [])
        return records

    def get(self, identifier, batch_id=''):
        with self.connect() as database:
            row = database.execute('''
                SELECT r.id,r.file_path,r.file_name,r.kind,r.metadata,r.created_at,
                    r.favorite,r.category,COALESCE(b.status,'') AS batch_status,
                    COALESCE(b.created_at,r.created_at) AS batch_time,
                    CASE WHEN b.archived_json IS NULL THEN r.status ELSE b.status END AS status,
                    COALESCE(b.batch_id,'') AS batch_id, COALESCE(b.batch_no,0) AS batch_no,
                    COALESCE(b.archived_json,r.result_json) AS result_json, b.read_keys_json
                FROM records r LEFT JOIN detection_batches b ON b.record_id = r.id
                WHERE r.id = ? AND (? = '' OR b.batch_id = ?) ORDER BY b.batch_no DESC LIMIT 1''',
                (identifier, batch_id, batch_id)).fetchone()
            if row is None:
                return None
            record = dict(row)
            record['read_keys'] = json.loads(record.pop('read_keys_json') or '[]')
            record['reviews'] = [json.loads(note[0]) for note in database.execute(
                'SELECT payload_json FROM review_notes WHERE batch_id=? ORDER BY position', (row['batch_id'],))]
            return record

    def set_favorite(self, identifier, favorite):
        with self.connect() as database:
            result = database.execute('UPDATE records SET favorite=? WHERE id=?',
                                      (int(bool(favorite)), identifier))
            return bool(result.rowcount)

    def set_category(self, identifier, category):
        if len(category.strip()) > 30 or any(c in '/\\<>' or not c.isprintable() for c in category):
            raise ValueError('分类限 30 个字，请勿填写路径、尖括号或换行符。')
        with self.connect() as database:
            result = database.execute('UPDATE records SET category=? WHERE id=?', (category.strip(), identifier))
            return bool(result.rowcount)

    def set_result(self, identifier, result=None, status='completed', *, new_batch=False, batch_id=''):
        """Persist a successful detection or update a cache in the specified batch."""
        payload = _encode(result) if result is not None else None
        with self.connect() as database:
            if payload is None or status not in ('completed', 'partial'):
                database.execute('UPDATE records SET status=? WHERE id=?', (status, identifier))
                return ''
            database.execute('BEGIN IMMEDIATE')
            current = database.execute('''SELECT b.batch_id, b.batch_no FROM records r
                LEFT JOIN detection_batches b ON b.record_id=r.id AND b.archived_json IS NULL
                WHERE r.id=?''', (identifier,)).fetchone()
            if current is None:
                return ''
            if not new_batch and batch_id and batch_id != current['batch_id']:
                cursor = database.execute('''UPDATE detection_batches SET archived_json=?
                    WHERE record_id=? AND batch_id=? AND archived_json IS NOT NULL''',
                    (payload, identifier, batch_id))
                return batch_id if cursor.rowcount else ''
            if new_batch or not current['batch_id']:
                if current['batch_id']:
                    database.execute('''UPDATE detection_batches
                        SET archived_json=(SELECT result_json FROM records WHERE id=?) WHERE batch_id=?''',
                        (identifier, current['batch_id']))
                batch_id = uuid4().hex
                database.execute('''INSERT INTO detection_batches(batch_id,record_id,batch_no,created_at,status)
                    VALUES(?,?,?,?,?)''', (batch_id, identifier, (current['batch_no'] or 0) + 1, _now(), status))
                database.execute('UPDATE records SET result_json=?, status=? WHERE id=?', (payload, status, identifier))
            else:
                batch_id = current['batch_id']
                database.execute('UPDATE records SET result_json=? WHERE id=?', (payload, identifier))
            return batch_id

    def set_reviews(self, identifier, batch_id, reviews, *, expected=None):
        """Replace one batch. Interactive edits and undo must match the snapshot read."""
        rows = []
        for i, note in enumerate(reviews):
            if not isinstance(note.get('id'), str) or not note['id']:
                raise ValueError('复核意见缺少编号。')
            if note.get('status') not in ('pending', 'verified', 'insufficient'):
                raise ValueError('复核意见状态无效。')
            rows.append((batch_id, note['id'], i, note['status'], note.get('title') or '复核意见', _encode(note)))
        with self.connect() as database:
            database.execute('BEGIN IMMEDIATE')
            if database.execute('SELECT 1 FROM detection_batches WHERE record_id=? AND batch_id=?',
                                (identifier, batch_id)).fetchone() is None:
                return False
            if expected is not None:
                # Check inside the write transaction, including order, case permissions
                # and supplements. An empty snapshot also guards against concurrent adds.
                current = [json.loads(row[0]) for row in database.execute(
                    'SELECT payload_json FROM review_notes WHERE batch_id=? ORDER BY position', (batch_id,))]
                if current != list(expected):
                    raise ValueError('本批次意见已变化。请先复制草稿，再从历史记录重新打开该批次。')
            database.execute('DELETE FROM review_notes WHERE batch_id=?', (batch_id,))
            database.executemany('''INSERT INTO review_notes(batch_id,id,position,status,title,payload_json)
                VALUES(?,?,?,?,?,?)''', rows)
            _prune_round(database)
            return True

    def set_read_keys(self, identifier, batch_id, keys):
        keys = list(dict.fromkeys(keys))
        if any(not isinstance(key, str) or not key for key in keys):
            raise ValueError('视频已读标记无效。')
        with self.connect() as database:
            cursor = database.execute('UPDATE detection_batches SET read_keys_json=? WHERE record_id=? AND batch_id=?',
                                      (_encode(keys), identifier, batch_id))
            return bool(cursor.rowcount)

    def case_entries(self):
        """Read notes across batches without selecting original paths, predictions or maps."""
        with self.connect() as database:
            for row in database.execute('''
                    SELECT r.id AS record_id, r.file_name, r.kind, b.batch_id, b.batch_no,
                           DENSE_RANK() OVER (ORDER BY r.file_path COLLATE NOCASE) AS origin,
                           b.created_at, n.payload_json
                    FROM review_notes n JOIN detection_batches b ON n.batch_id=b.batch_id
                    JOIN records r ON b.record_id=r.id
                    ORDER BY b.created_at DESC, b.batch_no DESC, n.position DESC'''):
                entry = dict(row)
                note = json.loads(entry.pop('payload_json'))
                note.pop('supplement', None)
                yield entry, note

    def case_source(self, identifier, batch_id, note_id):
        """Fetch only this opinion's source and batch signature, never the latest by default."""
        with self.connect() as database:
            row = database.execute('''
                SELECT r.file_path, json_extract(COALESCE(b.archived_json,r.result_json),
                                                 '$.source_signature') AS signature
                FROM review_notes n JOIN detection_batches b ON b.batch_id=n.batch_id
                JOIN records r ON r.id=b.record_id
                WHERE r.id=? AND b.batch_id=? AND n.id=?''',
                (identifier, batch_id, note_id)).fetchone()
        if row is None or not row['signature']:
            raise ValueError('找不到原意见或文件版本。')
        return row['file_path'], json.loads(row['signature'])

    def load_round(self):
        with self.connect() as database:
            row = database.execute('''SELECT token, actions_json, current, started
                FROM review_round WHERE singleton=1''').fetchone()
        if row is None:
            return None
        try:
            actions = json.loads(row['actions_json'], object_pairs_hook=_ordered_actions)
        except (ValueError, TypeError, RecursionError):
            raise ValueError('本轮复核进度已损坏，无法继续。') from None
        state = dict(token=row['token'], actions=actions, current=row['current'], started=row['started'])
        _validate_round(state)
        return state

    def store_round(self, state, expected_token):
        """Compare and swap the sole local checkpoint, or remove it with state=None."""
        with self.connect() as database:
            database.execute('BEGIN IMMEDIATE')
            _write_round(database, state, expected_token)

    def update_case(self, identifier, batch_id, previous, metadata, status, reason, *, round_change=None):
        """Patch one existing opinion atomically. Never reinsert a deleted entry."""
        with self.connect() as database:
            database.execute('BEGIN IMMEDIATE')
            row = database.execute('''SELECT n.payload_json FROM review_notes n
                JOIN detection_batches b ON n.batch_id=b.batch_id
                WHERE b.record_id=? AND n.batch_id=? AND n.id=?''',
                (identifier, batch_id, previous['id'])).fetchone()
            if row is None:
                raise ValueError('该记录已删除，请重新选择。')
            note = json.loads(row['payload_json'])
            if {k: v for k, v in note.items() if k != 'supplement'} != previous:
                raise ValueError('复核意见已变化，请刷新后再保存。')
            note.update(case=metadata, status=status, reason=reason, updated=_now())
            database.execute('UPDATE review_notes SET status=?, payload_json=? WHERE batch_id=? AND id=?',
                             (status, _encode(note), batch_id, note['id']))
            if round_change is not None:
                _write_round(database, *round_change)
            return note

    def delete(self, identifier):
        with self.connect() as database:
            database.execute('DELETE FROM records WHERE id = ?', (identifier,))
            _prune_round(database)

    def clear(self):
        with self.connect() as database:
            database.execute('DELETE FROM records')
            database.execute('DELETE FROM review_round')
