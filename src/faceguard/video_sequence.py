"""A read-only view of sampled frames, tracking and review evidence.

Review tracks aid navigation only. Alert membership always comes from the stored
sampling policy and its original tracks, before any display-only reassociation.
"""
from math import isfinite

from .review_tracks import associate
from .timeline import recorded_pairs, video_timeline


def _number(value):
    return type(value) in (int, float) and isfinite(value)


def _unit(value):
    return value if _number(value) and 0 <= value <= 1 else None


def _time(seconds, frame):
    return f'{seconds:.2f} 秒' if seconds is not None else f'帧 {frame}'


def _peak(points, members):
    def score(index):
        value = points[index]['score']
        return value if value is not None else -1
    return max(members, key=score)


def _range(samples, duration, pad):
    first, last = samples[0]['seconds'], samples[-1]['seconds']
    if first is None or last is None or not duration:
        return -1, -1
    start, end = max(0., first - pad), min(duration, last + pad)
    if not start <= first <= last <= end or end - start < .001:
        return -1, -1
    return start, end


def _tracks(points, samples):
    tracks = {}
    for s in samples:
        for i in s['members']:
            p = points[i]
            group = tracks.setdefault(p['track'], dict(id=p['track'], members=[], alerts=0, evidence=0,
                                                       returns=0, reason=p['reason']))
            group['members'].append(i)
            group['alerts'] += p['alert']
            group['evidence'] += p['evidence']
            group['returns'] += p['reason'] == 'return'
    for group in tracks.values():
        members = group['members']
        group['peak'] = _peak(points, members)
        group['first'], group['last'] = points[members[0]]['label'], points[members[-1]]['label']
        for order, i in enumerate(members):
            points[i]['order'] = order
    return [tracks[key] for key in sorted(tracks)]


def _episodes(samples, points, windows, duration):
    """Keep every evidence endpoint. Group adjacent standalone alerts only on the same track."""
    groups, evidence, active = [], {}, {}

    def new(kind, track=0, window=-1):
        group = dict(kind=kind, track=track, window=window, steps=[], members=[])
        groups.append(group)
        return group

    for s in samples:
        previous, active = active, {}
        if s['cut'] or s['breakBefore']:
            previous = {}
        if s['skipped'] or not s['count']:
            cause = 'skipped' if s['skipped'] else 'empty'
            group = active[cause] = previous.get(cause) or new('gap')
            group['cause'] = cause
            group['steps'].append(s['index'])
        for i in s['members']:
            p = points[i]
            if p['evidence']:
                key = (p['window'], p['track'])
                group = evidence.get(key)
                if group is None:
                    group = evidence[key] = new('window', p['track'], p['window'])
            elif p['alert']:
                group = active[p['track']] = previous.get(p['track']) or new('alert', p['track'])
            else:
                continue
            group['steps'].append(s['index'])
            group['members'].append(i)

    for i, group in enumerate(groups):
        rows = [samples[j] for j in group['steps']]
        members = group['members']
        detail = _peak(points, members) if members else -1
        peak = points[detail] if members else rows[0]
        start, end = _range(rows, duration, .75)
        if group['kind'] == 'window':
            # A single calibrated window can cover more than one visual track.
            w = windows[group['window']]
            a, b = w.get('start_seconds'), w.get('end_seconds')
            if (duration and _number(a) and _number(b) and rows[0]['seconds'] is not None
                    and 0 <= a <= rows[0]['seconds'] <= rows[-1]['seconds'] <= b <= duration and b > a):
                start, end = a, b
            else:
                start, end = -1, -1
        label = rows[0]['label']
        if len(rows) > 1:
            label += ' – ' + rows[-1]['label']
        title = {'window': f"片段提示 {group['window']+1}", 'alert': '单帧提示' if len(rows) == 1 else '相邻帧提示',
                 'gap': '有脸未判分' if group.get('cause') == 'skipped' else '未检出脸'}[group['kind']]
        group.update(id=i, detail=detail, frame=peak['frame'], title=title, label=label,
                     peak=peak.get('score'), start=start, end=end, center=peak['seconds'])
        for j in members:
            points[j]['event'] = i
        if not members:
            for row in rows:
                row['gap'] = i
    return groups


def _confirmed_windows(result):
    """Older reports may store only sets of frames and IDs, without exact pair membership."""
    policy = result.get('review_policy') or {}
    if not isinstance(policy, dict) or not isinstance(result.get('temporal_review'), dict):
        return False
    for row in result['observations']:
        seen = set()
        for face in row['faces']:
            track = face.get('track_id')
            if type(track) is not int or track < 0 or track in seen or _unit(face.get('score')) is None:
                return False
            seen.add(track)
    for window in result.get('review_windows') or []:
        if not isinstance(window, dict):
            return False
        for key in ('track_ids', 'evidence_frames'):
            values = window.get(key)
            if not isinstance(values, list) or any(type(v) is not int or v < 0 for v in values):
                return False
        if not _number(window.get('start_seconds')) or not _number(window.get('end_seconds')):
            return False
    fps = result.get('fps')
    gap = policy.get('max_gap_seconds', 1.5)
    threshold = policy.get('threshold')
    return (policy.get('algorithm') == 'adjacent_pair_mean_v1' and _number(fps) and fps > 0
            and _number(gap) and gap > 0 and _number(threshold) and 0 <= threshold <= 1.0000000001)


