"""Map sampled video frames to existing detail rows, without inferring between samples."""
from math import isfinite


def recorded_pairs(result):
    """Reproduce the original adjacent pairs, without assigning new windows."""
    policy = result.get('review_policy', {})
    fps, threshold = result.get('fps'), policy.get('threshold')
    pairs = None
    if (policy.get('algorithm') == 'adjacent_pair_mean_v1' and fps and fps > 0
            and threshold is not None and result.get('observations')):
        pairs, previous = [], {}
        for row in sorted(result['observations'], key=lambda r: r['frame_index']):
            frame = row['frame_index']
            for face in row['faces']:
                track, score = face.get('track_id'), face.get('score')
                if track is None:
                    continue
                if track in previous:
                    first, other = previous[track]
                    if (other is not None and score is not None
                            and (frame - first) / fps <= policy.get('max_gap_seconds', 1.5)
                            and (score + other) / 2 >= threshold):
                        pairs.append((track, first, frame))
                previous[track] = frame, score
    return pairs


def _evidence(result):
    """Match each recorded window to its actual (frame, track) endpoints.

    A merged window stores two sets. Their cross product can also contain a
    spectator's unflagged face. For v1 use the recorded pair policy to recover
    membership, never to introduce windows or change the recorded decision.
    """
    if result.get('temporal_review', {}).get('decision') != 'review_alerts':
        return []
    pairs = recorded_pairs(result)
    windows = []
    for window in result.get('review_windows', []):
        frames = set(window.get('evidence_frames', []))
        tracks = set(window.get('track_ids', [])) - {None}
        if pairs is None:
            # Older records have no reproducible pair policy.
            members = {(f, t) for f in frames for t in tracks}
        else:
            members = {(f, t) for t, a, b in pairs if t in tracks and a in frames and b in frames
                       for f in (a, b)}
        windows.append((window, members))
    return windows


def _range(center, window):
    if center is None or not isfinite(center) or center < 0:
        return {}
    if window:
        start, end = window.get('start_seconds'), window.get('end_seconds')
        if start is not None and end is not None and 0 <= start <= center <= end and start < end and isfinite(end):
            return dict(center=center, start=start, end=end)
    return dict(center=center, start=-1, end=-1)


def clip_range(result, record):
    """Return an evidence window only for a face belonging to that window."""
    center = record.get('seconds')
    if result.get('media_type') != 'video' or center is None or not isfinite(center) or center < 0:
        return {}
    for window, members in _evidence(result):
        if (record.get('frame_index'), record.get('track_id')) not in members:
            continue
        return _range(center, window)
    return _range(center, None)


def _highlights(samples, windows, scores):
    """One entry per recorded window or per frame with standalone face alerts.

    The peak is a contributing face's stored score. It is never the paired
    score used to trigger a window, nor a new score for the clip.
    """
    groups = {}
    for sample in samples:
        for detail, window in zip(sample['evidence'], sample['windows']):
            groups.setdefault(('window', window), []).append((sample, detail))
        for detail in sample['alerts']:
            if detail not in sample['evidence']:
                groups.setdefault(('alert', sample['frame']), []).append((sample, detail))
    result = []
    for (kind, key), members in groups.items():
        first, last = members[0][0], members[-1][0]
        point, detail = max(members, key=lambda p: scores.get(p[1], -1))
        window = windows[key][0] if kind == 'window' else None
        timing = _range(point['seconds'], window)
        label = first['label']
        if timing.get('start', -1) >= 0:
            label = f"{timing['start']:.2f}–{timing['end']:.2f} 秒"
        elif first is not last:
            label += ' – ' + last['label']
        result.append(dict(kind=kind, label=label, detail=detail, peak=scores.get(detail),
                           members=[d for _, d in members], **timing))
    return result


