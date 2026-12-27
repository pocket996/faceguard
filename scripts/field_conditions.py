"""Paired sensitivity checks on single-face photos. Keep each source in one family."""
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from run_field_detection import data_location, samples, result_for


def variants(frame, box):
    x, y, w, h = box
    size = min(w, h)
    yield 'jpeg', '重压缩 Q25', frame, box
    yield 'dim', '亮度乘 0.20', cv2.convertScaleAbs(frame, alpha=.2), box
    yield 'blur', '高斯模糊', cv2.GaussianBlur(frame, (0, 0), size * .04), box
    scale = 24 / size
    thumb = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    yield 'small', '脸短边约 24 像素', thumb, [a * scale for a in box]
    yield 'repost', '缩小再放大', cv2.resize(thumb, frame.shape[1::-1], interpolation=cv2.INTER_LINEAR), box
    masked = frame.copy()
    masked[max(0,round(y+.57*h)):round(y+h), max(0,round(x)):round(x+w)] = 112
    yield 'cover', '灰块遮住下半脸', masked, box


def panel(rows):
    local = {int(r['screen_index']):r for r in rows if 'screen_index' in r}
    # Use the same 16 sources for every condition, irrespective of the original alert.
    return [local[i] for i in [97,98,107,114,130,150,158,172,5,10,24,50]] + [
        r for r in rows if r['source']=='luca_stimuli'][:4]


def collect():
    cv2.setNumThreads(1)
    dest = data_location('field_processed')
    dest.mkdir(parents=True, exist_ok=True)
    rows = []
    for row in panel(list(samples(['local','photos']))):
        result = result_for(row)
        face, = result['results']['generation']['face_results']
        box = face['detected_bbox']
        with Image.open(row['path']) as image:
            frame = cv2.cvtColor(np.asarray(ImageOps.exif_transpose(image).convert('RGB')), cv2.COLOR_RGB2BGR)
        for name, scene, sample, expected in variants(frame, box):
            key = row['sample_id'] + '_' + name
            ext = '.jpg' if name == 'jpeg' else '.png'
            path = dest / (key + ext)
            ok, data = cv2.imencode(ext, sample, [cv2.IMWRITE_JPEG_QUALITY,25] if name=='jpeg' else [])
            if not ok:
                raise ValueError(key)
            payload = data.tobytes()
            if not path.exists():
                path.write_bytes(payload)
            if path.read_bytes() != payload:
                raise ValueError(path)
            item = dict(row, sample_id=key, path=str(path), sha256=hashlib.sha256(payload).hexdigest(),
                        scene=scene, condition=name, parent=row['sample_id'], parent_sha256=row['sha256'],
                        reference_box=expected)
            rows.append(item)
    (data_location('field_manifest') / 'conditions.jsonl').write_text(
        ''.join(json.dumps(row, ensure_ascii=False)+'\n' for row in rows), encoding='utf-8')
    print(len(rows))


if __name__ == '__main__':
    collect()