def _explain_pairs(result, points):
    """Show the strongest qualifying neighbour in the same recorded window."""
    faces = (f for row in result['observations'] for f in row['faces'])
    endpoints = {(p['frame'], face['track_id']): p for p, face in zip(points, faces) if p['evidence']}
    for track, first, last in recorded_pairs(result):
        a, b = endpoints.get((first, track)), endpoints.get((last, track))
        if not a or not b or a['window'] != b['window']:
            continue
        mean = (a['score'] + b['score']) / 2
        for p, other in ((a, b), (b, a)):
            if 'pair' not in p or p['pair']['mean'] < mean:
                p['pair'] = dict(other=other['detail'], mean=mean, threshold=result['review_policy']['threshold'])


def build_sequence(result):
    rows = result.get('observations') if result and result.get('media_type') == 'video' else None
    if not isinstance(rows, list) or not rows or any(not isinstance(r, dict) for r in rows):
        return {}
    frames = [r.get('frame_index') for r in rows]
    if (any(type(f) is not int or f < 0 for f in frames) or len(set(frames)) != len(frames)
            or any(not isinstance(r.get('faces'), list) for r in rows)
            or any(not isinstance(f, dict) or not f.get('decision') for r in rows for f in r['faces'])
            or any(type(r.get(k, 0)) is not int for r in rows for k in ('detected_faces', 'unanalysed_faces'))
            or not isinstance(result.get('review_windows', []), list)):
        return {}
    fps, duration = result.get('fps'), result.get('duration_seconds')
    timed = (_number(fps) and .1 <= fps <= 240 and _number(duration) and duration > 0
             and all(_number(r.get('seconds')) and 0 <= r['seconds'] < duration
                     and abs(r['seconds'] - r['frame_index']/fps) <= .001 for r in rows))
    windows = result.get('review_windows') or []
    confirmed = _confirmed_windows(result)
    # Without reproducible endpoints, do not label spectators using the Cartesian
    # product of all faces and all frames in a historical record.
    source = result if confirmed else dict(result, temporal_review={}, review_windows=[])
    if not timed:
        source = dict(source, observations=[dict(r, seconds=None) for r in rows])
    timeline = video_timeline(source)
    links = associate(rows, fps)
    points = [None] * len(links)
    by_frame = {r['frame_index']: r for r in rows}
    samples, intervals = [], []
    for index, item in enumerate(timeline['samples']):
        frame = item['frame']
        row = by_frame[frame]
        seconds = item['seconds'] if timed else None
        first, count = item['first'], item['count']
        members = list(range(first, first + count))
        evidence = dict(zip(item['evidence'], item['windows']))
        cut = bool(index and row.get('scene_cut') is True)
        gap = seconds - samples[-1]['seconds'] if timed and index else None
        s = dict(index=index, frame=frame, first=first, count=count, members=members,
                 label=_time(seconds, frame), seconds=seconds, position=item['position'], cut=cut,
                 skipped=item['skipped'], gap=-1, breakBefore=bool(index and (gap is None or gap > 1.5)),
                 phase=row.get('phase', ''), alerts=len(item['alerts']), evidence=len(evidence))
        if timed and index and frame > samples[-1]['frame'] + 1:
            intervals.append(dict(index=index-1, start=samples[-1]['seconds'], end=seconds, length=gap))
        samples.append(s)
        for j, face in enumerate(row['faces']):
            d = first + j
            points[d] = dict(detail=d, sample=index, frame=frame, seconds=seconds, label=s['label'],
                             number=face.get('face_id', j + 1), track=links[d]['track'], reason=links[d]['reason'],
                             score=_unit(face.get('score')), threshold=_unit(face.get('threshold')),
                             alert=d in item['alerts'], evidence=d in evidence, window=evidence.get(d, -1),
                             event=-1, position=item['position'])
        s['peakDetail'] = _peak(points, members) if members else -1
    if confirmed and windows:
        _explain_pairs(result, points)
    tracks = _tracks(points, samples)
    events = _episodes(samples, points, windows, duration if timed else None)
    intervals.sort(key=lambda x: -x['length'])
    return dict(samples=samples, tracks=tracks, events=events, points=points,
                maxFaces=max(s['count'] for s in samples), cuts=sum(s['cut'] for s in samples),
                sceneKnown=all(type(r.get('scene_cut')) is bool for r in rows),
                timed=timed, duration=duration if timed else 0,
                unresolved=len(windows) - len({g['window'] for g in events if g['kind'] == 'window'}),
                windows=len(windows), alerts=sum(p['alert'] for p in points),
                intervals=intervals, multi=sum(s['count'] > 1 for s in samples))
