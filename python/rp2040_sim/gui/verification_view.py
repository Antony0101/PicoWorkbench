"""A virtualized side-by-side view of a captured memory comparison."""
from bisect import bisect_right

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QStyledItemDelegate, QStyle, QTableView

from .help import set_help


def byte_text(value, fmt):
    if fmt == 1:
        return f'{value:3d}'
    if fmt == 2:
        return chr(value) if 32 <= value < 127 else '·'
    return f'{value:02X}'


class MemoryModel(QAbstractTableModel):
    """Index failed bytes by page, never allocating one Qt item per byte."""
    PAGE = 4096
    GROUP = 8

    def __init__(self, parent):
        super().__init__(parent)
        self.memory = None
        self.current = -1
        self.only = False
        self.fmt = 0
        self.pages = [0]

    def load(self, memory, only, fmt, current):
        self.beginResetModel()
        self.page = None
        self.memory, self.only, self.fmt, self.current = memory, only, fmt, current
        self.pages = [0]
        if memory and only:
            for pos in range(0, len(memory.actual), self.PAGE):
                n = memory.differences.count(1, pos, pos+self.PAGE)
                self.pages.append(self.pages[-1]+n)
        self.endResetModel()

    def page_offsets(self, page):
        if page != self.page:
            self.page = page
            start = page * self.PAGE
            self.indices = [start+i for i, failed in enumerate(self.memory.differences[start:start+self.PAGE]) if failed]
        return self.indices

    def offset(self, row):
        if not self.only:
            return row * self.GROUP
        page = bisect_right(self.pages, row) - 1
        return self.page_offsets(page)[row-self.pages[page]]

    def row_for(self, offset):
        if not self.only:
            return offset // self.GROUP
        page = offset // self.PAGE
        return self.pages[page] + self.memory.differences.count(1, page*self.PAGE, offset)

    def rowCount(self, parent=QModelIndex()):
        if parent.isValid() or self.memory is None:
            return 0
        return self.pages[-1] if self.only else (len(self.memory.actual)+self.GROUP-1)//self.GROUP

    def columnCount(self, parent=QModelIndex()):
        return 6 if self.only else 4

    def headerData(self, section, orientation, role):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            headers = (('Address', 'Offset', 'Expected', 'Actual', 'Mask', 'XOR') if self.only
                       else ('Address', 'Expected', 'Actual', 'Masked XOR'))
            return headers[section]

    def tokens(self, pos, channel):
        m = self.memory
        fmt = 0 if channel in ('mask', 'xor') else self.fmt
        for i in range(pos, min(len(m.actual), pos + (1 if self.only else self.GROUP))):
            if channel == 'xor':
                v = (m.expected[i] ^ m.actual[i]) & m.mask[i]
            else:
                v = getattr(m, channel)[i]
            value = byte_text(v, fmt)
            if not m.mask[i] and channel == 'expected':
                value = '?' * len(value)
            color = '#8292a9' if not m.mask[i] else '#ff9999' if m.differences[i] else '#d7e2ef'
            yield value, color, i == self.current

    def data(self, index, role):
        if not index.isValid() or self.memory is None:
            return
        if role not in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return
        i, col = self.offset(index.row()), index.column()
        if role == Qt.ItemDataRole.ToolTipRole:
            return '\n'.join(f"0x{self.memory.address+j:08X}   +0x{j:X}    Mask {self.memory.mask[j]:02X}"
                             for j in range(i, min(i+(1 if self.only else self.GROUP), len(self.memory.actual))))
        if not col:
            return f'0x{self.memory.address+i:08X}'
        if self.only and col == 1:
            return f'+0x{i:X}'
        return ' '.join(text for text, _, _ in self.tokens(i, self.channel(col)))

    def channel(self, col):
        return (('expected', 'actual', 'mask', 'xor')[col-2] if self.only
                else ('expected', 'actual', 'xor')[col-1])


class BytesDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        model = index.model()
        if index.column() < (2 if model.only else 1):
            return super().paint(painter, option, index)
        self.initStyleOption(option, index)
        option.text = ''
        option.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)
        painter.save()
        painter.setClipRect(option.rect)
        painter.setFont(option.font)
        x = option.rect.left()+6
        for text, color, selected in model.tokens(model.offset(index.row()), model.channel(index.column())):
            width = option.fontMetrics.horizontalAdvance(text)
            rect = option.rect.adjusted(0, 2, 0, -2)
            rect.setLeft(x)
            rect.setWidth(width+3)
            if selected:
                painter.fillRect(rect, QColor('#76363d'))
            painter.setPen(QColor('#ffffff' if selected else color))
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)
            x += width + max(4, option.fontMetrics.horizontalAdvance(' '))
        painter.restore()


class ComparisonView(QTableView):
    def __init__(self):
        super().__init__()
        self.setAccessibleName('Expected and actual memory bytes')
        self.setProperty('debugText', True)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(24)
        self.rows = MemoryModel(self)
        self.setModel(self.rows)
        self.setItemDelegate(BytesDelegate(self))
        set_help(self, 'Memory differences', 'Red bytes differ. Muted bytes are ignored. Hover for bit masks. '
                 'XOR shows the bits that differ after applying the mask. Use Differences only for exact addresses.')

    def show_memory(self, memory, only, fmt, current):
        self.rows.load(memory, only, fmt, current)
        self.resize_columns()
        if current >= 0:
            self.go(current)

    def resize_columns(self):
        self.horizontalHeader().setStretchLastSection(True)
        self.verticalHeader().setDefaultSectionSize(max(24, self.fontMetrics().height()+6))
        digits = (2, 3, 1)[self.rows.fmt]
        width = self.fontMetrics().horizontalAdvance('0')
        group = self.rows.GROUP
        widths = ([12, 10, 10, 9, 7, 7] if self.rows.only
                  else [12, (digits+1)*group+1, (digits+1)*group+1, 3*group+1])
        for i, count in enumerate(widths):
            self.setColumnWidth(i, max(84, count*width+12))

    def go(self, offset, *, center=True):
        model = self.rows
        previous = model.current
        model.current = offset
        for pos in (previous, offset):
            if pos >= 0:
                row = model.row_for(pos)
                model.dataChanged.emit(model.index(row, 0), model.index(row, model.columnCount()-1))
        line = model.index(model.row_for(offset), 0)
        self.setCurrentIndex(line)
        if center:
            self.scrollTo(line, QAbstractItemView.ScrollHint.PositionAtCenter)

