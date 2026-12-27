"""Export the displayed batch comparison without copying free text or source media."""
from collections import Counter
from datetime import datetime
from pathlib import Path
import re

from PySide6.QtCore import QIODevice, QSaveFile

from .batch_diff import _KINDS


_POSITIONS = {
    '照片': re.compile(r'照片|P[0-9]{3,10}(?: → P[0-9]{3,10})?'),
    '视频': re.compile(r'帧 [0-9]{1,12}(?: · #[0-9]{1,10}(?: → #[0-9]{1,10})?)?'),
}
_TASKS = {'照片': ('整脸生成', '面部篡改', '定位'), '视频': ('单脸篡改', '定位', '采样')}
_STATES = {
    '定位': ('有框', '无对应框', '有记录', '未找到脸', '未分类', '有未分类', '—'),
    '采样': ('已采样', '未采样'),
}
_VERDICT = re.compile(r'无判分|(?:需复核|未提示|判定不明)(?: (?:0\.[0-9]{4}|1\.0000))?')
_COLUMNS = ('序号', '差异类型', '位置', '任务', '左侧记录', '左阈值', '右侧记录', '右阈值')


def _side(label, side):
    code, number, stamp = side.get('batch'), side.get('number'), side.get('time')
    if not isinstance(code, str) or not re.fullmatch('[0-9A-Fa-f]{1,10}', code):
        code = '未记录'
    order = f'第 {number} 批' if type(number) is int and 0 < number < 2**63 else '批号未记录'
    try:
        stamp = datetime.strptime(stamp, '%Y-%m-%d %H:%M:%S').strftime('%Y-%m-%d %H:%M:%S')
    except (TypeError, ValueError):
        stamp = '时间未记录'
    ids = side.get('modelIds')
    models = []
    for key, name in (('generation', '整脸生成'), ('manipulation', '面部篡改')):
        if isinstance(ids, dict) and key in ids:
            value = ids[key]
            valid = isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)
            models.append(name + ' ' + (value[:10] if valid else '未记录'))
    return [f'{label}    {order}    批次短码 {code}    {stamp}',
            '模型 SHA-256 前 10 位    ' + ('    '.join(models) or '未记录')]


def _line(number, row, media):
    # "detail" includes unrestricted quality text. Thresholds come exclusively
    # from the numeric pair, never from a substring of the rendered detail.
    invalid = ValueError(f'第 {number} 行差异记录无效，请重新对比。')
    if not isinstance(row, dict):
        raise invalid
    kind, task, label = row.get('kind'), row.get('task'), row.get('label')
    states = row.get('before'), row.get('after')
    if (not isinstance(kind, str) or kind not in _KINDS or task not in _TASKS[media]
            or not isinstance(label, str) or not _POSITIONS[media].fullmatch(label)):
        raise invalid
    limits = ['—', '—']
    if task in _STATES:
        if not all(text in _STATES[task] for text in states):
            raise invalid
    else:
        pair = row.get('thresholds')
        if (not isinstance(pair, (tuple, list)) or len(pair) != 2
                or not all(isinstance(text, str) and _VERDICT.fullmatch(text) for text in states)):
            raise invalid
        for i, value in enumerate(pair):
            if value is not None:
                if type(value) not in (int, float) or not 0 <= value <= 1:
                    raise invalid
                limits[i] = f'{value:.4f}'
    return '\t'.join((str(number), _KINDS[kind], label, task,
                      states[0], limits[0], states[1], limits[1]))


def _content(comparison):
    if not isinstance(comparison, dict):
        raise ValueError('请先生成批次对比。')
    diff, sides = comparison.get('diff'), comparison.get('sides')
    if (not isinstance(diff, dict) or diff.get('available') is not True
            or not isinstance(diff.get('rows'), list) or not diff['rows']):
        raise ValueError('当前没有可导出的差异记录，请先对比可对齐的批次。')
    if (not isinstance(sides, (list, tuple)) or len(sides) != 2
            or not all(isinstance(s, dict) for s in sides)
            or sides[0].get('media') not in ('照片', '视频') or sides[1].get('media') != sides[0]['media']):
        raise ValueError('两侧批次信息不完整，请重新对比。')
    media, rows = sides[0]['media'], diff['rows']
    details = [_line(i, row, media) for i, row in enumerate(rows, 1)]
    counts = Counter(row['kind'] for row in rows)
    lines = ['谛听 · FaceGuard  批次差异清单', '', f'{media}    比较方向为甲 → 乙',
             *_side('甲（左侧基准）', sides[0]), *_side('乙（右侧对照）', sides[1]), '',
             f'分类汇总    共 {len(rows)} 条记录']
    lines.extend(f'{name}    {counts[key]} 条' for key, name in _KINDS.items())
    lines.extend(['', '阅读提示',
                  '按检测框位置对齐，逐脸分项比较。判定一致包含两侧均未找到脸的记录。',
                  '两批的模型或阈值可能不同。新增和消失的提示需要人工复核，不能直接当作误报或漏报。',
                  '以保存的判定为准。分数和阈值保留四位小数，缺失或不适用的阈值以“—”表示。'])
    if media == '视频':
        lines.append('仅比较共同采样帧中的单脸判定。采样差异单列，不计入新增提示或提示消失。')
    lines.extend(['', '逐条明细', '\t'.join(_COLUMNS), *details])
    return ('\r\n'.join(lines) + '\r\n').encode('utf-8-sig')


def export_diff(path, comparison):
    """Write every comparison row in display order, atomically replacing a TXT file."""
    try:
        target = Path(path)
    except TypeError:
        raise ValueError('请选择有效的保存位置。') from None
    if target.suffix.lower() != '.txt' or '\0' in str(target):
        raise ValueError('批次差异清单请保存为 .txt。')
    data = _content(comparison)
    device = QSaveFile(str(target))
    device.setDirectWriteFallback(False)
    if not device.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError('无法创建清单，请检查保存位置。')
    try:
        if device.write(data) != len(data) or not device.commit():
            raise OSError('差异清单写入失败，请检查磁盘空间与文件占用。')
    except BaseException:
        if device.isOpen():
            device.cancelWriting()
            device.commit()
        raise
