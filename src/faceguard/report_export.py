"""Render prepared, plain-text detection reports. This layer never opens the source media."""
from collections import Counter
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QPointF, QRectF, QSaveFile
from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QGuiApplication, QImage,
                           QPageLayout, QPageSize, QPainter, QPdfWriter, QTextLayout, QTextOption)


INK = '#203e35'
JADE = '#265b4b'
MUTED = '#526961'
GOLD = '#967239'
CLAY = '#a44632'
RULE = '#d7dfd6'
TONES = {'normal': JADE, 'alert': CLAY, 'muted': MUTED}
LEGEND = {'alert': ('需复核', CLAY), 'normal': ('未提示', '#48836e'),
          'skipped': ('有脸未分类', '#c59b55'), 'empty': ('未找到脸', '#cdd3cf')}
OVERVIEW = '检测概览'
DETAIL = '检测明细'
NOTES = '人工复核附录'
EXTRA = '补充说明'
PLATES = '附图'


def _parts(doc, images):
    for section, items in ((DETAIL, doc.get('entries')), (NOTES, doc.get('notes')),
                           (EXTRA, doc.get('extra')), (PLATES, images)):
        if items:
            yield section, items


def _legend(dist):
    counts = Counter(dist)
    return [(color, f'{label}  {counts[key]}') for key, (label, color) in LEGEND.items()]


def _distribution_title(doc):
    return '采样点分布' if doc['media'] == '视频' else '人脸分布'


def _text_report(doc):
    lines = ['谛听 · FaceGuard 检测报告', '', OVERVIEW + '  /  ' + doc['media'], '文件别名  ' + doc['alias'],
             '检测批次  ' + doc['batch'], '检测时间  ' + doc['detected'],
             '检测覆盖  ' + doc['coverage'], '', '分项结论']
    for item in doc['conclusions']:
        lines.append(item['title'] + '  ' + item['text'])
    dist = doc.get('distribution')
    if dist:
        lines += ['', _distribution_title(doc), '    '.join(label for _, label in _legend(dist))]
        anchors = doc.get('anchors', [])
        if len(anchors) == len(dist):
            labels = [f"帧 {p['frame']}" if p['frame'] >= 0 else p['label'] for p in anchors]
        else:
            labels = [str(n + 1) for n in range(len(dist))]
        for i in range(0, len(dist), 6):
            lines.append('    '.join(f'{labels[i+n]} {LEGEND[k][0]}' for n,k in enumerate(dist[i:i+6])))
    if doc.get('limits'):
        lines.extend(['', '阅读提示', *doc['limits']])
    for title, items in _parts(doc, None):
        lines.extend(['', title])
        if title == EXTRA:
            lines.extend(items)
        else:
            for item in items:
                lines.extend(['', f'[{item["id"]}]  {item["title"]}', item['summary'], *item['lines']])
    return ('\n'.join(lines) + '\n').encode('utf-8-sig')