def _playback_stops(highlights):
    """Keep each recorded window and one standalone alert per two seconds for playback only."""
    windows, buckets = [], {}
    for point in highlights:
        if 'center' not in point:
            continue
        if point['kind'] == 'window':
            windows.append(point)
        else:
            buckets.setdefault(int(point['center'] // 2), []).append(point)
    for items in buckets.values():
        strongest = max(items, key=lambda p: p['peak'] if p['peak'] is not None else -1)
        windows.append(dict(strongest, frameCount=len(items)))
    return sorted(windows, key=lambda p: p['center'])


def unclassified_count(row):
    """Count detections with no score, including older samples without an explicit count."""
    return max(0, row.get('unanalysed_faces', 0), row.get('detected_faces', 0) - len(row.get('faces', ())))


def video_timeline(result):
    """Keep detail indices in observation order even when displaying frames chronologically."""
    samples = []
    review = []
    first, scores = 0, {}
    if result and result.get('media_type') == 'video':
        recorded = _evidence(result)
        evidence = {pair: index for index, (_, members) in enumerate(recorded)
                    for pair in members}
        starts = {}
        for row in result.get('observations', []):
            faces = row['faces']
            alerts = [first + i for i, face in enumerate(faces)
                      if face['decision'] == 'suspected_manipulation']
            frame = row['frame_index']
            windows = {}
            peak = None
            for i, face in enumerate(faces):
                score = face.get('score')
                if isinstance(score, (float, int)) and isfinite(score) and 0 <= score <= 1:
                    scores[first + i] = score
                    peak = score if peak is None else max(score, peak)
                window = evidence.get((frame, face.get('track_id')))
                if window is not None:
                    windows[first + i] = window
                    starts[window] = min(starts.get(window, (frame, first + i)), (frame, first + i))
            seconds = row.get('seconds')
            if seconds is not None and (not isfinite(seconds) or seconds < 0):
                seconds = None
            label = f'{seconds:.2f} 秒' if seconds is not None else f'帧 {frame}'
            skipped = unclassified_count(row)
            samples.append(dict(frame=frame, label=label, first=first, count=len(faces), peak=peak,
                                seconds=seconds,
                                alerts=alerts, skipped=skipped, evidence=list(windows),
                                windows=list(windows.values())))
            first += len(faces)
        review = [detail for _, detail in sorted(starts.values())]

    samples.sort(key=lambda sample: sample['frame'])
    if samples:
        start = samples[0]['frame']
        span = samples[-1]['frame'] - start
        for sample in samples:
            sample['position'] = (sample['frame'] - start) / span if span else .5
    data = dict(samples=samples, review=review,
                order=[i for s in samples for i in range(s['first'], s['first'] + s['count'])],
                alerts=[i for s in samples for i in s['alerts']])
    if samples:
        data['highlights'] = _highlights(samples, recorded, scores)
        data['playback'] = _playback_stops(data['highlights'])
    return data


_TITLES = {'window': '片段提示', 'alert': '单帧提示', 'skipped': '有脸未分类',
           'empty': '未找到人脸', 'clear': '已分类未提示'}


def video_review_groups(result):
    """Create navigable groups without storing pixels or changing any observations."""
    samples = video_timeline(result)['samples']
    if not samples:
        return []
    frames = {row['frame_index']: row['faces'] for row in result['observations']}
    groups, windows, previous = [], {}, {}

    def new(kind, track=-1):
        group = dict(kind=kind, title=_TITLES[kind], track=track, items=[])
        groups.append(group)
        return group

    for sample in samples:
        frame = sample['frame']
        faces = frames[frame]
        current = {}
        if sample['skipped'] or not faces:
            kind = 'skipped' if sample['skipped'] else 'empty'
            group = current[kind] = previous.get(kind) or new(kind)
            group['items'].append(dict(frame=frame, detail=-1, label=sample['label'], number=0,
                                       alert=False, skipped=sample['skipped'], spot=False))
        evidence = dict(zip(sample['evidence'], sample['windows']))
        # Random checks use whole, fully classified samples without any alert.
        spot = not (sample['skipped'] or sample['alerts'] or evidence)
        for i, face in enumerate(faces):
            detail = sample['first'] + i
            track = face.get('track_id')
            track = track if track is not None else -1
            alert = detail in sample['alerts']
            if detail in evidence:
                key = evidence[detail], track
                group = windows[key] = windows.get(key) or new('window', track)
            elif alert:
                group = new('alert', track)
            elif track >= 0:
                # Only merge consecutive sampled points on a known temporary track.
                group = current[track] = previous.get(track) or new('clear', track)
            else:
                group = new('clear')
            group['items'].append(dict(frame=frame, detail=detail, label=sample['label'],
                                       number=face.get('face_id', i + 1), alert=alert,
                                       skipped=0, spot=spot))
        previous = current

    groups.sort(key=lambda g: (list(_TITLES).index(g['kind']), g['items'][0]['frame'],
                               g['items'][0]['detail']))
    for index, group in enumerate(groups, start=1):
        first, last = group['items'][0], group['items'][-1]
        group['id'] = f'V{index:03d}'
        group['key'] = f"{group['kind']}-{group['track']}-{first['frame']}-{last['frame']}-{first['number']}"
        group['label'] = first['label'] if first is last else f"{first['label']} – {last['label']}"
    return groups
