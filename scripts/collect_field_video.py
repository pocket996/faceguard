"""Collect 24 paired RTFS-10K scenes without using any detector outputs.

One distinct source video ID and swap photo per pair. These IDs do not
identify people. Keep the authors' CSV rows, original MP4s and license notes.
"""
import csv
import hashlib
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, build_opener

import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.data_locations import data_location

REVISION = '83063ae33220e8da968587d4365bd986c7005835'
# Ordered "relative_path sha256\n" from the pinned HF revision's ?blobs=true
# LFS index. This also checks previously cached files on an offline rerun.
SELECTION_SHA256 = '3878364a047985012194fb41de887dd4123b15025dfa25ad6882a2d8ad9c31e3'
PAGE = 'https://huggingface.co/datasets/kontur-ai/rtfs-10k'
BASE = f'{PAGE}/resolve/{REVISION}/'
RAW = data_location('field_raw') / 'video'
META = data_location('field_provenance') / 'video'
MANIFEST = data_location('field_manifest') / 'video.jsonl'
TABLES = {
    'README.md': '72f7a92dab5b5ec9c7a82b05fb2095513a6d7f7650088588ae1984132b4bb6ae',
    'videos.csv': 'f357c328896b92f595f0916b690d3c62b8a64dd686e480a460a1cd847c165a6c',
    'photos.csv': '15d5c172772c893767943ef9ca9ca4a3feb225f0fc6035a7e37e92df78871242',
    'inswapper.csv': 'ca242086edf15675a86d3732953935db94043178da58ae2fd195a419f3c4caa9',
    'uniface.csv': 'd793b65edc524b5309005ae0b50a67e73fcc16f0476ea5fc7196cc6428af511a',
}
LIMIT = 950_000_000
TRANSFER_LOCK = Lock()
downloaded = 0


class LinkedDigest(HTTPRedirectHandler):
    """Capture the immutable LFS SHA-256 before following a signed media link."""
    digest = None

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith('https://'):
            raise ValueError('Expected an HTTPS redirect')
        if req.full_url.startswith(BASE):
            self.digest = headers.get('X-Linked-ETag', '').strip('"')
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def retrieve(relative):
    global downloaded
    video = relative.endswith('.mp4')
    target = (RAW if video else META) / relative
    if target.is_file():
        return target
    limit = 16_000_000 if video else 2_000_000
    for attempt in range(3):
        try:
            location = LinkedDigest()
            with build_opener(location).open(BASE + relative, timeout=35) as response:
                size = int(response.headers.get('Content-Length', '0'))
                if response.status != 200 or not 0 < size <= limit:
                    raise ValueError(f'Unexpected size for {relative}: {size}')
                with TRANSFER_LOCK:
                    if downloaded + size > LIMIT:
                        raise ValueError('Download budget exceeded')
                    downloaded += size
                body = response.read(size)
            if len(body) != size:
                raise OSError('Truncated download')
            if video and location.digest != hashlib.sha256(body).hexdigest():
                raise ValueError(f'Unexpected LFS hash for {relative}: {location.digest}')
            target.parent.mkdir(parents=True, exist_ok=True)
            temp = target.with_suffix(target.suffix + '.part')
            temp.write_bytes(body)
            temp.replace(target)
            return target
        except OSError as exc:
            if attempt == 2 or isinstance(exc, HTTPError) and exc.code < 500:
                raise
            time.sleep(2 ** attempt)


def table(name):
    with (META / f'{name}.csv').open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def tags(value):
    return {s.strip() for s in value.split(';')}


def select():
    """Four distinct sources per stratum, one manipulation per source."""
    videos = {r['filename']: r for r in table('videos')}
    photos = {r['filename']: r for r in table('photos')}
    used_ids, used_photos = set(), set()
    candidates = {}
    for generator in ('inswapper', 'uniface'):
        candidates[generator] = sorted(
            table(generator), key=lambda r: hashlib.sha256(r['filename'].encode()).digest())
    for key in ('dark', 'outdoor', 'gesticulation', 'head rotation', 'bright', 'average'):
        for generator in ('inswapper', 'uniface'):
            for gender in ('woman', 'man'):
                for swap in candidates[generator]:
                    v, p = videos.get(swap['video']), photos.get(swap['photo'])
                    if not v or not p or v['id'] in used_ids or p['filename'] in used_photos:
                        continue
                    if not {key, gender} <= tags(v['tags']) or not v['original_link']:
                        continue
                    if 'child' in v['tags'] + p['tags'] + swap['photo_tags'] + swap['video_tags']:
                        continue
                    if not 5 <= float(v['end_time']) - float(v['start_time']) <= 12:
                        continue
                    if float(v['size']) >= 5000 or swap['success'] != 'True' or generator != swap['generator']:
                        continue
                    used_ids.add(v['id'])
                    used_photos.add(p['filename'])
                    yield key, v, swap
                    break
                else:
                    raise ValueError(f'Insufficient candidates: {key}, {generator}, {gender}')


