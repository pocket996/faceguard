"""Verify the four field manifests and preview the catalog update. Pass --apply to write."""
import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.data_locations import DATA_ROOT, data_location

LAYERS = {
    'field_raw': '现场回归原片',
    'field_processed': '同源受控条件图',
    'field_manifest': '现场回归样本清单',
    'field_evaluation': '现场回归冻结索引与核验材料',
    'field_provenance': '来源凭据与标注',
}
MANIFESTS = ('photos.jsonl', 'local.jsonl', 'conditions.jsonl', 'video.jsonl')
STATUS = '非商用本地研究，回归待核，未经训练授权'
SOURCES = {
    'photos.jsonl': 'dlib 人脸框仅用于定位。PASCAL VOC 2011 照片须逐图核对 Flickr 条款。'
                    'LucaCorvitto/DeepFake-Faces-Stimuli 合成人像的数据卡标注 MIT。',
    'local.jsonl': 'OwensLab/CommunityForensics-Small 本地缓存，数据卡标注 CC BY-NC-SA 4.0。',
    'conditions.jsonl': '同源受控派生图，沿用原片许可，按来源分组核对，不能作为独立样本计数。',
    'video.jsonl': 'kontur-ai/rtfs-10k 数据卡标注 CC BY-SA 4.0，保留上游视频来源与署名要求。',
}
BEGIN = '<!-- faceguard:field-20261227:begin -->'
END = '<!-- faceguard:field-20261227:end -->'


