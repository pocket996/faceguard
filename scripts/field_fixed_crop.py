"""Sensitivity diagnostic. Hold the original face crop fixed while changing image quality."""
from collections import Counter

import cv2
import numpy as np
from PIL import Image, ImageOps
import torch

from field_audit import write_table
from run_field_detection import result_for, samples
from faceguard.inference.core import Predictor, score_images
from faceguard.inference.face_analysis import GenerationPredictor
from faceguard.inference.generation_common import canonical_face
from faceguard.model_registry import checked_generation_profile


def load(path):
    with Image.open(path) as image:
        return np.array(ImageOps.exif_transpose(image).convert('RGB'))


def crop(frame, bbox, original_shape):
    height, width = frame.shape[:2]
    sx, sy = width / original_shape[1], height / original_shape[0]
    x1, y1, x2, y2 = [round(v * scale) for v, scale in zip(bbox, (sx, sy, sx, sy), strict=True)]
    return Image.fromarray(cv2.resize(frame[y1:y2,x1:x2], (256,256), interpolation=cv2.INTER_AREA))


@torch.inference_mode()
def run():
    cv2.setNumThreads(1)
    torch.set_num_threads(2)
    models = dict(generation=GenerationPredictor(checked_generation_profile('stable')), manipulation=Predictor())
    parents = {r['sample_id']:r for r in samples(['photos','local'])}
    records = []
    checked = set()
    for row in samples(['conditions']):
        parent = parents[row['parent']]
        old, new = result_for(parent), result_for(row)
        frame, altered = load(parent['path']), load(row['path'])
        for task, model in models.items():
            if task=='manipulation' and row['label']=='fake':
                continue
            original = old['results'][task]
            actual = new['results'][task]
            if model.model_sha256!=original['model_sha256'] or original['model_sha256']!=actual['model_sha256']:
                raise ValueError('Model mismatch')
            first, = original['face_results']
            current, = actual['face_results']
            def score(pixels):
                im = crop(pixels,first['bbox'],frame.shape)
                if task=='generation':
                    im = canonical_face(im)
                return score_images(model.model,model.head,model.transform,[im],model.device)[0]
            key = row['parent'], task
            if key not in checked:
                if abs(score(frame)-first['score'])>1e-5:
                    raise ValueError('Original crop does not reproduce the product score')
                checked.add(key)
            fixed = score(altered)
            threshold = first['threshold']
            records.append(dict(sample_id=row['sample_id'], parent=row['parent'], label=row['label'],
                task=task, condition=row['condition'], original=first['score'], auto=current['score'], fixed=fixed,
                threshold=threshold, original_alert=first['score']>=threshold, auto_alert=current['score']>=threshold,
                fixed_alert=fixed>=threshold))
    write_table('fixed-crop.csv',records)
    print(len(checked), len(records), Counter((r['condition'],r['auto_alert'],r['fixed_alert']) for r in records if r['task']=='manipulation'))


if __name__ == '__main__':
    run()
