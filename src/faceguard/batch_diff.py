"""Compare saved detector positions and recorded verdicts. No media or identity lookup."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from math import isclose, isfinite

from .timeline import unclassified_count


_KINDS = dict(added='新增提示', removed='提示消失', location='定位变化',
              sampling='采样差异', stable='判定一致', unknown='不可比')
_TASKS = dict(generation='整脸生成', manipulation='面部篡改')


@dataclass
class _Point:
    index: int
    label: str
    box: list
    tasks: dict
    quality: str
    status: str


def _counts_match(row, **expected):
    return all(key not in row or (type(row[key]) is int and row[key] == count)
               for key, count in expected.items())


def _photo_counts(result):
    # A dual-head photo reports the first head's coverage, not the sum of both.
    heads = [(row, len(row.get('face_results', []))) for row in result.get('results', {}).values()]
    first = heads[0][1] if heads else len(result.get('face_results', []))
    skipped = 0
    for row, count in [*heads, (result, first)]:
        total = row.get('detected_faces', count)
        if type(total) is not int:
            return None
        extra = row.get('unanalysed_faces', total - count)
        if (type(extra) is not int or extra < 0
                or not _counts_match(row, faces=count, detected_faces=count + extra)):
            return None
        skipped = max(skipped, extra)
    return skipped


def video_counts_match(result):
    """Count classified faces, occupied frames and unclassified detections separately."""
    observations = result['observations']
    faces = frames = skipped = 0
    for sample in observations:
        count = len(sample['faces'])
        extra = unclassified_count(sample)
        if not _counts_match(sample, detected_faces=count + extra, unanalysed_faces=extra):
            return False
        faces += count
        frames += bool(count)
        skipped += extra
    return _counts_match(result, faces=faces, face_frames=frames, no_face_frames=len(observations) - frames,
                         detected_faces=faces + skipped, unanalysed_faces=skipped)


def _frames(result, evidence, side):
    """Use the report's member indices, never the order of faces in the other batch."""
    video = result['media_type'] == 'video'
    if video:
        if not evidence or evidence[0]['frame'] < 0:
            return {}
        observations = result.get('observations', [])
        frames = {sample['frame_index'] for sample in observations}
        if (not frames or len(frames) != len(observations)
                or result.get('sampled_frames', len(frames)) != len(frames)):
            return {}
        records = [('manipulation', face) for row in observations for face in row['faces']]
    else:
        single = 'generation' if result.get('task') == 'whole_face_generation' else 'manipulation'
        records = [(task, face) for task, branch in result.get('results', {single: result}).items()
                   for face in branch.get('face_results', [])]
    groups = defaultdict(list)
    for i, point in enumerate(evidence):
        tasks = dict(records[j] for j in point['members'])
        box = point['box']
        # A photo stop can group two classifier rows. A reused local ID cannot
        # establish a shared location if either detector rectangle is missing or differs.
        if (len(tasks) != len(point['members']) or not tasks.keys() <= _TASKS.keys()
                or any(face.get('detected_bbox') != box for face in tasks.values())
                or any(isinstance(v, bool) for v in box)):
            box = []
        name = f"#{point['number']}" if video else point['label']
        status = 'face' if tasks else point['tone']
        if not video and not tasks:
            if result.get('unanalysed_faces') or (result.get('faces') == 0 and result.get('detected_faces')):
                status = 'skipped'
            elif result.get('decision') == 'no_face' or result.get('faces') == 0:
                status = 'empty'
            else:
                return {}
        groups[point['frame']].append(_Point(i, name, box, tasks, side['points'][i]['quality'], status))
    return groups


def _iou(a, b):
    if not a or not b:
        return 0
    x, y, w, h = a
    u, v, s, t = b
    width = max(0, min(x + w, u + s) - max(x, u))
    height = max(0, min(y + h, v + t) - max(y, v))
    area = width * height
    union = w * h + s * t - area
    return area / union if union > 0 and isfinite(union) else 0


def _match(left, right):
    """Require a unique candidate in both directions, including weaker competitors."""
    a, b = defaultdict(list), defaultdict(list)
    for first in left:
        for second in right:
            overlap = _iou(first.box, second.box)
            if overlap >= .30:
                a[first.index].append((second, overlap))
                b[second.index].append(first)
    paired = set()
    for first in left:
        choices = a[first.index]
        if len(choices) == 1:
            second, overlap = choices[0]
            if overlap >= .60 and len(b[second.index]) == 1:
                paired.add(second.index)
                yield first, second
                continue
        yield first, None
    for second in right:
        if second.index not in paired:
            yield None, second


def _row(left, right, label, task, before, after, kind, detail, change=''):
    return dict(left=left.index if left else -1, right=right.index if right else -1,
                label=label, task=task, before=before, after=after, kind=kind,
                change=change or _KINDS[kind], detail=detail)


def _reading(point, task, side):
    face = point.tasks.get(task)
    if not face:
        return None, '无判分', side + '侧未记录该项判分'
    decision = face.get('decision')
    alert = {f'suspected_{task}': True, f'no_{task}_detected': False}.get(decision)
    label = {True: '需复核', False: '未提示', None: '判定不明'}[alert]
    score, threshold = face.get('score'), face.get('threshold')
    if all(type(v) in (int, float) and isfinite(v) and 0 <= v <= 1 for v in (score, threshold)):
        label += f' {score:.4f}'
        extra = f'{side}阈值 {threshold:.4f}'
    else:
        alert, extra = None, side + '侧分数或阈值无效'
    if point.quality:
        extra += ' · ' + side + '侧' + point.quality
    return alert, label, extra


