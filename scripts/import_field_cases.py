"""Validate a JSONL field run and optionally append it to FaceGuard's history.

Each line contains sample_id, an absolute path, a complete result with source_signature
and an ordered notes list. No media are copied. The default is a read-only preview.
"""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import sys
from uuid import NAMESPACE_URL, uuid4, uuid5

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from faceguard.app import PHOTOS, VIDEOS
from faceguard.cases import LABELS, case_metadata
from faceguard.detection import detail_records
from faceguard.history import HistoryStore
from faceguard.review import ReviewSession, _rect


WORK_ID = 'faceguard:field-cases:v1'
BEIJING = timezone(timedelta(hours=8))


def record_id(sample_id):
    return uuid5(NAMESPACE_URL, f'{WORK_ID}:record:{sample_id}').hex


def batch_id(sample_id):
    return uuid5(NAMESPACE_URL, f'{WORK_ID}:batch:{sample_id}').hex


def note_id(sample_id, index):
    return uuid5(NAMESPACE_URL, f'{WORK_ID}:note:{index}:{sample_id}').hex


def live_database():
    """Use the same application identity and Qt location as faceguard.app.main."""
    from PySide6.QtCore import QCoreApplication, QStandardPaths
    app = QCoreApplication.instance() or QCoreApplication(['run_app.py'])
    name, org = app.applicationName(), app.organizationName()
    try:
        app.setApplicationName('谛听 · FaceGuard')
        app.setOrganizationName('FaceGuard')
        base = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    finally:
        app.setApplicationName(name)
        app.setOrganizationName(org)
    path = Path(base) / 'history.sqlite3'
    if not path.is_absolute() or '#!sandbox' in str(path).casefold() or not path.is_file():
        raise ValueError('未找到正式应用已使用的历史库，请在运行应用的同一用户环境中执行。')
    return path


class _ImportHistory(HistoryStore):
    """Run the application's own schema migration inside our single transaction."""
    def __init__(self, path, connection):
        self.connection = connection
        super().__init__(path)

    @contextmanager
    def connect(self):
        yield self.connection


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def _check_source(path, result):
    if not path.is_absolute() or not path.is_file():
        raise ValueError('需要可读取的原片绝对路径。')
    stat = path.stat()
    if result.get('source_signature') != dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns):
        raise ValueError('原片版本与检测结果不一致。')
    if result.get('path') and Path(result['path']).resolve() != path.resolve():
        raise ValueError('原片路径与检测结果不一致。')
    kind = result.get('media_type')
    suffix = path.suffix.lower()
    if suffix not in {'image': PHOTOS, 'video': VIDEOS}.get(kind, ()):
        raise ValueError('原片格式与检测结果不一致。')
    return f'{stat.st_size / 1024 / 1024:.2f} MB  ·  {suffix[1:].upper()}'


def _prepare_note(raw, sample, index, created, result, details):
    note = dict(raw)
    note.setdefault('id', note_id(sample, index))
    note.setdefault('created', created)
    note.setdefault('status', 'pending')
    note.setdefault('reason', '')
    note.setdefault('kind', 'feedback')
    note.setdefault('opinion', '不确定')
    note.setdefault('title', note['opinion'])
    note.setdefault('start', -1)
    note.setdefault('end', -1)
    note.setdefault('rect', {})
    if any(not isinstance(note[k], str) or not note[k].strip() for k in ('id', 'title', 'created', 'opinion')):
        raise ValueError('意见缺少编号、时间、标题或内容。')
    if not isinstance(note['reason'], str) or ReviewSession._validation(note['status'], note['reason']):
        raise ValueError('核实状态或依据无效。')
    detail = note.setdefault('detail', -1)
    if type(detail) is not int or not -1 <= detail < len(details):
        raise ValueError('检测项目索引越界。')
    target = details[detail] if detail >= 0 else {}
    frame = note.setdefault('frame', target.get('frame_index', -1))
    video = result['media_type'] == 'video'
    if type(frame) is not int or (frame < 0 if video else frame != -1):
        raise ValueError('照片或视频帧号无效。')
    if video and result.get('duration_seconds') and result.get('fps'):
        if frame >= round(result['duration_seconds'] * result['fps']):
            raise ValueError('视频帧号超出时长。')
    if target:
        if frame != target['frame_index'] or note.get('face_id', target['face_id']) != target['face_id']:
            raise ValueError('意见与人脸或帧号不对应。')
        if note.get('task', target['task']) not in (target['task'], 'location'):
            raise ValueError('意见与检测任务不对应。')
        note.setdefault('task', target['task'])
        note.setdefault('face_id', target['face_id'])
        note.setdefault('detected_bbox', target.get('detected_bbox'))
    if note['kind'] not in ('feedback', 'manual', 'interval', 'region'):
        raise ValueError('未知复核意见类型。')
    note['rect'] = _rect(note['rect'])
    if note['kind'] in ('manual', 'region') and (not note['rect'] or detail != -1):
        raise ValueError('人工区域需要独立有效的归一化坐标。')
    if note['kind'] == 'interval' and not (video and detail == -1 and
            0 <= note['start'] < note['end'] <= (result.get('duration_seconds') or 0) + 1e-6):
        raise ValueError('视频区间无效。')
    case = note.setdefault('case', {})
    if 'issue' in note:
        case.setdefault('issue', note['issue'])
    for key in ('issue', 'stage', 'pool'):
        if key in case and case[key] not in LABELS[key]:
            raise ValueError('案例标签或用途无效。')
    if any(type(case.get(k, False)) is not bool for k in ('allowEval', 'allowTrain')):
        raise ValueError('用途许可须分别为布尔值。')
    if any(not isinstance(case.get(k, ''), str) for k in ('scene', 'source', 'group')):
        raise ValueError('场景、来源与同源组须为文本。')
    case.update(case_metadata(note))
    return note