class _Report:
    """Two passes give the cover a real page index and keep continued records identifiable."""

    def __init__(self, writer, doc, images):
        self.writer, self.doc, self.images = writer, doc, images
        self.painter = None
        self.left, self.right = 76, writer.width() - 76
        self.width = self.right - self.left
        self.bottom = writer.height() - 103
        self.sections, self.locations, self.fonts = {}, {}, {}
        # The normal edition adds only an export timestamp and optional privacy notices.
        # Keep these with the cover. Long legacy text still gets a fully paginated section.
        extra = doc.get('extra') or []
        self.inline = []
        if len(extra) <= 3 and sum(map(len, extra)) <= 320:
            lines = [line for value in extra for line in self.wrap(value, self.width, 15)]
            if len(lines) <= 3:
                self.inline = lines
        self.parts = [(title, rows) for title, rows in _parts(doc, images)
                      if title != EXTRA or not self.inline]
        self.index_top = self.bottom - 25*len(self.inline)
        if self.parts:
            self.index_top -= 56 + 38*len(self.parts)

    def render(self):
        self.layout()
        self.total = self.number
        painter = QPainter()
        if not painter.begin(self.writer):
            raise OSError('无法创建 PDF 页面。')
        self.painter = painter
        try:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            self.layout()
        finally:
            finished = painter.end()
        if not finished:
            raise OSError('PDF 未完整写入。')

    def font(self, size, bold=False, serif=False):
        key = (size, bold, serif)
        if key not in self.fonts:
            font = QFont()
            font.setFamilies((['SimSun', 'Songti SC'] if serif else []) +
                             ['Microsoft YaHei UI', 'Microsoft YaHei', 'PingFang SC', 'Noto Sans CJK SC'])
            font.setPixelSize(size)
            font.setBold(bold)
            self.fonts[key] = font
        return self.fonts[key]

    def wrap(self, value, width, size=17, bold=False):
        # QTextLayout measures in UTF-16 units. Slice the encoded paragraph, not Python code points.
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        for paragraph in value.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
            if not paragraph:
                yield ''
                continue
            layout = QTextLayout(paragraph, self.font(size, bold), self.writer)
            layout.setTextOption(option)
            data = paragraph.encode('utf-16-le')
            layout.beginLayout()
            while True:
                line = layout.createLine()
                if not line.isValid():
                    break
                line.setLineWidth(width - 3)
                start = line.textStart() * 2
                yield data[start:start + 2 * line.textLength()].decode('utf-16-le')
            layout.endLayout()

    def box(self, x, y, w, h, color):
        if self.painter:
            self.painter.fillRect(QRectF(x, y, w, h), QColor(color))

    def text(self, x, y, label, size=17, color=INK, bold=False, *, right=False, serif=False):
        if not self.painter or not label:
            return
        font = self.font(size, bold, serif)
        metrics = QFontMetricsF(font, self.writer)
        if right:
            x -= metrics.horizontalAdvance(label)
        self.painter.setFont(font)
        self.painter.setPen(QColor(color))
        self.painter.drawText(QPointF(x, y + metrics.ascent()), label)

    def page(self, section):
        self.number += 1
        self.section = section
        self.sections.setdefault(section, self.number)
        self.y = 113
        if not self.painter:
            return
        if self.number > 1 and not self.writer.newPage():
            raise OSError('创建 PDF 续页失败。')
        self.box(0, 0, self.writer.width(), self.writer.height(), '#fffefb')
        self.box(self.left, 48, 5, 23, GOLD)
        self.text(self.left + 18, 45, '谛听  ·  FaceGuard', 20, JADE, True)
        self.text(self.right, 48, self.doc['media'] + '    /    ' + section, 16, MUTED, right=True)
        self.box(self.left, 88, self.width, 2, JADE)
        self.box(self.left, self.bottom+21, self.width, 1, RULE)
        # A horizontal footer also keeps PDFium from mistaking columns of short entries for vertical text.
        self.text(self.left, self.bottom+37, 'FaceGuard    /    人脸检测报告       模型提示仅供复核，请结合原始画面判断。', 14, MUTED)
        self.text(self.right, self.bottom+37, f'第 {self.number} 页    /    共 {self.total} 页', 14, MUTED, right=True)
        if self.number == 1:
            for i, line in enumerate(self.inline):
                self.text(self.left, self.bottom - (len(self.inline)-i)*25, line, 15, MUTED)

    def need(self, height, continued=''):
        limit = self.index_top - 20 if self.number == 1 else self.bottom
        if self.y + height > limit:
            if self.number == 1 and self.parts:
                self.index()
            self.page(self.section)
            if continued:
                self.text(self.left, self.y, continued + '   ·   续', 18, JADE, True)
                self.y += 40

    def heading(self, title, following=40):
        self.need(53 + following)
        self.box(self.left, self.y+6, 4, 19, GOLD)
        self.text(self.left+16, self.y, title, 22, JADE, True)
        self.y += 45

    def meta(self, label, value):
        for i, line in enumerate(self.wrap(value, self.width - 116, 18)):
            self.need(31)
            if not i:
                self.text(self.left, self.y+1, label, 16, MUTED)
            self.text(self.left+116, self.y, line, 18)
            self.y += 31
        self.y += 5

    def overview(self):
        doc = self.doc
        self.page(OVERVIEW)
        self.text(self.left, self.y, '人脸检测报告', 43, INK, True, serif=True)
        self.y += 78
        self.meta('文件别名', doc['alias'])
        self.meta('检测批次', doc['batch'])
        self.meta('检测时间', doc['detected'])
        self.meta('检测覆盖', doc['coverage'])
        self.y += 22
        self.heading('分项结论', 95)
        for item in doc['conclusions']:
            color = TONES.get(item.get('tone'), MUTED)
            self.need(95)
            for value, size, bold, height, ink in ((item['title'], 16, False, 31, MUTED),
                                                   (item['text'], 24, True, 43, color)):
                for line in self.wrap(value, self.width-46, size, bold):
                    self.need(height)
                    self.box(self.left, self.y, self.width, height, '#f1f5ef' if color != CLAY else '#fbf1eb')
                    self.box(self.left, self.y, 5, height, color)
                    self.text(self.left+19, self.y+(8 if not bold else 1), line, size, ink, bold)
                    self.y += height
            self.y += 10
        dist = doc.get('distribution')
        if dist:
            self.y += 18
            self.heading(_distribution_title(doc), 85)
            order = '按采样顺序排列' if doc['media'] == '视频' else '按人脸编号排列'
            self.text(self.right, self.y-41, order, 15, MUTED, right=True)
            step = self.width / len(dist)
            for i, status in enumerate(dist):
                self.box(self.left + step*i, self.y, step-min(2, step*.12), 22, LEGEND[status][1])
            for i, (color, label) in enumerate(_legend(dist)):
                x = self.left + i*self.width/4
                self.box(x, self.y+46, 13, 13, color)
                self.text(x+23, self.y+41, label, 16, MUTED)
            self.y += 105
        if doc.get('limits'):
            self.heading('阅读提示')
            for value in doc['limits']:
                for i, line in enumerate(self.wrap(value, self.width-22)):
                    self.need(29)
                    if not i:
                        self.box(self.left+2, self.y+9, 6, 6, GOLD)
                    self.text(self.left+22, self.y, line, 17, MUTED)
                    self.y += 29
                self.y += 5
        if self.number == 1 and self.parts:
            self.index()

    def index(self):
        # Always keep the section index on the first page, even for long reading notes.
        self.y = self.index_top
        self.box(self.left, self.y+6, 4, 19, GOLD)
        self.text(self.left+16, self.y, '报告索引', 22, JADE, True)
        self.y += 45
        for section, rows in self.parts:
            self.box(self.left, self.y, self.width, 1, RULE)
            self.text(self.left, self.y+7, section, 17, JADE, True)
            if section in (DETAIL, NOTES):
                span = rows[0]['id'] + (' – ' + rows[-1]['id'] if len(rows) > 1 else '')
                self.text(self.left+190, self.y+7, f'{span}    /    {len(rows)} 条', 17, MUTED)
            elif section == PLATES:
                self.text(self.left+190, self.y+7, f'{len(rows)} 张', 17, MUTED)
            self.text(self.right, self.y+7, f'第 {self.sections.get(section, 0)} 页', 16, JADE, right=True)
            self.y += 38

    def records(self, title, records):
        self.page(title)
        self.heading(title)
        for item in records:
            key = item['id']
            color = TONES.get(item.get('tone'), MUTED)
            titles = list(self.wrap(item['title'], self.width-152, 19, True))
            self.need(60+min(4, len(titles))*32 + (30 if item['lines'] else 0))
            self.locations.setdefault(key, self.number)
            for i, line in enumerate(titles):
                self.need(39, key)
                self.box(self.left, self.y, self.width, 39, '#f0f4ef' if color != CLAY else '#fbf0ea')
                if not i:
                    self.box(self.left, self.y, 120, 39, color)
                    self.text(self.left+12, self.y+7, key, 18, '#ffffff', True)
                self.text(self.left+136, self.y+6, line, 19, INK, True)
                self.y += 39
            self.y += 11
            for value, size, ink in [(item['summary'], 18, color)] + [(s, 17, INK) for s in item['lines']]:
                if value:
                    for line in self.wrap(value, self.width-22, size):
                        self.need(30, key)
                        self.text(self.left+10, self.y, line, size, ink)
                        self.y += 30
                    self.y += 2
            self.y += 17

    def plates(self):
        for i, (key, image) in enumerate(self.images.items()):
            if i % 2 == 0:
                self.page(PLATES)
                self.heading('附图')
            self.text(self.left, self.y, key, 19, JADE, True)
            if key in self.locations:
                self.text(self.right, self.y, f'对应条目见第 {self.locations[key]} 页', 16, MUTED, right=True)
            self.y += 39
            height = 485
            self.box(self.left, self.y, self.width, height, '#edf1ed')
            if self.painter:
                scale = min(self.width / image.width(), height / image.height())
                w, h = image.width()*scale, image.height()*scale
                self.painter.drawImage(QRectF(self.left+(self.width-w)/2, self.y+(height-h)/2, w, h), image)
            self.y += height + 38

    def layout(self):
        self.number = 0
        self.overview()
        for section, items in self.parts:
            if section == EXTRA:
                self.page(EXTRA)
                self.heading(EXTRA)
                for paragraph in items:
                    for line in self.wrap(paragraph, self.width):
                        self.need(30)
                        self.text(self.left, self.y, line)
                        self.y += 30
                    self.y += 10
            elif section == PLATES:
                self.plates()
            else:
                self.records(section, items)