SCENES = {'indoor': '室内', 'outdoor': '室外', 'bright': '明亮', 'dark': '暗光',
          'average': '普通光照', 'head rotation': '转头', 'gesticulation': '手势',
          'headphones': '耳机', 'hat': '帽子'}


def collect(job):
    key, video, swap, label = job
    fake = label == 'fake'
    name = swap['filename'] if fake else video['filename']
    folder = swap['generator'] if fake else 'original_videos'
    if not re.fullmatch(r'[a-zA-Z0-9_-]+\.mp4', name):
        raise ValueError(f'Invalid filename: {name}')
    relative = f'{folder}/{name}'
    path = retrieve(relative)
    signature = hashlib.sha256(path.read_bytes()).hexdigest()
    cap = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, 2])
    try:
        frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = cap.get(cv2.CAP_PROP_FPS)
        if not cap.isOpened() or frames < 2 or not fps > 0 or not cap.read()[0]:
            raise ValueError(f'Invalid video: {name}')
        cap.set(cv2.CAP_PROP_POS_FRAMES, frames // 2)
        if not cap.read()[0]:
            raise ValueError(f'Unreadable midpoint: {name}')
    finally:
        cap.release()
    scene = '、'.join(value for tag, value in SCENES.items() if tag in tags(video['tags']))
    return dict(
        sample_id=f'rtfs-{signature[:14]}', path=str(path.resolve()), source='RTFS-10K',
        group='rtfs-' + video['id'], label=label, task='manipulation', scene=scene,
        sha256=signature, origin=BASE + relative, original_url=video['original_link'],
        original_video=video['filename'], generator=folder if fake else '',
        source_photo=swap['photo'] if fake else '', stratum=key, video_tags=video['tags'],
        additional_features=swap['additional_features'] if fake else '',
        size=path.stat().st_size, frames=frames, fps=fps, revision=REVISION,
    )


def save(path, content):
    if path.is_file() and path.read_text(encoding='utf-8') == content:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(content, encoding='utf-8')
    try:
        tmp.replace(path)
    except PermissionError:
        if path != MANIFEST:
            raise
        # Preserve a complete snapshot when a Windows reader holds the old file.
        path = MANIFEST.with_suffix('.next.jsonl')
        tmp.replace(path)
        print(f'Current manifest busy. Complete sample staged at {path}', flush=True)
    return path


def verify_selection(results):
    if len(results) != 48 or len({r['sample_id'] for r in results}) != len(results):
        raise ValueError('Incomplete sample or duplicate video')
    digest = hashlib.sha256()
    for r in results:
        digest.update(f"{r['origin'].removeprefix(BASE)} {r['sha256']}\n".encode())
    if digest.hexdigest() != SELECTION_SHA256:
        raise ValueError('Local video files differ from the selected release')


def receipt_for(results, manifest):
    receipt_path = META / 'receipt.json'
    created = datetime.now(timezone.utc).isoformat()
    digest = hashlib.sha256(manifest.read_bytes()).hexdigest()
    if receipt_path.exists():
        previous = json.loads(receipt_path.read_text(encoding='utf-8'))
        if previous['manifest_sha256'] == digest:
            created = previous['collected_at']
    receipt = dict(
        source=PAGE, commit=REVISION, license='CC BY-SA 4.0',
        license_url='https://creativecommons.org/licenses/by-sa/4.0/',
        note='只使用已发布视频。作者说明照片原始链接需要保留，实际 photos.csv 缺少链接。'
             '保留换脸照片编号，不另取照片，不推定上游素材另行授权。',
        collected_at=created, metadata=TABLES, selection_sha256=SELECTION_SHA256,
        manifest_sha256=digest,
        samples=len(results), bytes=sum(r['size'] for r in results))
    save(receipt_path, json.dumps(receipt, ensure_ascii=False, indent=2))
    print(receipt['samples'], receipt['bytes'], receipt['manifest_sha256'])


def main():
    with ThreadPoolExecutor(4) as pool:
        for path in pool.map(retrieve, TABLES):
            if hashlib.sha256(path.read_bytes()).hexdigest() != TABLES[path.name]:
                raise ValueError(f'Invalid pinned metadata: {path}')
        jobs = [(*pair, label) for pair in select() for label in ('real', 'fake')]
        print(f'Collecting {len(jobs)} files', flush=True)
        results = []
        for record in pool.map(collect, jobs):
            results.append(record)
            if len(results) % 2 == 0:
                print(len(results), record['group'], record['generator'], flush=True)
    verify_selection(results)
    manifest = save(MANIFEST, ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in results))
    receipt_for(results, manifest)


if __name__ == '__main__':
    main()