def encoded(data):
    return (json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def counts(rows):
    return dict(rows=len(rows), groups=len({r['group'] for r in rows}),
                **{f'by_{key}': dict(sorted(Counter(r[key] for r in rows).items()))
                   for key in ('task', 'source', 'label')})


def verify(dirs):
    summaries, samples, hashes = {}, {}, set()
    for name in MANIFESTS:
        path = dirs['field_manifest'] / name
        if path.is_symlink():
            raise ValueError(f'清单不能是符号链接 {path}')
        payload = path.read_bytes()
        rows = []
        for line_no, line in enumerate(payload.decode('utf-8-sig').splitlines(), 1):
            if not line.strip():
                continue
            row = json.loads(line)
            fields = ('sample_id', 'sha256', 'source', 'task', 'label', 'group', 'path')
            if not isinstance(row, dict) or not all(
                    isinstance(row.get(k), str) and row[k].strip() for k in fields):
                raise ValueError(f'{name} 第 {line_no} 行缺少样本字段')
            key, checksum = row['sample_id'], row['sha256'].lower()
            if key in samples or checksum in hashes:
                raise ValueError(f'{name} 样本编号或内容重复 {key}')
            if row['task'] not in ('generation', 'manipulation', 'location') or row['label'] not in (
                    ('unknown',) if row['task'] == 'location' else ('real', 'fake')):
                raise ValueError(f'{name} 任务与标签不匹配 {key}')
            media = Path(row['path'])
            if not media.is_absolute() or not media.is_file() or not any(
                    media.resolve().is_relative_to(dirs[k]) for k in ('field_raw', 'field_processed')):
                raise ValueError(f'{name} 样本缺失或不在本批数据目录 {key}')
            with media.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != checksum:
                    raise ValueError(f'{name} SHA-256 校验失败 {key}')
            hashes.add(checksum)
            samples[key] = row
            rows.append(row)
        if not rows:
            raise ValueError(f'空清单 {path}')
        summaries[name] = dict(sha256=sha(payload), **counts(rows))
    return dict(status=STATUS, sources=SOURCES, manifests=summaries, **counts(samples.values()))


def inventory(folder, index, size):
    files = {p: p.stat().st_size for p in folder.rglob('*') if p.is_file()}
    if folder == index.parent:
        files[index] = size  # Include the planned file in previews, once.
    ext = Counter(p.suffix.lower() for p in files)
    return dict(files=len(files), bytes=sum(files.values()),
                image_files=sum(ext[e] for e in ('.jpg', '.jpeg', '.png', '.webp', '.bmp', '.tif', '.tiff')),
                video_files=sum(ext[e] for e in ('.mp4', '.mov', '.mkv', '.avi', '.webm', '.m4v')),
                parquet_files=ext['.parquet'])


def keyed(entries):
    result = {}
    for item in entries:
        key = item.get('dataset_id')
        if not key or key in result or None in item:
            raise ValueError('总表存在无效或重复的 dataset_id，已保留原文件')
        result[key] = item
    return result


def catalogs(root, updates):
    json_path, csv_path = root / 'DATA_CATALOG.json', root / 'DATA_CATALOG.csv'
    catalog = json.loads(json_path.read_text('utf-8-sig')) if json_path.exists() else {}
    if Path(catalog.setdefault('root', str(root))).resolve() != root:
        raise ValueError('总表根目录与目标目录不符，不能改写原路径映射')
    catalog.setdefault('count_scope', '按目录统计实际文件和字节，含派生图、清单与凭据。同源样本可能对应多个文件。')
    entries = keyed(catalog.get('entries', []))
    table, fields = {}, []
    if csv_path.exists():
        with csv_path.open(encoding='utf-8-sig', newline='') as stream:
            reader = csv.DictReader(stream)
            fields = reader.fieldnames or []
            if fields and ('dataset_id' not in fields or len(set(fields)) != len(fields)):
                raise ValueError('CSV 总表列名无效')
            table = keyed(reader)
    # Preserve extra metadata in either representation, including CSV-only rows.
    for key in dict.fromkeys([*entries, *table, *updates]):
        item = entries.setdefault(key, table.get(key, {}).copy())
        row = table.setdefault(key, item.copy())
        if key in updates:
            for record in (item, row):
                if record.get('directory') and Path(record['directory']).resolve() != Path(updates[key]['directory']):
                    raise ValueError(f'旧条目与本次目录冲突 {key}')
                record.update(updates[key])
        fields.extend(k for k in row if k not in fields)
    catalog['entries'] = list(entries.values())
    output = io.StringIO(newline='')
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    writer.writerows(table.values())
    return {json_path: encoded(catalog), csv_path: output.getvalue().encode('utf-8-sig')}


def readme(path, dirs, updates, index, summary):
    original = path.read_bytes().decode() if path.exists() else '# FaceGuard 统一数据入口\n'
    lines = [BEGIN, '## 2026-12-27 照片与视频回归核验', '',
             f'{STATUS}。登记范围限下列目录，未核实再分发许可。', '',
             f'[数据总表](DATA_CATALOG.csv) · [JSON 总表](DATA_CATALOG.json) · '
             f'[冻结索引]({index.relative_to(path.parent).as_posix()})', '',
             '| 目录 | 文件数 | 字节数 |', '| --- | ---: | ---: |']
    for key, target in dirs.items():
        row = updates[key]
        lines.append(f"| [{row['name']}]({target.relative_to(path.parent).as_posix()}/) "
                     f"| {row['files']:,} | {row['bytes']:,} |")
    lines.extend(['', f"四份清单合计 {summary['rows']} 条记录，{summary['groups']} 个来源组。"
                      '样本编号与文件 SHA-256 已逐项核对。文件计数包含清单、凭据和派生图。', ''])
    for name, info in summary['manifests'].items():
        location = (dirs['field_manifest'] / name).relative_to(path.parent).as_posix()
        lines.append(f"- [{name}]({location}) 共 {info['rows']} 条。{SOURCES[name]}")
    lines.append(END)
    block = ('\r\n' if '\r\n' in original else '\n').join(lines)
    if BEGIN not in original and END not in original:
        return (original + ('\n' if original.endswith('\n') else '\n\n') + block + '\n').encode()
    if original.count(BEGIN) != 1 or original.count(END) != 1 or original.index(END) < original.index(BEGIN):
        raise ValueError('README 中的登记区标记不完整，已保留原文件')
    return (original[:original.index(BEGIN)] + block + original[original.index(END)+len(END):]).encode()


def write(path, data):
    if path.exists() and path.read_bytes() == data:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        stream.write(data)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def run(root, apply=False):
    root = Path(root).resolve()
    dirs = {key: data_location(key, root) for key in LAYERS}
    if any(folder.resolve() != folder for folder in dirs.values()):
        raise ValueError('批次目录不能重定向到其他路径')
    summary = verify(dirs)
    payload = encoded(summary)
    digest = sha(payload)
    index = dirs['field_evaluation'] / f'manifest-index-{digest[:16]}.json'
    if index.exists() and index.read_bytes() != payload:
        raise ValueError(f'冻结索引与预期内容不一致 {index}')
    updates = {}
    for key, folder in dirs.items():
        updates[key] = dict(dataset_id=key, name=LAYERS[key],
                            layer=folder.relative_to(root).parts[0], status=STATUS,
                            directory=str(folder), **inventory(folder, index, len(payload)),
                            manifest_index=index.relative_to(root).as_posix(), index_sha256=digest)
    readme_path = root / 'README.md'
    plan = {index: payload, **catalogs(root, updates),
            readme_path: readme(readme_path, dirs, updates, index, summary)}
    if apply:
        for name, info in summary['manifests'].items():
            if sha((dirs['field_manifest'] / name).read_bytes()) != info['sha256']:
                raise ValueError(f'核验期间清单已变化 {name}')
        for path, data in plan.items():
            write(path, data)
    return dict(applied=apply, index=str(index), **summary, entries=list(updates.values()))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=DATA_ROOT, help='统一数据根目录')
    parser.add_argument('--apply', action='store_true', help='通过校验后写入索引、总表和导航，默认只预览')
    args = parser.parse_args()
    sys.stdout.buffer.write(encoded(run(args.root, args.apply)))