def _pdf_report(device, doc, images):
    if not isinstance(QGuiApplication.instance(), QGuiApplication):
        raise ValueError('请在桌面应用中导出 PDF。')
    writer = QPdfWriter(device)
    writer.setTitle('谛听 · FaceGuard 人脸检测报告')
    writer.setCreator('FaceGuard')
    writer.setResolution(120)
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(0, 0, 0, 0), QPageLayout.Unit.Millimeter)
    _Report(writer, doc, images).render()


def preview_bytes(doc, images):
    """Use the same layout without leaving a preview file or handle on disk."""
    device = QBuffer()
    if not device.open(QIODevice.WriteOnly):
        raise OSError(device.errorString())
    _pdf_report(device, doc, images)
    device.close()
    return bytes(device.data())


def export_document(filename, doc, images=None):
    """Atomically replace a report only after successful rendering and device writes."""
    path = Path(filename)
    suffix = path.suffix.lower()
    if suffix not in {'.pdf', '.txt'}:
        raise ValueError('报告请保存为 .pdf 或 .txt。')
    images = images or {}
    if images and suffix != '.pdf':
        raise ValueError('需要附图时请选择 PDF 格式。')
    if any(not isinstance(image, QImage) or image.isNull() for image in images.values()):
        raise ValueError('报告附图无法读取，请重新选择。')
    device = QSaveFile(str(path))
    device.setDirectWriteFallback(False)
    if not device.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(device.errorString())
    try:
        if suffix == '.pdf':
            _pdf_report(device, doc, images)
        else:
            data = _text_report(doc)
            if device.write(data) != len(data):
                raise OSError(device.errorString())
        if not device.commit():
            raise OSError(device.errorString())
    except BaseException:
        if device.isOpen():
            device.cancelWriting()
            # QSaveFile removes the cancelled temporary file on commit, even if a
            # traceback or a Qt signal keeps the Python device alive on Windows.
            device.commit()
        raise
