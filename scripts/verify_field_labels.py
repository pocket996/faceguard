"""Read-only CommunityForensics-Small audit for the selected local field photos.

Read only metadata columns in Arrow. The pinned uncompressed shards also allow
seeking over unwanted image bytes and checking the hashes of selected rows.
Fail on a layout change rather than guessing an image offset.
"""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import sys

import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from faceguard.data_locations import data_location

REVISION = '6c539a534c07917307c381f5af4053c6091b5278'
DATASET = 'OwensLab/CommunityForensics-Small'
OUT = ROOT / 'outputs/field-20261227'
COLUMNS = ['image_name', 'model_name', 'label', 'real_source', 'split',
           'architecture', 'format', 'resolution', 'subset', 'prompt', 'nsfw_flag']


def require(condition, context):
    if not condition:
        raise ValueError(context)


def varint(number):
    result = bytearray()
    while number >= 128:
        result.append((number & 127) | 128)
        number >>= 7
    result.append(number)
    return bytes(result)


def read_image_hashes(path, meta, wanted):
    """Narrow reader for these specific V1 pages, not a general Parquet parser.

    First 1024 values use a dictionary with strictly sequential indices,
    followed by two PLAIN pages. Check the index stream, all-present definition
    levels, page sizes and column bounds before accepting any row hashes.
    https://parquet.apache.org/docs/file-format/data-pages/encodings/
    """
    col = meta.row_group(0).column(4)
    require(meta.num_row_groups == 1 and col.path_in_schema == 'image_data'
            and col.compression == 'UNCOMPRESSED' and meta.num_rows in (2992, 2993), path)
    # RLE_DICTIONARY stores 10-bit, little-endian groups of eight indices.
    indices = b''.join(sum((i+j) << (10*j) for j in range(8)).to_bytes(10, 'little')
                       for i in range(0, 1024, 8))
    end = col.dictionary_page_offset + col.total_compressed_size
    result = {}
    with path.open('rb', buffering=0) as stream:
        stream.seek(col.dictionary_page_offset)
        for page, count in enumerate((1024, 1024, 1024, meta.num_rows-2048)):
            start = stream.tell()
            header = stream.read(8192)
            # V1 compact Thrift PageHeader: type, uncompressed and compressed sizes.
            kind = 4 if page == 0 else 0
            require(header.startswith(bytes([21, kind, 21])), (path, page))
            size = 0
            for i, value in enumerate(header[3:8]):
                size |= (value & 127) << (7*i)
                if value < 128:
                    break
            require(size % 2 == 0, (path, page, 'page size'))
            body_size = size // 2
            prefix = bytes([21, kind]) + (b'\x15' + varint(size)) * 2
            if not page:
                prefix += bytes.fromhex('4c1580101500120000')
                offset = len(prefix)
            else:
                prefix += b'\x2c\x15' + varint(2*count) + bytes([21, 16 if page == 1 else 0])
                levels = b'\x03\x00\x00\x00' + varint(2*count) + b'\x01'
                offset = header.find(levels, len(prefix))
                require(offset >= len(prefix), (path, page, 'definition levels'))
            require(header.startswith(prefix), (path, page, 'page encoding'))
            boundary = start + offset + body_size
            require(boundary <= end, (path, page, 'column bounds'))
            stream.seek(start + offset + (len(levels) if page else 0))
            if page == 1:
                require(start == col.data_page_offset, path)
                packed = stream.read(boundary - stream.tell())
                # Three packed runs containing 63, 63 and 2 groups.
                expected = (b'\x0a\x7f' + indices[:630] + b'\x7f' + indices[630:1260]
                            + b'\x05' + indices[1260:])
                require(packed == expected, (path, 'nonsequential dictionary'))
                continue
            first = max(page-1, 0) * 1024
            for n in range(first, first+count):
                length = int.from_bytes(stream.read(4), 'little')
                require(0 < length <= min(16_000_000, boundary-stream.tell()), (path, n))
                if n in wanted:
                    result[n] = sha256(stream.read(length)).hexdigest()
                else:
                    stream.seek(length, 1)
            require(stream.tell() == boundary, (path, page, 'page bounds'))
        require(stream.tell() == end and result.keys() == wanted, path)
    return result


def verify(cache, rows):
    by_shard = defaultdict(list)
    for row in rows:
        meta = row['metadata']
        require(meta['revision'] == REVISION and meta['source'] == DATASET, row['sample_id'])
        shard, name = meta['origin'].split('::')
        by_shard[shard].append((row, name))
    results = []
    for filename, samples in by_shard.items():
        path = cache / 'raw' / DATASET.replace('/', '__') / REVISION / filename
        by_name = defaultdict(list)
        names = {name for _, name in samples}
        with pq.ParquetFile(path) as file:
            pos = 0
            for batch in file.iter_batches(batch_size=256, columns=COLUMNS, use_threads=False):
                for item in batch.to_pylist():
                    if item['image_name'] in names:
                        by_name[item['image_name']].append((pos, item))
                    pos += 1
            wanted = {n for hits in by_name.values() for n, _ in hits}
            hashes = read_image_hashes(path, file.metadata, wanted)
        for row, name in samples:
            meta, key = row['metadata'], row['sample_id']
            hits = by_name[name]
            matches = [(n, item) for n, item in hits if hashes[n] == row['sha256']]
            require(len(matches) == 1, (key, 'Parquet image byte match', len(matches)))
            n, item = matches[0]
            prompt = item.pop('prompt')
            label = {0: 'real', 1: 'fake'}[item['label']]
            checks = dict(
                label=label == row['label'] and meta['label'] == ('real' if label == 'real' else 'ai_generated'),
                split=item['split'] == meta['split'],
                model=item['model_name'] == meta['generator'],
                prompt_hash=(sha256(prompt.encode()).hexdigest() if prompt else '') == meta['group_id'],
                cache=sha256((cache / meta['path']).read_bytes()).hexdigest() == hashes[n] == meta['sha'],
                copy=sha256(Path(row['path']).read_bytes()).hexdigest() == hashes[n],
            )
            require(all(checks.values()), (key, checks))
            results.append(dict(sample_id=key, shard=filename, row_zero_based=n, sha256=hashes[n],
                                same_name=len(hits), label=label, scene=row['scene'],
                                source_record=item, checks=checks))
        print(len(results), filename, flush=True)
    return results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('cache', type=Path)
    args = parser.parse_args()
    manifest = data_location('field_manifest') / 'local.jsonl'
    rows = [json.loads(line) for line in manifest.read_text(encoding='utf-8').splitlines()]
    require(len(rows) == len({row['sha256'] for row in rows}) > 0, 'Missing or duplicate image')
    verified = verify(args.cache, rows)
    summary = {}
    for label in ('real', 'fake'):
        subset = [r for r in verified if r['label'] == label]
        summary[label] = dict(count=len(subset), scenes=Counter(r['scene'] for r in subset))
        for col in ('format', 'model_name', 'architecture', 'subset', 'split', 'real_source'):
            summary[label][col] = Counter(r['source_record'][col] for r in subset)
    report = dict(dataset=DATASET, revision=REVISION,
                  manifest_sha256=sha256(manifest.read_bytes()).hexdigest(),
                  same_name_conflicts=sum(r['same_name'] > 1 for r in verified),
                  shards=len({r['shard'] for r in verified}), summary=summary, rows=verified)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'local-label-audit.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print('Verified', len(verified), 'rows in', report['shards'], 'shards')


if __name__ == '__main__':
    main()
