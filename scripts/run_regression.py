"""Replay a local pinned photo list with two installed generation models."""
import argparse
from collections import Counter
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from faceguard.regression_engine import run_regression
from faceguard.regression_io import MAX_ITEMS, export_report, load_manifest, manifest_digest, report_target
from faceguard.model_registry import checked_generation_profile, generation_profiles


def _count(value):
    number = int(value)
    if not 0 <= number <= MAX_ITEMS:
        raise argparse.ArgumentTypeError(f'请使用 0 至 {MAX_ITEMS} 的整数。')
    return number


def _parser():
    parser = argparse.ArgumentParser(
        description='按固定清单对比两种本机整脸生成模型。仅输出脱敏 JSON 和汇总。',
        epilog='退出码 0 表示通过，1 表示门禁未通过或样本不完整，2 表示输入、运行或写入失败。')
    parser.add_argument('--list-models', action='store_true', help='列出已安装且校验通过的模型 ID 和名称')
    parser.add_argument('--manifest', metavar='JSON', help='本机固定清单，运行时必填')
    parser.add_argument('--expect-manifest', metavar='SHA256', help='只运行与已有报告中 manifest_sha256 一致的清单')
    parser.add_argument('--output', metavar='JSON', help='脱敏结果，运行时必填，不能覆盖清单')
    parser.add_argument('--left', default='stable', metavar='ID', help='基准模型，默认 stable')
    parser.add_argument('--right', metavar='ID', help='对照模型，运行时必填')
    parser.add_argument('--min-paired', type=_count, default=1, metavar='N', help='共同有效照片最少张数，至少 1')
    parser.add_argument('--max-added', type=_count, metavar='N', help='右侧新增提示上限，含无标签照片')
    parser.add_argument('--max-new-fp', type=_count, metavar='N', help='真图新增误报上限，需有真图')
    parser.add_argument('--max-new-fn', type=_count, metavar='N', help='生成图新增漏报上限，需有生成图')
    parser.add_argument('--max-new-errors', type=_count, metavar='N', help='新增误报与漏报之和上限，需有标注')
    return parser


def _list_models():
    try:
        profiles = generation_profiles()
    except (OSError, ValueError, KeyError, TypeError):
        print('无法读取模型目录，请检查本地安装。', file=sys.stderr)
        return 2
    found = 0
    for profile in profiles:
        try:
            checked_generation_profile(profile['id'])
            print(profile['id'], profile['label'], sep='\t')
        except (OSError, ValueError, KeyError, TypeError):
            continue
        found += 1
    if not found:
        print('没有校验通过的本机模型。', file=sys.stderr)
        return 2
    return 0


def _check(report, args):
    def ratio(value, count):
        return f'{value} / {count}' if count else '—'

    s = report['summary']
    statuses = Counter(row['status'] for row in report['rows'])
    print(f"清单 {report['total']} 张，共同有效 {s['paired']} 张，其中有效标注 {s['labelled']} 张"
          f"（真图 {s['real']}，生成图 {s['fake']}），无有效标注 {s['unknown']} 张。")
    print(f"未配对    无脸 {statuses['no_face']}    重复 {statuses['duplicate']}    "
          f"标签冲突 {statuses['conflict']}    未对齐 {statuses['unaligned']}    "
          f"缺失 {statuses['missing']}    已变化 {statuses['changed']}    失败 {statuses['error']}")
    for name, key in [('左侧', 'left'), ('右侧', 'right')]:
        counts = s[key]
        print(f"{name}    提示 {ratio(counts['alerts'], s['paired'])}    "
              f"误报 {ratio(counts['fp'], s['real'])}    漏报 {ratio(counts['fn'], s['fake'])}")
    print(f"右侧新增提示 {s['added']} 张，提示消失 {s['removed']} 张，"
          f"新增误报 {s['new_fp']} 张，新增漏报 {s['new_fn']} 张。")
    failures = []
    if report['cancelled'] or s['conflict'] or any(statuses[k] for k in (
            'missing', 'changed', 'error', 'conflict', 'unaligned')):
        failures.append('清单未完整执行，或原件、标注、人脸对齐需核对')
    if s['paired'] < max(1, args.min_paired):
        failures.append('共同有效照片不足')
    for limit, value, denominator, metric, unit in (
            (args.max_added, s['added'], s['paired'], '新增提示', '共同有效照片'),
            (args.max_new_fp, s['new_fp'], s['real'], '新增误报', '真图'),
            (args.max_new_fn, s['new_fn'], s['fake'], '新增漏报', '生成图'),
            (args.max_new_errors, s['new_fp'] + s['new_fn'], s['labelled'], '新增错误', '有效标注')):
        if limit is None:
            continue
        if not denominator:
            failures.append(f'{metric}缺少{unit}，无法验收')
        elif value > limit:
            failures.append(f'{metric} {value} 张，超过上限 {limit} 张')
    if failures:
        print('门禁未通过。' + '。'.join(failures) + '。', file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    args = _parser().parse_args(argv)
    if args.list_models:
        if args.manifest or args.output or args.right or args.expect_manifest is not None:
            print('请单独使用 --list-models 查看模型。', file=sys.stderr)
            return 2
        return _list_models()
    if not args.manifest or not args.output or not args.right:
        print('请指定 --manifest、--output 和 --right。可用 --list-models 查看模型。', file=sys.stderr)
        return 2
    if args.left == args.right:
        print('请选择两个不同的模型。', file=sys.stderr)
        return 2
    try:
        target = report_target(args.output, args.manifest)
        items = load_manifest(args.manifest)
    except (OSError, ValueError):
        print('请检查本地清单、照片路径和结果位置。结果不能覆盖清单。', file=sys.stderr)
        return 2
    identity = manifest_digest(items)
    if args.expect_manifest is not None:
        if not re.fullmatch('[0-9a-fA-F]{64}', args.expect_manifest):
            print('预期清单指纹须为 64 位十六进制字符串。', file=sys.stderr)
            return 2
        if identity != args.expect_manifest.lower():
            print('清单内容、顺序或标注与预期不符，未运行评测或写入结果。', file=sys.stderr)
            return 1
    print('清单指纹', identity)
    try:
        report = run_regression(items, args.left, args.right)
    except (OSError, ValueError, RuntimeError, ImportError):
        print('回归执行失败，请检查模型编号、模型文件和推理环境。', file=sys.stderr)
        return 2
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        export_report(target, report)
    except (OSError, ValueError):
        print('结果未能保存，请检查回归记录和输出位置。', file=sys.stderr)
        return 2
    return _check(report, args)


if __name__ == '__main__':
    raise SystemExit(main())
