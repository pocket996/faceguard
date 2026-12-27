"""One index for the on-screen report, text export and printable evidence."""
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from math import isfinite

from .detection import coverage_text, detail_records, overview_rows
from .review import STATUS, TASK
from .timeline import video_review_groups, video_timeline


def _score(row):
    score, threshold = row.get('score'), row.get('threshold')
    if not all(isinstance(n, (int, float)) and isfinite(n) for n in (score, threshold)):
        return ''
    # A rounded borderline score can appear equal to a threshold. Preserve the recorded decision.
    return f'模型分 {score:.4f} / 阈值 {threshold:.4f}'


def _quality(record):
    q = record.get('quality') or {}
    return '、'.join(q.get('issues', [])) or q.get('summary', '')


def _time(frame, seconds):
    return f'帧 {frame}' + (f' · {seconds:.2f} 秒' if seconds is not None and seconds >= 0 else '')


def _photo_entries(rows):
    grouped = defaultdict(list)
    for i, r in enumerate(rows):
        grouped[r['face_id']].append((i, r))
    for number, members in sorted(grouped.items()):
        detail, _ = next(((i, r) for i, r in members if r['attention']), members[0])
        flagged = [TASK[r['task']] for _, r in members if r['attention']]
        quality = next((_quality(r) for _, r in members if _quality(r)), '')
        lines = [TASK[r['task']] + ' · ' + r['text'].splitlines()[0] + '  ' + _score(r)
                 for _, r in members]
        if quality:
            lines.append('画质提示 · ' + quality)
        yield dict(id=f'P{number:03d}', title=f'人脸 #{number}', lines=lines,
                   summary='、'.join(flagged) + '需复核' if flagged else '已分析项目均未提示',
                   tone='alert' if flagged else 'normal', frame=-1, detail=detail,
                   members=[i for i, _ in members], noteId='')


def _video_entries(result, rows):
    for group in video_review_groups(result):
        points, kind = group['items'], group['kind']
        first = points[0]
        title = group['title']
        if group['track'] >= 0:
            title += f" · 轨迹 {group['track']}"
        tone = dict(window='alert', alert='alert', skipped='muted', empty='muted', clear='normal')[kind]
        lines = []
        if kind == 'window':
            lines.append('相邻采样点触发片段规则。单脸提示另按各自的阈值判断。')
        for p in points:
            prefix = _time(p['frame'], None) if p['label'].startswith('帧 ') else f"{p['label']} · 帧 {p['frame']}"
            if p['detail'] >= 0:
                row = rows[p['detail']]
                quality = _quality(row)
                lines.append(prefix + f" · 人脸 #{row['face_id']} · " +
                             ('单脸提示' if row['attention'] else '未提示') + '  ' + _score(row)
                             + (' · ' + quality if quality else ''))
            else:
                lines.append(prefix + (f" · {p['skipped']} 张未分类" if p['skipped'] else ' · 未找到人脸'))
        yield dict(id=group['id'], title=title, tone=tone, lines=lines,
                   summary=group['label'] + f' · {len(points)} 个采样点',
                   frame=first['frame'], detail=first['detail'], noteId='',
                   members=[p['detail'] for p in points if p['detail'] >= 0],
                   frames=[p['frame'] for p in points])


def _opinions(notes, entries, video, fps):
    from .cases import case_code, issue_label, redact_paths
    by_detail = {i: e['id'] for e in entries for i in e['members']}
    for ordinal, note in enumerate(notes, 1):
        position = by_detail.get(note['detail'], '')
        if video and note['frame'] >= 0:
            location = _time(note['frame'], note['frame']/fps if fps else None)
            if not position and note['kind'] == 'feedback':
                position = next((e['id'] for e in entries if not e['members'] and note['frame'] in e['frames']), '')
        else:
            location = '照片'
        if position:
            location = position + ' · ' + location
        verified = STATUS[note['status']]
        lines = ['关联位置 · ' + location, '案例编号 · ' + case_code(note['id']) + ' · ' + issue_label(note)]
        if note.get('rect'):
            rect = note['rect']
            values = ' / '.join(f'{rect[k]:.2%}' for k in ('x', 'y', 'w', 'h'))
            lines.append('选区左、上、宽、高（相对原图） · ' + values)
        if note['kind'] == 'manual':
            lines.append('人工补标未分类，不计入自动检测结果。')
        if note.get('supplement'):
            supplement = note['supplement']
            lines.append(supplement['summary'])
            for item in supplement.get('observations', []):
                if item.get('added'):
                    lines.append('补采 · ' + _time(item['frame_index'], item['seconds']) +
                                 f" · 已分析 {len(item['faces'])} 张 · 单脸提示 " +
                                 str(sum(f['decision'].startswith('suspected') for f in item['faces'])) + ' 张')
        if note.get('reason'):
            lines.append('依据或备注 · ' + redact_paths(note['reason']))
        second = note.get('case', {}).get('second')
        if second:
            lines.append('盲看第二意见 · ' + second['opinion'] +
                         (' · ' + redact_paths(second['reason']) if second.get('reason') else ''))
        # R numbers index this edition. The full case code above survives edits and sorting.
        yield dict(id=f'R{ordinal:03d}', title=note['title'], summary=verified + ' · ' + location,
                   tone='normal' if note['status'] == 'verified' else 'muted',
                   lines=lines, frame=note['frame'], detail=note['detail'], noteId=note['id'])


