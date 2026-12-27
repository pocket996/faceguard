"""Audit visible YuNet detections against labelled xywh boxes, without changing scores.

Matching maximizes cardinality at IoU 0.50, then summed overlap. Residual matches at
0.30 are diagnostic only. A region recheck uses the reference location and is
therefore never counted as an automatic hit.
"""
import math
from pathlib import Path
import sys

import numpy as np
from PIL import Image
from scipy.optimize import linear_sum_assignment

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.recheck import recheck


def _oriented(box, width, height, orientation):
    """Transform raw pixel edges into the EXIF-oriented coordinates used by inference."""
    x, y, w, h = map(float, box)
    if not (0 <= x < x+w <= width and 0 <= y < y+h <= height):
        raise ValueError('原始标注框无效或越界。')
    right, bottom = width-x-w, height-y-h
    return {
        1: [x, y, w, h], 2: [right, y, w, h], 3: [right, bottom, w, h], 4: [x, bottom, w, h],
        5: [y, x, h, w], 6: [bottom, x, h, w], 7: [bottom, right, h, w], 8: [y, right, h, w],
    }.get(orientation, [x, y, w, h])


def _visible(box, size):
    x, y, w, h = map(float, box)
    if not all(map(math.isfinite, (x, y, w, h))) or min(w, h) <= 0:
        raise ValueError('检测框坐标无效。')
    left, top = max(0., x), max(0., y)
    return [left, top, max(0., min(x+w, size[0])-left), max(0., min(y+h, size[1])-top)]


def _iou(a, b):
    x, y, w, h = a
    u, v, s, t = b
    area = max(0., min(x+w, u+s)-max(x, u)) * max(0., min(y+h, v+t)-max(y, v))
    return area / (w*h+s*t-area) if area else 0.


def _match(overlaps, refs, predictions, threshold):
    if not refs or not predictions:
        return {}
    matrix = overlaps[np.ix_(refs, predictions)]
    # Losing one admissible edge must cost more than any sum of IoU gains.
    scores = np.where(matrix >= threshold, 1 + min(matrix.shape) + matrix, 0.)
    ir, ip = linear_sum_assignment(scores, maximize=True)
    return {refs[i]: predictions[j] for i, j in zip(ir, ip) if scores[i, j] > 0}


def _detections(result, size):
    # Each classifier carries the same geometry. Keep only the first detail
    # index for a face, in the exact order used by detection.detail_records().
    seen, index = set(), 0
    for branch in result.get('results', {'single': result}).values():
        for face in branch.get('face_results', []):
            number = face['face_id']
            if number not in seen:
                seen.add(number)
                yield dict(detail=index, face_id=number, bbox=_visible(face['detected_bbox'], size))
            index += 1


def _note(row, item, issue, opinion, title, reason, rect=None):
    manual = issue == 'missed_face'
    note = dict(kind='manual' if manual else 'feedback', task='location', frame=-1,
                detail=item['detail'], rect=rect if manual else {}, title=title, reason=reason,
                status='pending', opinion=opinion, location_audit=dict(item),
                case=dict(scene='实测1227 · 定位 · ' + row['scene'], source=row['source'], group=row['group'],
                          issue=issue, stage='open', pool='regression', allowEval=False, allowTrain=False))
    if not manual:
        note['face_id'] = item['face_id']
    return note


def _check_version(path, result):
    stat = path.stat()
    if result.get('source_signature') != dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns):
        raise ValueError('照片版本与原检测不符。')


