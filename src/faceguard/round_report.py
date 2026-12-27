"""Export the ordered, non-identifying fields of one case review round."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re

from PySide6.QtCore import QIODevice, QMarginsF, QSaveFile
from PySide6.QtGui import QGuiApplication, QPageLayout, QPageSize, QPdfWriter

from .report_export import _Report, CLAY, GOLD, INK, JADE, MUTED, RULE


_TITLE = '本轮复核报告'
_ACTIONS = {
    'verified': ('已核实', JADE), 'insufficient': ('依据不足', '#836333'),
    'pending': ('保留待核实', '#53767b'), 'remaining': ('未处理', '#586a64'),
    'skipped': ('跳过', '#746c83'), 'unavailable': ('不可用', CLAY),
}
_HINTS = (
    '未处理的条目仍在本轮待办中。保留待核实的意见已经保存，仍需进一步核实。',
    '跳过的条目可稍后重看。不可用表示对应记录已移除或状态发生变化。',
    '同一文件可有多条意见。问题分布只反映本轮选中的记录，不能用于评估模型性能。',
    '可在案例库搜索完整的 FG 编号，回查仍保留的意见。本报告不含原件、路径或备注。',
)
_COLUMNS = ('序号', '案例编号', '媒体', '任务', '问题类别', '本轮处理')
_BEIJING = timezone(timedelta(hours=8))


def _snapshot(rows, started):
    # Import lazily because CaseLibrary also calls the exporter from its worker.
    from .cases import LABELS

    if not isinstance(rows, (list, tuple)) or not rows:
        raise ValueError('本轮没有可导出的复核意见。')
    try:
        start = datetime.fromisoformat(started)
        if start.tzinfo is not None:
            start = start.astimezone(_BEIJING)
    except (TypeError, ValueError, OverflowError):
        raise ValueError('本轮开始时间无效。') from None
    entries, counts, groups, media = [], Counter(), defaultdict(Counter), Counter()
    labels = {k: set(LABELS[k].values()) for k in ('kind', 'task', 'issue')}
    for n, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f'第 {n} 条复核记录无效。')
        code, action = row.get('code'), row.get('action')
        if not isinstance(code, str) or not re.fullmatch(r'FG-[0-9A-F]{16}', code):
            raise ValueError(f'第 {n} 条案例编号无效。')
        if not isinstance(action, str) or action not in _ACTIONS:
            raise ValueError(f'第 {n} 条处理状态无效。')
        # Keep a closed vocabulary even for labels that came from an older store.
        values = []
        for field, allowed in labels.items():
            value = row.get(field + 'Label')
            values.append(value if isinstance(value, str) and value in allowed else '未记录')
        kind, task, issue = values
        entries.append((str(n), code, kind, task, issue, _ACTIONS[action][0]))
        media[kind] += 1
        counts[action] += 1
        groups[issue][action] += 1
    issues = sorted(groups.items(), key=lambda pair: (-sum(pair[1].values()), pair[0]))
    saved = sum(counts[key] for key in ('verified', 'insufficient', 'pending'))
    coverage = '     '.join(f'{key} {media[key]} 条' for key in ('照片', '视频', '未记录') if media[key])
    return dict(start=start.strftime('%Y-%m-%d %H:%M:%S'), entries=entries, saved=saved,
                coverage=coverage, counts=counts, issues=issues)


def _text_report(doc):
    lines = ['谛听 · FaceGuard  ' + _TITLE, '', '开始时间（北京时间）  ' + doc['start'],
             f"本轮共 {len(doc['entries'])} 条意见    已保存 {doc['saved']} 条", doc['coverage'],
             '', '处理概览', '已保存包括已核实、依据不足和保留待核实。']
    lines.extend(f"{label}  {doc['counts'][key]} 条" for key, (label, _) in _ACTIONS.items())
    lines.extend(['', '问题分布', '\t'.join(['问题类别', '合计', *(v[0] for v in _ACTIONS.values())])])
    for issue, group in doc['issues']:
        lines.append('\t'.join([issue, str(sum(group.values())), *(str(group[k]) for k in _ACTIONS)]))
    lines.extend(['', '阅读提示', *_HINTS, '', '逐条明细', '\t'.join(_COLUMNS)])
    lines.extend('\t'.join(row) for row in doc['entries'])
    return ('\n'.join(lines) + '\n').encode('utf-8-sig')


class _RoundPages(_Report):
    """Use the desktop report's fonts, two-pass pagination and drawing primitives."""
    def page(self):
        self.number += 1
        self.y = 114
        if not self.painter:
            return
        if self.number > 1 and not self.writer.newPage():
            raise OSError('无法创建下一页复核报告。')
        self.box(0, 0, self.writer.width(), self.writer.height(), '#fffefb')
        self.box(self.left, 48, 5, 23, GOLD)
        self.text(self.left + 18, 45, '谛听  ·  FaceGuard', 20, JADE, True)
        self.text(self.right, 48, '案例库    /    连续复核', 16, MUTED, right=True)
        self.box(self.left, 88, self.width, 2, JADE)
        self.box(self.left, self.bottom + 20, self.width, 1, RULE)
        self.text(self.left, self.bottom + 37, 'FaceGuard    /    本轮复核报告      按复核意见计数', 14, MUTED)
        self.text(self.right, self.bottom + 37, f'第 {self.number} 页    /    共 {self.total} 页',
                  14, MUTED, right=True)

    def section_title(self, title, caption=''):
        self.box(self.left, self.y + 6, 4, 19, GOLD)
        self.text(self.left + 16, self.y, title, 22, JADE, True)
        self.text(self.right, self.y + 5, caption, 15, MUTED, right=True)
        self.y += 42

    def summary(self):
        counts, total = self.doc['counts'], len(self.doc['entries'])
        self.text(self.left, self.y, _TITLE, 42, INK, True, serif=True)
        self.text(self.right, self.y + 18, '开始时间（北京时间）  ' + self.doc['start'], 16, MUTED, right=True)
        self.y += 72
        self.box(self.left, self.y, self.width, 68, '#edf3ed')
        self.text(self.left + 18, self.y + 18, f"本轮共 {total} 条意见      已保存 {self.doc['saved']} 条",
                  22, JADE, True)
        self.text(self.right - 18, self.y + 22, self.doc['coverage'], 16, MUTED, right=True)
        self.y += 93
        self.section_title('处理概览', '已保存包括已核实、依据不足和保留待核实')
        x = self.left
        for i, (key, (label, color)) in enumerate(_ACTIONS.items()):
            width = self.width * counts[key] / total
            if width:
                self.box(x, self.y, width, 14, color)
            x += width
            col = self.left + (i % 3) * self.width / 3
            top = self.y + 29 + (i // 3) * 33
            self.box(col, top + 7, 11, 11, color)
            self.text(col + 20, top, f'{label}  {counts[key]} 条', 17, INK)
        self.y += 111

    def distribution(self):
        self.section_title('问题分布', '按本轮问题类别汇总，单位为条')
        right_edges = [235, 322, 421, 539, 638, 722, self.width - 12]
        self.box(self.left, self.y, self.width, 36, JADE)
        self.text(self.left + 12, self.y + 7, '问题类别', 16, '#ffffff', True)
        for edge, heading in zip(right_edges, ['合计', *(v[0] for v in _ACTIONS.values())]):
            self.text(self.left + edge, self.y + 7, heading, 16, '#ffffff', True, right=True)
        self.y += 36
        for i, (issue, group) in enumerate(self.doc['issues']):
            if i % 2 == 0:
                self.box(self.left, self.y, self.width, 34, '#f1f4ef')
            self.text(self.left + 12, self.y + 6, issue, 16)
            for j, (edge, count) in enumerate(zip(right_edges, [sum(group.values()), *(group[k] for k in _ACTIONS)])):
                self.text(self.left + edge, self.y + 6, str(count), 16, INK if not j else MUTED,
                          not j, right=True)
            self.y += 34
        self.y += 22
        self.section_title('阅读提示')
        for hint in _HINTS:
            for line in self.wrap(hint, self.width - 16, 16):
                self.text(self.left + 12, self.y, line, 16, MUTED)
                self.y += 27
        self.y += 22

    def layout(self):
        self.number = 0
        self.page()
        self.summary()
        self.distribution()
        entries = self.doc['entries']
        starts = (10, 84, 340, 428, 561, 703)
        row_height = 41
        # Keep headings and at least one complete row together on every page.
        for i, entry in enumerate(entries):
            if i == 0 or self.y + row_height > self.bottom:
                if self.y + 82 + row_height > self.bottom:
                    self.page()
                self.section_title('逐条明细', '按本轮顺序排列    /    共 ' + str(len(entries)) + ' 条')
                self.box(self.left, self.y, self.width, 38, JADE)
                for x, text in zip(starts, _COLUMNS):
                    self.text(self.left + x, self.y + 8, text, 16, '#ffffff', True)
                self.y += 38
            if i % 2 == 0:
                self.box(self.left, self.y, self.width, row_height, '#f1f4ef')
            for column, (x, value) in enumerate(zip(starts, entry)):
                self.text(self.left + x, self.y + 9, value, 16, JADE if column == 1 else INK, column == 1)
            self.y += row_height


def _pdf_report(device, doc):
    if not isinstance(QGuiApplication.instance(), QGuiApplication):
        raise ValueError('请在桌面应用中导出 PDF。')
    writer = QPdfWriter(device)
    writer.setTitle('谛听 · FaceGuard ' + _TITLE)
    writer.setCreator('FaceGuard')
    writer.setResolution(120)
    writer.setPageSize(QPageSize.PageSizeId.A4)
    writer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
    _RoundPages(writer, doc, {}).render()


def export_round_report(path, rows, started):
    """Write the current round atomically, in the order provided by CaseLibrary."""
    try:
        target = Path(path)
    except TypeError:
        raise ValueError('请选择有效的报告保存位置。') from None
    suffix = target.suffix.lower()
    if suffix not in ('.txt', '.pdf'):
        raise ValueError('本轮复核报告请保存为 .pdf 或 .txt。')
    doc = _snapshot(rows, started)
    device = QSaveFile(str(target))
    device.setDirectWriteFallback(False)
    if not device.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(device.errorString())
    try:
        if suffix == '.pdf':
            _pdf_report(device, doc)
        else:
            data = _text_report(doc)
            if device.write(data) != len(data):
                raise OSError(device.errorString())
        if not device.commit():
            raise OSError(device.errorString())
    except BaseException:
        if device.isOpen():
            device.cancelWriting()
            device.commit()
        raise