def build_document(result, batch='', notes=()):
    """Return printable fields and a separate, never serialized map of allowed illustrations."""
    if not result:
        raise ValueError('请先完成检测。')
    video = result.get('media_type') == 'video'
    rows = detail_records(result)
    entries = list(_video_entries(result, rows) if video else _photo_entries(rows))
    samples = video_timeline(result)['samples'] if video else []
    by_frame = defaultdict(dict)
    for r in rows:
        if r.get('detected_bbox'):
            by_frame[r['frame_index']][r['face_id']] = r['detected_bbox']
    review = list(_opinions(notes, entries, video, result.get('fps'))) if notes else []
    manual = {note['id']: note.get('rect') for note in notes}
    targets = {}
    for e in entries + review:
        face = rows[e['detail']] if 0 <= e['detail'] < len(rows) else {}
        rect = manual.get(e['noteId'])
        faces = by_frame[e['frame']]
        e['canAttach'] = bool(rect or face.get('detected_bbox'))
        if e['canAttach']:
            targets[e['id']] = dict(frame=e['frame'], rect=rect, bbox=face.get('detected_bbox'),
                                    others=[b for k, b in faces.items() if k != face.get('face_id')])
    overview = overview_rows(result, video, False)
    conclusions = []
    for i, item in enumerate(overview):
        details = _score(result.get(('legacy_baseline', 'temporal_review')[i], {})) if video else ''
        text = item['summary'] + (' · ' + details if details else '')
        tone = {'clear': 'normal', 'attention': 'alert'}.get(item['state'], 'muted')
        conclusions.append(dict(title=item['title'], text=text, tone=tone))
    if video:
        dist = [('alert' if s['alerts'] or s['evidence'] else 'skipped' if s['skipped']
                 else 'normal' if s['count'] else 'empty') for s in samples]
        anchors = [dict(label=s['label'], frame=s['frame'], detail=s['alerts'][0] if s['alerts'] else
                        s['evidence'][0] if s['evidence'] else s['first'] if s['count'] else -1) for s in samples]
    else:
        dist = [e['tone'] for e in entries]
        anchors = [dict(label=e['id'], frame=-1, detail=e['detail']) for e in entries]
    limits = ['模型分不是真假概率。未检出不代表文件真实，画质提示不参与真伪判断。']
    if video:
        limits.append('分布按采样顺序排列。采样间可能遗漏短事件，时间按标称帧率估算，轨迹仅按位置关联。')
    else:
        limits.append('同一张脸的两项判断独立。遮挡、侧脸、小脸或压缩可能影响结果。')
    if result.get('errors'):
        limits.append('部分任务未完成，缺失项目不能视为未提示。')
    media = '视频' if video else '照片'
    code = batch[:10].upper() if batch else '未保存'
    doc = dict(alias=media + ' ' + code, batch=code, media=media, entries=entries, notes=review,
               detected=(result.get('detected_at_beijing') or '')[:19].replace('T', ' ') or '未记录',
               coverage=coverage_text(result), conclusions=conclusions, distribution=dist, anchors=anchors,
               limits=limits, extra=[])
    return doc, targets


def _reading(title, row, label, tone, detail=-1):
    """Only a recorded decision sets the color. Scores are not probabilities."""
    text = _score(row)
    meter = bool(text) and all(0 <= row[k] <= 1 for k in ('score', 'threshold'))
    return dict(title=title, detail=detail, verdict=label, tone=tone,
                reading=text, value=row['score'] if meter else -1,
                threshold=row['threshold'] if meter else -1)


def _single_reading(title, row, detail):
    return _reading(title, row, row['text'].splitlines()[0],
                    'alert' if row['attention'] else 'normal', detail)


def _box(row):
    box = row.get('detected_bbox')
    if (box and len(box) == 4 and all(isinstance(v, (int, float)) and isfinite(v) for v in box)
            and box[2] > 0 and box[3] > 0):
        return list(box)
    return []


