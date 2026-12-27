"""Run the product's automatic mode, retain its raw output and independent video rechecks."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from faceguard.data_locations import data_location
from faceguard.detection import DetectionWorker
from faceguard.recheck import recheck

OUT = ROOT / 'outputs/field-20261227'


def read_rows(file):
    return [json.loads(line) for line in file.read_text(encoding='utf-8-sig').splitlines() if line.strip()]


def samples(names):
    seen, hashes = set(), set()
    for name in names:
        for row in read_rows(data_location('field_manifest') / (name + '.jsonl')):
            key, path = row['sample_id'], Path(row['path'])
            if key in seen or row['sha256'] in hashes or not key.replace('_', '').replace('-', '').isalnum():
                raise ValueError(f'Duplicate/invalid sample {key}')
            if row['task'] not in ('location', 'generation', 'manipulation') or (
                    row['label'] not in (('unknown',) if row['task']=='location' else ('real', 'fake'))):
                raise ValueError(f'Invalid label {key}')
            if not any(path.resolve().is_relative_to(data_location(loc).resolve())
                       for loc in ('field_raw', 'field_processed')):
                raise ValueError(path)
            if hashlib.sha256(path.read_bytes()).hexdigest() != row['sha256']:
                raise ValueError(f'SHA-256 mismatch {key}')
            seen.add(key)
            hashes.add(row['sha256'])
            yield row


def save_json(file, payload):
    tmp = file.with_suffix('.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    tmp.replace(file)


def result_for(row):
    data = json.loads((OUT / 'raw' / (row['sample_id'] + '.json')).read_text(encoding='utf-8'))
    result = data['result']
    stat = Path(row['path']).stat()
    if (row['sha256'] != data['sha256'] or result['path'] != row['path']
            or result['source_signature'] != dict(size=stat.st_size, mtime_ns=stat.st_mtime_ns)):
        raise ValueError(f"Stale inference {row['sample_id']}")
    return result


def run(names, supplement=False, force=False):
    folder = OUT / ('recheck' if supplement else 'raw')
    folder.mkdir(parents=True, exist_ok=True)
    analyzer = None
    start = time.monotonic()
    if supplement:
        import cv2
        import torch
        torch.set_num_threads(2)
        cv2.setNumThreads(1)
    for n, row in enumerate(samples(names), 1):
        key, path = row['sample_id'], row['path']
        dest = folder / (key + '.json')
        if dest.exists() and not force:
            result = result_for(row)
            if not supplement or json.loads(dest.read_text(encoding='utf-8'))['detected_at'] == result['detected_at_beijing']:
                continue
        if supplement:
            result = result_for(row)
            record = recheck(path, result, start_seconds=0., end_seconds=result['duration_seconds'], budget=48)
            save_json(dest, dict(added=record, detected_at=result['detected_at_beijing']))
        else:
            worker = DetectionWorker(path, analyzer=analyzer)
            responses, errors = [], []
            worker.completed.connect(responses.append)
            worker.failed.connect(errors.append)
            worker.run()
            if not responses or responses[0].get('errors'):
                raise RuntimeError((key, errors or responses[0]['errors']))
            result, analyzer = responses[0], worker.analyzer
            save_json(dest, dict(sha256=row['sha256'], result=result))
        if n % 20 == 0 or result['media_type'] == 'video' or n == 1:
            print(n, key, result['faces'], round(time.monotonic()-start, 2), flush=True)
    print('Completed', names, round(time.monotonic()-start, 2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('names', nargs='+', choices=['local', 'photos', 'video', 'conditions'])
    parser.add_argument('--supplement', action='store_true', help='Recheck videos separately')
    parser.add_argument('--force', action='store_true', help='Replace cached inference for the requested samples')
    args = parser.parse_args()
    run(args.names, args.supplement, args.force)
