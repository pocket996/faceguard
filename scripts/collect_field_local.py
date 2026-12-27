"""Build a local, non-commercial research subset from a public Community Forensics cache."""
import argparse
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import sys

import cv2
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from faceguard.data_locations import data_location

OUT = ROOT / 'outputs/field-20261227'
SOURCE = 'OwensLab/CommunityForensics-Small'


def screen(cache, count):
    # Independent candidate selection. Do not select using FaceGuard predictions.
    detector = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')
    cv2.setNumThreads(2)
    scanned, selected, rows = Counter(), Counter(), []
    with (cache / 'datasets/manifest.csv').open(encoding='utf-8-sig') as stream:
        for row in csv.DictReader(stream):
            label = row['label']
            if row['source'] != SOURCE or selected[label] >= count or scanned[label] >= 4000:
                continue
            scanned[label] += 1
            path = cache / row['path']
            gray = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
            if gray is None:
                raise ValueError(path)
            factor = min(1, 360 / max(gray.shape))
            thumb = cv2.resize(gray, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
            boxes = detector.detectMultiScale(thumb, 1.13, 5, minSize=(26, 26))
            if len(boxes):
                selected[label] += 1
                rows.append(dict(row, candidates=[[round(float(v)/factor) for v in box] for box in boxes]))
                if selected[label] % 20 == 0:
                    print(scanned, selected, flush=True)
            if all(selected[k] >= count or scanned[k] >= 4000 for k in ['real', 'ai_generated']):
                break
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'screen.json').write_text(json.dumps(dict(scanned=scanned, rows=rows)), encoding='utf-8')
    for start in range(0, len(rows), 64):
        sheet = Image.new('RGB', (8*145, 8*135))
        draw = ImageDraw.Draw(sheet)
        for i, row in enumerate(rows[start:start+64]):
            with Image.open(cache / row['path']) as image:
                image.thumbnail((143, 114))
                x, y = i % 8 * 145, i // 8 * 135
                sheet.paste(image, (x, y))
                draw.text((x, y + 115), str(start+i), fill='white')
        sheet.save(OUT / f'screen-{start}.jpg', quality=92)
    print(scanned, selected)


def collect(cache, choices):
    screening = json.loads((OUT / 'screen.json').read_text(encoding='utf-8'))
    dst = data_location('field_raw') / 'community'
    proof = data_location('field_provenance') / 'community'
    manifests = data_location('field_manifest')
    for folder in [dst, proof, manifests]:
        folder.mkdir(parents=True, exist_ok=True)
    entries = []
    for index, scene in choices.items():
        row = screening['rows'][int(index)]
        payload = (cache / row['path']).read_bytes()
        if hashlib.sha256(payload).hexdigest() != row['sha']:
            raise ValueError(index)
        key = 'cf_' + row['sha'][:16]
        path = dst / (key + Path(row['path']).suffix)
        if not path.exists():
            path.write_bytes(payload)
        if path.read_bytes() != payload:
            raise ValueError(path)
        entries.append(dict(sample_id=key, group=key, path=str(path), source='CommunityForensics',
                            origin=f"https://huggingface.co/datasets/{SOURCE}/tree/{row['revision']}",
                            label={'real':'real', 'ai_generated':'fake'}[row['label']], scene=scene,
                            sha256=row['sha'], task='generation', metadata=row, screen_index=index))
    (proof / 'README.md').write_bytes((cache / 'catalog/CommunityForensics-Small.README.md').read_bytes())
    (proof / 'screen.json').write_text(json.dumps(dict(scanned=screening['scanned'], choices=choices,
            candidates=[row['sha'] for row in screening['rows']]), ensure_ascii=False), encoding='utf-8')
    (manifests / 'local.jsonl').write_text(''.join(json.dumps(e, ensure_ascii=False) + '\n' for e in entries), encoding='utf-8')
    print(Counter(e['label'] for e in entries))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('cache', type=Path)
    parser.add_argument('--count', type=int, default=96)
    parser.add_argument('--choices', type=Path)
    args = parser.parse_args()
    if args.choices:
        collect(args.cache, json.loads(args.choices.read_text(encoding='utf-8')))
    else:
        screen(args.cache, args.count)