def build_evidence(result, doc):
    """Index on-screen choices independently of what a user elects to export.

    A photo position groups classifier rows by face ID. A video position is one
    face at one sampled frame, plus a separate stop for any unclassified faces.
    Do not use reordered display indices as ReviewSession detail indices.
    """
    rows = detail_records(result)
    video = doc['media'] == '视频'
    points = []
    notes = defaultdict(list)
    for note in doc['notes']:
        notes[note['frame'], note['detail']].append(dict(
            noteId=note['noteId'], label=note['id'] + ' · ' + note['title'],
            status=note['summary'].split(' · ')[0]))

    def add(code, title, label, tone, frame, detail, members, scores, context='', link=''):
        row = rows[detail] if detail >= 0 else {}
        box = _box(row)
        location = []
        if video and frame >= 0:
            location.append(f'帧 {frame}')
            if row.get('track_id') is not None:
                location.append(f"轨迹 {row['track_id']}")
        if detail >= 0:
            location.append(f'人脸框 {box[2]:.0f} × {box[3]:.0f} 像素' if box else '未记录人脸框')
        elif not video:
            location.append('没有可分析的人脸。可检查原图是否漏框。')
        else:
            location.append(title)
        related = [n for i in members or [-1] for n in notes[frame, i]]
        quality = next((_quality(rows[i]) for i in members if _quality(rows[i])), '')
        measured = any({'short_side_px', 'dark_fraction', 'bright_fraction', 'laplacian_variance_96'}
                       <= ((rows[i].get('quality') or {}).get('metrics') or {}).keys() for i in members)
        points.append(dict(code=code, title=title, label=label, tone=tone, frame=frame,
                           detail=detail, members=members, number=row.get('face_id', 0), box=box,
                           condition=' · '.join(location), quality=quality, measured=measured, context=context,
                           scores=scores, notes=related, link=link, available=not video or frame >= 0))

    if not video:
        for entry in doc['entries']:
            members = entry['members']
            tasks = {rows[i]['task']: i for i in members}
            scores = []
            for key, title in TASK.items():
                if key in tasks:
                    i = tasks[key]
                    scores.append(_single_reading(title, rows[i], i))
                else:
                    label = '检测未完成' if key in result.get('errors', {}) else '本次无判分记录'
                    scores.append(_reading(title, {}, label, 'muted'))
            add(entry['id'], entry['title'], entry['id'], entry['tone'], -1,
                entry['detail'], members, scores)
        if not points:
            add('', '原始照片', '原图', 'muted', -1, -1, [], [])
        return points

    # A temporal window may contain non-alerting endpoints. Preserve the actual
    # membership from video_timeline, not the whole track or interval.
    by_detail = {i: e['id'] for e in doc['entries'] for i in e['members']}
    blanks = {f: e['id'] for e in doc['entries'] if not e['members'] for f in e['frames']}
    overall = []
    for conclusion, key in zip(doc['conclusions'], ('legacy_baseline', 'temporal_review')):
        overall.append(_reading(conclusion['title'], result.get(key, {}),
                                conclusion['text'].split(' · ')[0], conclusion['tone']))
    for sample in video_timeline(result)['samples']:
        frame, label = sample['frame'], sample['label']
        for index in range(sample['first'], sample['first'] + sample['count']):
            row = rows[index]
            window = index in sample['evidence']
            tone = 'alert' if window or row['attention'] else 'normal'
            link = by_detail[index] if window else ''
            context = '该人脸所在的采样帧参与了片段提示。' if window else ''
            if sample['skipped']:
                context += f"同帧另有 {sample['skipped']} 张人脸未分类。"
            scores = [_single_reading('当前帧人脸', row, index), *overall]
            add(by_detail[index], f"人脸 #{row['face_id']}", label, tone,
                frame, index, [index], scores, context, link)
        if not sample['count'] or sample['skipped']:
            missing = sample['skipped']
            add(blanks.get(frame, ''), f'{missing} 张人脸未分类' if missing else '未找到人脸',
                label, 'skipped' if missing else 'empty', frame, -1, [], overall,
                '此位置没有单脸判分。下方显示本次视频的整体结果。')
    if not points:
        add('', '没有采样记录', '全片', 'muted', -1, -1, [], overall,
            '旧记录缺少采样位置，无法定位原帧。')
    return points


def edition(document, alias='', include_notes=False, selected=(), protect=True):
    """Build one explicit export, excluding attachments and personal comments by default."""
    name = alias.strip() or document['alias']
    if len(name) > 60 or any(ch in name for ch in '/\\\n\r\t'):
        raise ValueError('请使用 60 个字以内的文件别名，不要填写路径。')
    notes = document['notes'] if include_notes else []
    entries = document['entries']
    allowed = {e['id'] for e in entries + notes if e['canAttach']}
    if len(selected) > 6 or not set(selected).issubset(allowed):
        raise ValueError('请从本批次已选内容中选择最多 6 张配图。')
    extra = []
    if notes:
        extra.append('复核记录由使用者填写，补查单独计算。两者均未改写原判定。')
    if selected:
        extra.append('附图仅展示选中位置，已遮盖其他已定位人脸。' if protect else '附图包含完整画面，可能出现其他人脸。')
    now = datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d %H:%M:%S')
    extra.append('导出时间（北京时间） · ' + now)
    return dict(document, alias=name, notes=notes, extra=extra)