def _verdicts(left, right, prefix):
    for task, title in _TASKS.items():
        if task not in left.tasks and task not in right.tasks:
            continue
        a, before, first = _reading(left, task, '左')
        b, after, second = _reading(right, task, '右')
        if a is None or b is None:
            kind = 'unknown'
        elif a == b:
            kind = 'stable'
        else:
            kind = 'added' if b else 'removed'
        row = _row(left, right, prefix + left.label + ' → ' + right.label,
                   '单脸篡改' if prefix else title, before, after, kind, first + ' · ' + second)
        thresholds = [p.tasks.get(task, {}).get('threshold') for p in (left, right)]
        row['thresholds'] = [t if type(t) in (int, float) and 0 <= t <= 1 else None for t in thresholds]
        yield row


def _frame_rows(frame, groups, skipped):
    label = f'帧 {frame}' if frame >= 0 else '照片'
    prefix = label + ' · ' if frame >= 0 else ''
    if not all(groups):
        a, b = (items[0] if items else None for items in groups)
        yield _row(a, b, label, '采样', '已采样' if a else '未采样', '已采样' if b else '未采样',
                   'sampling', '另一批次没有该帧的记录，不能据此判断是否漏脸。', '仅左侧采样' if a else '仅右侧采样')
        return

    faces = [[p for p in group if p.status == 'face'] for group in groups]
    blanks = [next((p for p in group if p.status != 'face'), None) for group in groups]
    uncertain = [extra or any(not p.box for p in items)
                 for extra, items in zip(skipped, faces)]
    if not any(faces):
        a, b = blanks
        descriptions = ['未分类' if x else '未找到脸' for x in skipped]
        if any(skipped):
            yield _row(a, b, label, '定位', *descriptions, 'unknown', '存在未分类人脸，缺少可对齐的逐脸判定。')
        else:
            yield _row(a, b, label, '定位', *descriptions, 'stable', '两侧均无可分析的人脸。', '均未找到脸')
        return

    for a, b in _match(*faces):
        if a and b:
            yield from _verdicts(a, b, prefix)
            continue
        point, other = (a, 1) if a else (b, 0)
        if not point.box or uncertain[other] or any(_iou(point.box, p.box) for p in faces[other]):
            reason = ('缺少可靠的检测框或存在未分类人脸。' if not point.box or uncertain[other]
                      else '检测框重叠不足或有多个候选，无法唯一对应。')
            yield _row(a, b, prefix + point.label, '定位', '有记录' if a else '—',
                       '有记录' if b else '—', 'unknown', reason)
        else:
            yield _row(a, b, prefix + point.label, '定位', '有框' if a else '无对应框',
                       '有框' if b else '无对应框', 'location', '请检查该位置是否漏框、偏移或误框。',
                       '仅左侧有框' if a else '仅右侧有框')

    if any(skipped) and frame >= 0:
        yield _row(*blanks, label, '定位', *('有未分类' if s else '—' for s in skipped),
                   'unknown', '未分类的人脸不参与提示变化统计。')


def batch_diff(results, evidence, sides, reason=''):
    """Project one row per matched task, unmatched position or single-sided frame."""
    extra = []
    if not reason:
        left, right = (_frames(*args) for args in zip(results, evidence, sides))
        video = results[0]['media_type'] == 'video'
        if not left or not right:
            reason = ('缺少完整、唯一的采样帧号，无法逐帧对齐。' if video else '缺少逐脸记录，无法对齐。')
        elif video:
            fps = [r.get('fps') for r in results]
            if (all(type(f) in (int, float) and .1 <= f <= 240 for f in fps)
                    and not isclose(*fps, rel_tol=1e-5)):
                reason = '两批次记录的帧率不同，无法可靠地逐帧对齐。'
            elif not all(video_counts_match(result) for result in results):
                reason = '视频汇总计数与逐帧记录不一致，无法确认采样覆盖。'
        else:
            extra = [_photo_counts(result) for result in results]
            if None in extra:
                reason = '照片人脸计数与逐脸记录不一致，无法确认检测框是否缺失。'
    if reason:
        return dict(available=False, reason=reason, summary='', metrics=[], rows=[])

    rows = []
    for frame in sorted(left.keys() | right.keys()):
        groups = left.get(frame, []), right.get(frame, [])
        skipped = ([any(p.status == 'skipped' for p in items) for items in groups] if video else extra)
        rows.extend(_frame_rows(frame, groups, skipped))
    counts = Counter(row['kind'] for row in rows)
    metrics = [dict(key=key, label=text, value=counts[key]) for key, text in _KINDS.items()]
    priority = dict(added=0, removed=0, location=1, sampling=2, unknown=3, stable=4)
    rows.sort(key=lambda row: priority[row['kind']])
    summary = (f'共同采样 {len(left.keys() & right.keys())} 帧。按同帧检测框对齐，单脸判定不含片段和整段。'
               if video else '按检测框位置对齐，逐脸分项统计，不判断身份。')
    if not video and any(extra):
        summary += '另有未分类人脸。'
    return dict(available=True, reason='', summary=summary, metrics=metrics, rows=rows)
