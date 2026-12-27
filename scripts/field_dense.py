"""Sequential diagnostics on preselected pairs and all additional video errors."""
from collections import defaultdict
import argparse
import json
import time

import cv2
import torch

from run_field_detection import OUT, samples, save_json, result_for
from faceguard.detection import task_state
from faceguard.inference.core import Predictor, detect_face_crops, score_images


def panel(rows):
    # Select on metadata only. Two pairs per generator per stratum are available.
    groups = defaultdict(list)
    for row in rows:
        if row['label'] == 'fake':
            groups[row['stratum']].append(row)
    selected = set()
    for index, stratum in enumerate(sorted(groups)):
        model = ('inswapper', 'uniface')[index % 2]
        selected.add(next(r['group'] for r in groups[stratum] if r['generator'] == model))
    return [r for r in rows if r['group'] in selected]


@torch.inference_mode()
def scan(row, predictor, batch_size=1):
    video = cv2.VideoCapture(row['path'])
    items = []
    threshold = float(predictor.state['frame_threshold'])
    try:
        n = int(video.get(cv2.CAP_PROP_FRAME_COUNT))
        if not video.isOpened() or n != row['frames']:
            raise ValueError(row['sample_id'])
        pending = []
        for i in range(n):
            ok, frame = video.read()
            if not ok or abs(video.get(cv2.CAP_PROP_POS_FRAMES)-1-i) > .5:
                raise ValueError((row['sample_id'], i))
            faces, total = detect_face_crops(frame, predictor.detector)
            pending.append((i, total, faces))
            if len(pending)>=batch_size or i==n-1:
                images = [face['image'] for _,_,batch in pending for face in batch]
                scores = iter(score_images(predictor.model, predictor.head, predictor.transform,
                                           images, predictor.device))
                for index, count, batch in pending:
                    items.append(dict(frame=index, detected=count, scores=[next(scores) for _ in batch],
                                      boxes=[face['detected_bbox'] for face in batch]))
                pending.clear()
    finally:
        video.release()
    return dict(sample_id=row['sample_id'], sha256=row['sha256'], model_sha256=predictor.model_sha256,
                threshold=threshold, frames=items)


def is_error(row, result):
    state = task_state(result, 'manipulation')
    return state == ('attention' if row['label']=='real' else 'clear')


def run(force=False, tail=0, batch_size=1):
    dest = OUT / 'dense'
    dest.mkdir(parents=True, exist_ok=True)
    torch.set_num_threads(2)
    cv2.setNumThreads(1)
    predictor = Predictor()
    start = time.monotonic()
    rows = list(samples(['video']))
    controls = panel(rows)
    extra = [r for r in rows if r not in controls and is_error(r, result_for(r))]
    selected = (controls+extra) if not tail else list(reversed(extra[-tail:]))
    for i, row in enumerate(selected):
        path = dest / (row['sample_id'] + '.json')
        if not force and path.exists():
            previous = json.loads(path.read_text(encoding='utf-8'))
            if (previous['model_sha256']==predictor.model_sha256 and previous['sha256']==row['sha256']
                    and len(previous['frames'])==row['frames']):
                continue
        data = scan(row, predictor, batch_size)
        data['batch_size'] = batch_size
        if not force and path.exists():
            continue
        save_json(path, data)
        print(i+1, row['sample_id'], round(time.monotonic()-start, 2), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--force', action='store_true')
    parser.add_argument('--tail', type=int, default=0, help='Process remaining errors from the end')
    parser.add_argument('--batch-size', type=int, choices=[1,2,4,8], default=1)
    args = parser.parse_args()
    run(args.force, args.tail, args.batch_size)