def _plan(source, db):
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='records'").fetchone()
    seen, items, skipped = set(), [], 0
    with source.open('r', encoding='utf-8-sig') as stream:
        for number, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
                sample = row['sample_id']
                if not isinstance(sample, str) or not sample.strip() or sample in seen:
                    raise ValueError('样本编号为空或重复。')
                seen.add(sample)
                if exists and db.execute('SELECT 1 FROM records WHERE id=?', (record_id(sample),)).fetchone():
                    skipped += 1
                    continue
                path, result = Path(row['path']), row['result']
                metadata = _check_source(path, result)
                details = detail_records(result)
                created = datetime.now(BEIJING).isoformat(timespec='microseconds')
                if not isinstance(row['notes'], list):
                    raise ValueError('意见必须是列表。')
                notes = [_prepare_note(n, sample, i, created, result, details) for i, n in enumerate(row['notes'])]
                if len({n['id'] for n in notes}) != len(notes):
                    raise ValueError('同批意见编号重复。')
                items.append(dict(sample=sample, path=path, result=result, metadata=metadata,
                                  created=created, notes=notes))
                _json([result, notes])
            except (OSError, KeyError, TypeError, AttributeError, OverflowError, IndexError, json.JSONDecodeError):
                raise ValueError(f'第 {number} 行格式、检测结果或原件无效。') from None
            except ValueError as error:
                raise ValueError(f'第 {number} 行：{error}') from None
    if not seen:
        raise ValueError('输入没有样本。')
    return items, skipped


def _insert(db, item):
    path, result, sample = item['path'], item['result'], item['sample']
    _check_source(path, result)
    identifier, batch = record_id(sample), batch_id(sample)
    status = 'partial' if result.get('errors') else 'completed'
    db.execute('''INSERT INTO records(id,file_path,file_name,kind,metadata,created_at,status,result_json)
                  VALUES(?,?,?,?,?,?,?,?)''',
               (identifier, str(path), path.name, result['media_type'], item['metadata'],
                item['created'], status, _json(result)))
    db.execute('''INSERT INTO detection_batches(batch_id,record_id,batch_no,created_at,status)
                  VALUES(?,?,1,?,?)''', (batch, identifier, item['created'], status))
    db.executemany('''INSERT INTO review_notes(batch_id,id,position,status,title,payload_json)
                      VALUES(?,?,?,?,?,?)''',
                   [(batch, n['id'], i, n['status'], n['title'], _json(n)) for i, n in enumerate(item['notes'])])


def _backup(path, directory):
    if not directory or not directory.is_absolute() or directory.resolve().is_relative_to(ROOT):
        raise ValueError('请用 --backup-dir 指定项目目录外的绝对备份路径。')
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / ('history-before-' + datetime.now(BEIJING).strftime('%Y%m%d-%H%M%S-')
                          + uuid4().hex[:12] + '.sqlite3')
    target.touch(mode=0o600, exist_ok=False)
    # A second read connection snapshots the committed state while our writer
    # holds a RESERVED lock. Backing up the writer itself could deadlock.
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as source, \
            closing(sqlite3.connect(target)) as destination:
        source.backup(destination)
        if destination.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('备份完整性检查失败，未写入原库。')
    return target.name


def import_cases(source, database, *, apply=False, backup_dir=None):
    source, path = Path(source).resolve(), Path(database).resolve()
    present = path.is_file()
    if not apply and present:
        connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)
    elif apply:
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path)
    else:
        connection = sqlite3.connect(':memory:')
    with closing(connection) as db, db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('BEGIN IMMEDIATE' if apply else 'BEGIN')
        items, skipped = _plan(source, db)
        summary = dict(mode='apply' if apply else 'dry-run', samples=len(items) + skipped, skipped=skipped,
                       new_records=len(items), new_batches=len(items), new_notes=sum(len(r['notes']) for r in items))
        if apply and items:
            if present:
                summary['backup'] = _backup(path, Path(backup_dir) if backup_dir else None)
            _ImportHistory(path, db)
            for item in items:
                _insert(db, item)
            if db.execute('PRAGMA foreign_key_check').fetchone() or db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise ValueError('导入后完整性检查失败，已回滚。')
        return summary


def main():
    parser = argparse.ArgumentParser(description='校验并追加本地实测案例，默认只读预演。')
    parser.add_argument('--input', type=Path, required=True, help='每行一件实测样本的 JSONL')
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument('--database', type=Path, help='指定试验数据库')
    target.add_argument('--live', action='store_true', help='选择当前用户正式应用已有的历史库')
    parser.add_argument('--backup-dir', type=Path, help='项目以外的绝对备份目录，写已有库时必填')
    parser.add_argument('--apply', action='store_true', help='备份后提交，默认仅校验')
    args = parser.parse_args()
    try:
        database = live_database() if args.live else args.database
        summary = import_cases(args.input, database, apply=args.apply, backup_dir=args.backup_dir)
    except ValueError as error:
        parser.error(str(error))
    except (OSError, sqlite3.Error) as error:
        parser.error('无法读取或写入文件，数据库没有提交本次导入。' + type(error).__name__)
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == '__main__':
    main()
