"""Collect a fixed, small research sample. No training or model-based selection.

Keep dlib's PASCAL VOC boxes separate from authenticity labels. Keep the original
PNG bytes from the generated-only stimuli dataset, not JPEG viewer previews.
"""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha1, sha256
from io import BytesIO
import json
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
import time
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.data_locations import data_location

RAW = data_location('field_raw').resolve() / 'photos'
RECORDS = data_location('field_provenance').resolve() / 'photos'
MANIFEST = data_location('field_manifest').resolve() / 'photos.jsonl'
DLIB = '16500906b0cdcb51a09db9879c4afcf8190009f3'
DLIB_INDEX = f'https://api.github.com/repos/davisking/dlib/contents/examples/faces?ref={DLIB}'
DLIB_FILES = f'https://raw.githubusercontent.com/davisking/dlib/{DLIB}/examples/faces/'
VOC_TERMS = 'https://www.robots.ox.ac.uk/~vgg/projects/pascal/VOC/voc2011/index.html'
STIMULI = 'LucaCorvitto/DeepFake-Faces-Stimuli'
REVISION = '28bd8dc650b0fa436205c93a7261855130f3009e'
HF_INDEX = f'https://huggingface.co/api/datasets/{STIMULI}/revision/{REVISION}?blobs=true'
HF_FILES = f'https://huggingface.co/datasets/{STIMULI}/resolve/{REVISION}/'


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
        f.write(data)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def fetch(path, url, *, git_blob=None, digest=None):
    """Verify pinned Git objects or LFS digests even when reusing local files."""
    def verify(data):
        if git_blob and sha1(f'blob {len(data)}\0'.encode() + data).hexdigest() != git_blob:
            raise ValueError(f'Git blob 校验失败 {path.name}')
        if digest and sha256(data).hexdigest() != digest:
            raise ValueError(f'SHA-256 校验失败 {path.name}')
        return data

    if path.exists():
        return verify(path.read_bytes())
    request = Request(url, headers={'User-Agent': 'FaceGuard-research-data/1.0'})
    for attempt in range(5):
        try:
            with urlopen(request, timeout=30) as response:
                data = verify(response.read(4 * 1024 * 1024))
            break
        except (OSError, ValueError):
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)
    save(path, data)
    return data


def locations():
    index = json.loads(fetch(RECORDS / 'dlib-files.json', DLIB_INDEX))
    blobs = {item['name']: item['sha'] for item in index}
    for xml in ('training.xml', 'testing.xml'):
        data = fetch(RECORDS / xml, DLIB_FILES + xml, git_blob=blobs[xml])
        for img in ElementTree.fromstring(data).findall('images/image'):
            name = img.attrib['file']
            if not re.fullmatch(r'\d{4}_\d{6}\.jpg', name):
                raise ValueError(name)
            size = tuple(int(img.attrib[key]) for key in ('width', 'height'))
            boxes, ignored = [], []
            for box in img.findall('box'):
                x, y, w, h = (int(box.attrib[key]) for key in ('left', 'top', 'width', 'height'))
                if min(x, y) < 0 or min(w, h) < 1 or x+w > size[0] or y+h > size[1]:
                    raise ValueError(f'标注越界 {name}')
                target = ignored if box.get('ignore') == '1' else boxes
                target.append([x, y, w, h])
            short = min(b[2] for b in boxes)
            sample = 'voc_' + Path(name).stem
            row = dict(sample_id=sample, source='dlib_voc2011', group=sample,
                       label='unknown', task='location', origin=DLIB_FILES + name,
                       scene=f'多人照片，标注 {len(boxes)} 张脸，最小框宽 {short} 像素',
                       boxes=boxes, ignore_boxes=ignored)
            yield row, name, size, dict(git_blob=blobs[name])


def generated():
    index = json.loads(fetch(RECORDS / 'stimuli-files.json', HF_INDEX))
    if index['sha'] != REVISION:
        raise ValueError('生成样本版本不符')
    files = {item['rfilename']: item for item in index['siblings']}
    card = fetch(RECORDS / 'stimuli-README.md', HF_FILES + 'README.md',
                 git_blob=files['README.md']['blobId'])
    if b'license: mit' not in card or b'realistic-vision-v51' not in card:
        raise ValueError('需核实生成来源和许可')
    groups = defaultdict(list)
    for name in files:
        match = re.fullmatch(r'generated/0-(\d+)-(\d+)\.png', name)
        if match:
            groups[int(match[1])].append((int(match[2]), name))
    keys = sorted(groups)
    if len(keys) < 24:
        raise ValueError('文件名分组少于 24 组')
    for i in range(24):
        choices = sorted(groups[keys[round(i * (len(keys) - 1) / 23)]])
        _, name = choices[len(choices) // 2]
        sample = 'luca_' + Path(name).stem.replace('-', '_')
        row = dict(sample_id=sample, source='luca_stimuli', group=sample,
                   label='fake', task='generation', origin=HF_FILES + name,
                   scene='Realistic Vision V5.1 合成人像')
        yield row, Path(name).name, None, dict(digest=files[name]['lfs']['sha256'])


def collect(job):
    row, name, size, verification = job
    path = RAW / row['source'] / name
    data = fetch(path, row['origin'], **verification)
    with Image.open(BytesIO(data)) as im:
        if im.format != ('JPEG' if size else 'PNG') or (size and size != im.size):
            raise ValueError(f'图片格式或尺寸与来源不符 {name}')
        im.load()
    row.update(path=str(path), sha256=sha256(data).hexdigest())
    print('verified', row['sample_id'], flush=True)
    return row


def main():
    jobs = [*locations(), *generated()]
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(collect, jobs))
    faces = sum(len(row.get('boxes', [])) for row in rows)
    if len(rows) != 33 or faces != 43 or len({row['sha256'] for row in rows}) != len(rows):
        raise ValueError('样本数、标注框数或去重检查失败')
    sources = {
        'dlib_voc2011': dict(index=DLIB_INDEX, annotations=[DLIB_FILES + name for name in
                             ('training.xml', 'testing.xml')], rights=VOC_TERMS,
                             note='dlib 示例框仅供定位核验。VOC2011 的 Database Rights 指向 Flickr 逐图条款，未核实再分发权。'),
        'luca_stimuli': dict(index=HF_INDEX, card=HF_FILES + 'README.md', license='MIT',
                             note='许可取自作者数据卡。generated/ 文件名中段数字升序等距取 24 组，各组末段数字排序取中间一张，偶数取靠后者。文件名无人口属性推定。'),
        'manifest_sha256': None,
    }
    lines = ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows).encode()
    sources['manifest_sha256'] = sha256(lines).hexdigest()
    save(RECORDS / 'sources.json', json.dumps(sources, ensure_ascii=False, indent=2).encode())
    save(MANIFEST, lines)
    print(MANIFEST, len(rows), 'photos,', faces, 'annotated faces')


if __name__ == '__main__':
    main()