def audit_boxes(row, result):
    """Return per-photo counts, per-reference evidence and pending review notes."""
    if result.get('media_type') != 'image':
        raise ValueError('定位标注核对仅限照片。')
    path = Path(row['path'])
    _check_version(path, result)
    with Image.open(path) as image:
        raw = image.size
        orientation = image.getexif().get(274, 1)
    width, height = size = raw[::-1] if orientation in (5, 6, 7, 8) else raw
    refs = [_oriented(box, *raw, orientation) for box in row['boxes']]
    ignores = [_oriented(box, *raw, orientation) for box in row.get('ignore_boxes', [])]
    detections = list(_detections(result, size))
    predictions = [d['bbox'] for d in detections]
    scores = np.array([[_iou(a, b) for b in predictions] for a in refs])
    matches = _match(scores, list(range(len(refs))), list(range(len(predictions))), .5)
    left = sorted(set(range(len(predictions))) - set(matches.values()))
    ignored = {j for j in left if any(_iou(a, predictions[j]) >= .5 for a in ignores)}
    shifts = _match(scores, sorted(set(range(len(refs))) - matches.keys()), sorted(set(left)-ignored), .3)
    extra = sorted(set(left) - ignored - set(shifts.values()))
    metrics = dict(annotated=len(refs), detected=len(predictions), matched=len(matches),
                   unmatched=len(refs)-len(matches), shifted=len(shifts), missed=len(refs)-len(matches)-len(shifts),
                   ignore_boxes=len(ignores), ignored=len(ignored), extra=len(extra),
                   rechecked=0, recheck_hits=0, recheck_shifted_hits=0, recheck_missed_hits=0,
                   recheck_failed=0, details=[], extras=[], ignored_faces=[detections[j] for j in sorted(ignored)])
    notes = []
    for i, box in enumerate(refs):
        x, y, w, h = box
        j = matches.get(i, shifts.get(i))
        state = 'matched' if i in matches else 'shifted' if i in shifts else 'missed'
        prediction = detections[j] if j is not None else {}
        item = dict(index=i+1, bbox=box, width_px=w, height_px=h, short_side_px=min(w, h), status=state,
                    iou=float(scores[i, j]) if j is not None else 0.,
                    best_iou=float(max(scores[i], default=0.)), detail=prediction.get('detail', -1),
                    face_id=prediction.get('face_id'), prediction=prediction.get('bbox'),
                    recheck_iou=None, recheck_hit=None, elapsed_ms=None)
        metrics['details'].append(item)
        if state == 'matched':
            continue
        rect = dict(x=x/width, y=y/height, w=w/width, h=h/height)
        try:
            local = recheck(path, result, rect=rect, frame_index=-1)
            boxes = [_visible(f['detected_bbox'], size) for f in local['faces']]
            best = max(boxes, key=lambda b: _iou(box, b), default=None)
            overlap = _iou(box, best) if best else 0.
            item.update(recheck_iou=overlap, recheck_hit=overlap >= .5, recheck_bbox=best,
                        elapsed_ms=local['elapsed_ms'], recheck_input_size=local['input_size'])
            metrics['rechecked'] += 1
            if item['recheck_hit']:
                metrics['recheck_hits'] += 1
                metrics[f'recheck_{state}_hits'] += 1
            second = f'借助标注区域补查，最佳 IoU {overlap:.3f}。补查结果单列。'
        except (ValueError, OSError) as error:
            metrics['recheck_failed'] += 1
            item['recheck_error'] = type(error).__name__
            second = '标注区域补查未完成。'
        reason = f'标注 #{i+1}（{w:g} × {h:g} 像素）'
        if state == 'shifted':
            reason += f"与定位框 IoU {item['iou']:.3f}，低于 0.50。"
            notes.append(_note(row, item, 'shifted_box', '框偏了',
                               f"定位 · 人脸 #{item['face_id']} · 框偏移待核", reason + second))
        else:
            reason += f"未匹配到独立定位框，最佳 IoU {item['best_iou']:.3f}。"
            notes.append(_note(row, item, 'missed_face', '疑似漏脸',
                               f'定位 · 标注 #{i+1} · 疑似漏脸', reason + second, rect))
    for j in extra:
        item = dict(detections[j], status='extra', best_iou=max((_iou(a, predictions[j]) for a in refs), default=0.))
        metrics['extras'].append(item)
        notes.append(_note(row, item, 'uncertain', '不确定',
                           f"定位 · 人脸 #{item['face_id']} · 无对应标注",
                           '该定位框未配对。可能是标注遗漏、重复框或误检，需对照原片核实。'))
    _check_version(path, result)
    return metrics, notes
