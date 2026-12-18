"""Independent views of a single paused or running chip."""
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QComboBox, QLineEdit, QCheckBox,
    QLabel, QPlainTextEdit, QPushButton, QTableWidget, QTableWidgetItem,
    QHeaderView, QTextEdit, QListWidget, QListWidgetItem,
)
from .editor import SourceEditor
from .menus import install_table_menu
from .help import set_help

MINT = '#68e0bd'
TEXT = '#dbe4ef'
FADED = '#92a4ba'
CHANGED = '#ffc175'
ALERT = '#ff8585'


@lru_cache(maxsize=2)
def decoder(m33):
    import capstone as cs
    return cs.Cs(cs.CS_ARCH_ARM, cs.CS_MODE_THUMB | cs.CS_MODE_MCLASS |
                 (cs.CS_MODE_V8 if m33 else 0))


@lru_cache(maxsize=512)
def instructions(address, data, m33):
    """Resynchronize at PC. Never guess where an earlier Thumb instruction began."""
    try:
        disassembler = decoder(m33)
    except (ImportError, OSError):
        disassembler = None
    rows = []
    while len(data) >= 2:
        entry = next(disassembler.disasm_lite(data, address, 1), None) if disassembler else None
        if entry:
            _, size, op, args = entry
            text = f'{op:<8} {args}'
        else:
            size = 4 if data[1] >= 0xe8 and len(data) >= 4 else 2
            text = data[:size].hex(' ') + '   (raw)'
        rows.append((address, data[:size], text))
        data = data[size:]
        address += size
    return tuple(rows)


class ReadOnlySource(SourceEditor):
    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setAccessibleName('Loaded source')
        for action in self.editor_actions:
            action.setEnabled(False)

    def keyPressEvent(self, event):
        QPlainTextEdit.keyPressEvent(self, event)

    def contextMenuEvent(self, event):
        QPlainTextEdit.contextMenuEvent(self, event)


class Inspector(QWidget):
    def __init__(self, dashboard, kind, config):
        super().__init__()
        self.board, self.kind, self.options = dashboard, kind, config
        self.owner = dashboard.owner
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(10, 6, 10, 9)
        self.box.setSpacing(6)
        self.row = QHBoxLayout()
        self.box.addLayout(self.row)
        self.note = QLabel()
        self.note.setObjectName('note')
        self.note.setWordWrap(True)
        self.note.setMinimumHeight(17)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.box.addWidget(self.note)
        self.previous = {}
        self.stamp = None
        self.last_text = None
        self.core = None
        if kind in ('cpu', 'assembly', 'source', 'irq', 'stack', 'memory'):
            self.core = self.choice('core', ['Core 0', 'Core 1', 'Follow CPU'], 'CPU core')
        if kind in ('memory', 'stack', 'assembly'):
            self.address = QLineEdit(config.get('address', '0x10000000' if kind == 'assembly' else '0x20000000'))
            self.address.setAccessibleName('Start address')
            self.address.setMinimumWidth(94)
            self.address.setPlaceholderText('0x20000000')
            self.address.setMaxLength(16)
            self.address.textChanged.connect(lambda value: self.edit('address', value))
            self.row.addWidget(self.address, 1)
            if kind == 'assembly':
                self.follow = self.check('follow', 'Follow PC')
                self.table(['Address', 'Instruction'])
                self.grid.cellDoubleClicked.connect(self.break_at)
                set_help(self.grid, 'Assembly', 'Double-click an instruction to toggle a breakpoint. Hover to see its bytes. Follow PC starts decoding at the current program counter.')
            else:
                self.mode = self.choice('mode', ['Fixed', 'SP', 'PC', 'Stack'], 'Address source', 3 if kind == 'stack' else 0)
                self.row = QHBoxLayout()
                self.box.insertLayout(1, self.row)
                self.length = self.choice('length', ['16 B', '32 B', '64 B', '128 B', '256 B', '512 B', '1 KiB', '4 KiB'], 'Length', 3)
                self.width = self.choice('width', ['8 bit', '16 bit', '32 bit'], 'Little-endian value width', 2 if kind == 'stack' else 0)
                self.fmt = self.choice('format', ['Hex', 'Decimal', 'ASCII'], 'Display format')
                self.plain()
                set_help(self.text, 'Live memory', 'Enter an address, or follow a core’s SP, PC or stack. Stack centers on SP. Numbers use little-endian byte order. Peripheral reads are limited to a single word.')
        elif kind == 'source':
            self.follow = self.check('follow', 'Follow line')
            self.build = QPushButton('Build + Load')
            self.build.clicked.connect(self.owner.build_action.trigger)
            self.row.addWidget(self.build)
            self.text = ReadOnlySource()
            self.text.setProperty('debugText', True)
            self.box.addWidget(self.text, 1)
        elif kind == 'cpu':
            self.table(['Reg', 'Value', 'Reg', 'Value'])
            self.grid.horizontalHeader().hide()
            self.flags = QLabel()
            self.flags.setProperty('debugText', True)
            self.flags.setWordWrap(True)
            self.box.addWidget(self.flags)
        elif kind in ('gpio', 'pwm', 'dma'):
            self.filter = QLineEdit(config.get('filter', ''))
            self.filter.setPlaceholderText({'gpio':'All pins', 'dma':'All channels', 'pwm':'All slices'}[kind] + '  ·  filter e.g. 0, 2-5')
            self.filter.setAccessibleName(self.filter.placeholderText())
            self.filter.textChanged.connect(lambda value: self.edit('filter', value))
            self.row.addWidget(self.filter, 1)
            if kind == 'gpio':
                self.fmt = self.choice('format', ['Levels', 'Binary'], 'GPIO display')
            self.table({'gpio':['Pin', 'Mode', 'Input', 'Out'], 'pwm':['Slice', 'Hz', 'A %', 'B %'],
                        'dma':['CH', 'State', 'Read', 'Write', 'Left']}[kind])
        elif kind == 'breakpoints':
            self.location = QLineEdit()
            self.location.setPlaceholderText('Address or function')
            self.row.addWidget(self.location)
            toggle = QPushButton('Toggle')
            toggle.clicked.connect(self.toggle)
            self.location.returnPressed.connect(self.toggle)
            self.row.addWidget(toggle)
            self.items = QListWidget()
            self.items.itemActivated.connect(lambda item: self.owner.toggle_address(item.data(Qt.ItemDataRole.UserRole)))
            self.box.addWidget(self.items)
        else:
            self.plain()

    def update_metrics(self):
        if hasattr(self, 'grid'):
            height = max(22, round(self.board.data_pt * 1.5) + 8)
            self.grid.verticalHeader().setDefaultSectionSize(height)
        if isinstance(getattr(self, 'text', None), ReadOnlySource):
            self.text.update_margins()

    def choice(self, key, labels, title, default=0):
        combo = QComboBox()
        combo.setAccessibleName(title)
        combo.setToolTip(title)
        combo.addItems(labels)
        index = self.options.get(key, default)
        combo.setCurrentIndex(index if 0 <= index < len(labels) else default)
        combo.currentIndexChanged.connect(lambda i: self.edit(key, i))
        self.row.addWidget(combo)
        return combo

    def check(self, key, label):
        check = QCheckBox(label)
        check.setChecked(self.options.get(key, True))
        check.toggled.connect(lambda value: self.edit(key, value))
        self.row.addWidget(check)
        return check

    def edit(self, key, value):
        self.options[key] = value
        self.last_text = None
        self.previous.clear()
        self.baseline = {}
        self.board.redraw()
        self.board.subscribe()

    def plain(self):
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.text.setProperty('debugText', True)
        self.box.addWidget(self.text, 1)

    def table(self, headers):
        self.grid = QTableWidget(0, len(headers))
        self.grid.setProperty('debugText', True)
        self.grid.setHorizontalHeaderLabels(headers)
        self.grid.setShowGrid(False)
        self.update_metrics()
        self.grid.setAlternatingRowColors(True)
        self.grid.verticalHeader().hide()
        self.grid.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.grid.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for i, title in enumerate(headers):
            if title in ('Address', 'Reg', 'Pin', 'CH', 'Slice', 'Left'):
                self.grid.horizontalHeader().setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        install_table_menu(self.grid)
        self.box.addWidget(self.grid, 1)

    def show_rows(self, rows, mark=None):
        if self.grid.rowCount() != len(rows):
            self.grid.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                item = self.grid.item(r, c)
                if item is None:
                    item = QTableWidgetItem()
                    self.grid.setItem(r, c, item)
                if item.text() != str(value):
                    item.setText(str(value))
                color = mark(r, c, value) if mark else None
                color = color or (FADED if c == 0 else TEXT)
                if item.foreground().color().name() != color:
                    item.setForeground(QColor(color))

    def toggle(self):
        self.owner.break_address.setText(self.location.text())
        self.owner.toggle_breakpoint()

    def break_at(self, row, column):
        if self.owner.state.loaded:
            self.owner.toggle_address(self.grid.item(row, 0).data(Qt.ItemDataRole.UserRole))

    def spec(self):
        if self.kind not in ('memory', 'stack', 'assembly'):
            return None
        if self.kind == 'assembly':
            length, mode = 64, 'pc' if self.follow.isChecked() else 'fixed'
        else:
            length = (16, 32, 64, 128, 256, 512, 1024, 4096)[self.length.currentIndex()]
            mode = ('fixed', 'sp', 'pc', 'stack')[self.mode.currentIndex()]
        self.address.setVisible(mode == 'fixed')
        self.core.setVisible(mode != 'fixed' or self.kind == 'assembly')
        self.core.setEnabled(mode != 'fixed' or self.kind == 'assembly')
        try:
            value = int(self.address.text(), 0) if mode == 'fixed' else 0
            if 0 <= value <= 0xffffffff and not (self.kind == 'assembly' and value % 2):
                return mode, value, length, self.core.currentIndex() if mode != 'fixed' and self.core.currentIndex() < 2 else -1
        except ValueError:
            pass
        return None

    def display(self, packet):
        state, cores = packet['state'], packet['cores']
        index = self.core.currentIndex() if self.core else 0
        if index == 2:
            index = packet['last_core']
        core = cores.core[index]
        pc = core.registers[15] & ~1
        stamp = self.board.epoch, state.instructions, state.time_ns
        if self.stamp != stamp:
            if self.stamp is None or self.stamp[0] != stamp[0]:
                self.previous.clear()
            self.stamp = stamp
            self.baseline = self.previous.copy()
        label = f'Core {index}  ·  ' + ('Waiting for launch' if not core.launched else
                f'PC  {pc:08X}  ·  {core.instructions:,} instructions')
        if self.kind == 'cpu':
            self.note.setText(label)
            values = core.registers + (core.xpsr,)
            prior = self.baseline.get(index, ())
            names = [f'R{i}' for i in range(13)] + ['SP', 'LR', 'PC']
            rows = [(names[i], f'{values[i]:08X}', names[i+8], f'{values[i+8]:08X}') for i in range(8)]
            def color(r, c, v):
                j = r + (8 if c >= 2 else 0)
                if c % 2 and prior and prior[j] != values[j]:
                    return CHANGED
                return MINT if j == 15 else FADED if c % 2 == 0 else TEXT
            self.show_rows(rows, color)
            self.flags.setText(f'xPSR {core.xpsr:08X}    ' + '  '.join(f'{name}{core.xpsr >> (31-i) & 1}' for i, name in enumerate('NZCV')))
            self.previous[index] = values
        elif self.kind in ('memory', 'stack', 'assembly'):
            spec = self.spec()
            result = packet.get('debug_regions', {}).get(spec)
            if not result or result[2]:
                self.note.setText(result[2] if result else 'Reading…' if spec else 'Enter a valid 32-bit address' + (' (even)' if self.kind == 'assembly' else ''))
                self.last_text = None
                if self.kind == 'assembly':
                    self.grid.setRowCount(0)
                else:
                    self.text.clear()
                return
            address, data, _ = result
            if self.kind == 'assembly':
                self.note.setText(label)
                lines = instructions(address, data, packet['target'].native_id == 1)
                rows = [(('●' if a in self.owner.breakpoints else '▶' if a == pc else ' ') + f' {a:08X}', text) for a, raw, text in lines]
                self.show_rows(rows, lambda r, c, v: MINT if lines[r][0] == pc else ALERT if lines[r][0] in self.owner.breakpoints else None)
                for r, (a, raw, text) in enumerate(lines):
                    for c in range(2):
                        item = self.grid.item(r, c)
                        item.setData(Qt.ItemDataRole.UserRole, a)
                        item.setToolTip(f'0x{a:08X}  ·  {len(raw)} bytes\n{raw.hex(" ")}\n{text}')
                        item.setBackground(QColor('#183f3e') if a == pc else Qt.GlobalColor.transparent)
                if self.follow.isChecked() and self.last_text != pc:
                    self.grid.scrollToTop()
                self.last_text = pc
            else:
                self.memory(address, data, core)
        elif self.kind == 'source':
            self.source(packet, pc, core.launched)
        elif self.kind in ('gpio', 'pwm', 'dma'):
            self.peripheral(packet)
        elif self.kind == 'breakpoints':
            addresses = sorted(self.owner.breakpoints)
            if addresses != self.last_text:
                self.items.clear()
                for addr in addresses:
                    loc = self.owner.symbols.location(addr) if self.owner.symbols else None
                    title = f'0x{addr:08x}' + (f'  {Path(loc.file).name}:{loc.line}' if loc else '')
                    item = QListWidgetItem(title)
                    item.setData(Qt.ItemDataRole.UserRole, addr)
                    self.items.addItem(item)
                self.last_text = addresses
            self.note.setText('Activate an entry to remove it' if addresses else 'No breakpoints')
        else:
            self.note.setText(label if self.kind == 'irq' else 'Shared between cores')
            if self.kind == 'locks':
                lines = [f'Lock {i:2}    Core {v-1}' for i, v in enumerate(cores.spinlock_owner) if v] or ['All spinlocks free']
            elif self.kind == 'fifo':
                lines = [f'Core {i}    Status 0x{c.fifo_status:X}\nRX  ' + (' '.join(f'{v:08X}' for v in c.rx) or 'Empty') for i, c in enumerate(cores.core)]
            else:
                lines = [f'VTOR {core.vtor:08X}   PRIMASK {core.primask}']
                for bank, values in enumerate(core.irq_banks):
                    lines.append(f'IRQ bank {bank}')
                    lines.extend(f'{k:<10} {v:08X}' for k, v in zip(('Enabled', 'Pending', 'Active', 'Levels'), values))
            if lines != self.last_text:
                self.text.setPlainText('\n'.join(lines))
                self.last_text = lines

    def memory(self, address, data, core):
        self.note.setText(f'0x{address:08X}  ·  {len(data)} bytes' + (f'  ·  SP {core.registers[13]:08X}' if self.mode.currentIndex() == 3 else ''))
        fmt = self.fmt.currentIndex()
        width = 1 if fmt == 2 else 1 << self.width.currentIndex()
        self.width.setEnabled(fmt != 2)
        digits = (width*2 if fmt == 0 else len(str(256**width-1))) if fmt != 2 else 1
        capacity = self.text.viewport().width() // max(1, self.text.fontMetrics().horizontalAdvance('0'))
        columns = next((n for n in (32, 16, 8, 4, 2, 1) if 10+n*(digits+1) <= capacity), 1)
        key = address, data, fmt, width, columns, self.baseline.get('bytes')
        if key == self.last_text:
            return
        self.last_text = key
        prior = self.baseline.get('bytes')
        rows, highlights = [], []
        offset = 0
        for start in range(0, len(data), columns * width):
            row = f'{address+start:08X} '
            for i in range(start, min(len(data), start+columns*width), width):
                chunk = data[i:i+width]
                value = int.from_bytes(chunk, 'little')
                token = (f'{value:0{2*len(chunk)}X}' if fmt == 0 else f'{value:>{digits}}' if fmt == 1
                         else chr(value) if 32 <= value < 127 else '·')
                row += ' '
                if prior and prior[0] == address and prior[1][i:i+width] != chunk:
                    highlights.append((offset+len(row), len(token)))
                row += token
            rows.append(row)
            offset += len(row)+1
        content = '\n'.join(rows)
        if self.text.toPlainText() != content:
            cursor = self.text.textCursor()
            anchor, pos = cursor.anchor(), cursor.position()
            scroll = self.text.verticalScrollBar().value()
            self.text.setPlainText(content)
            cursor = self.text.textCursor()
            cursor.setPosition(min(anchor, len(content)))
            cursor.setPosition(min(pos, len(content)), QTextCursor.MoveMode.KeepAnchor)
            self.text.setTextCursor(cursor)
            self.text.verticalScrollBar().setValue(scroll)
        selections = []
        for start, size in highlights:
            selection = QTextEdit.ExtraSelection()
            selection.cursor = QTextCursor(self.text.document())
            selection.cursor.setPosition(start)
            selection.cursor.setPosition(start+size, QTextCursor.MoveMode.KeepAnchor)
            selection.format.setForeground(QColor(CHANGED))
            selection.format.setBackground(QColor('#493723'))
            selections.append(selection)
        self.text.setExtraSelections(selections)
        self.previous['bytes'] = address, data

    def source(self, packet, pc, launched):
        python = self.owner.project.builtin == 'micropython'
        self.core.setVisible(not python)
        self.text.set_language('python' if python else 'c')
        content, line, note = self.board.source_at(packet, pc, launched)
        self.build.setVisible(not python and not line)
        self.build.setEnabled(self.owner.build_action.isEnabled())
        self.note.setText(note)
        if content != self.last_text:
            self.text.setPlainText(content)
            self.last_text = content
        if line > self.text.blockCount():
            line = 0
        if line and self.follow.isChecked() and (line != self.text.execution_line or self.text.textCursor().blockNumber() != line-1):
            cursor = QTextCursor(self.text.document().findBlockByNumber(line-1))
            self.text.setTextCursor(cursor)
            self.text.centerCursor()
        self.text.set_execution(line)

    def peripheral(self, packet):
        state = packet['state']
        rows = []
        if self.kind == 'gpio':
            for i in range(packet['target'].gpio_count):
                rows.append((f'GP{i:02}', 'OUT' if state.gpio_oe >> i & 1 else 'IN', state.pin(i).name, str(state.gpio_out >> i & 1)))
        elif self.kind == 'pwm':
            for i in range(self.owner.pwm_table.rowCount()):
                rows.append(tuple(self.owner.pwm_table.item(i, j).text() for j in range(4)))
        else:
            for i, channel in enumerate(packet['dma'].channels):
                status = 'Error' if channel.ctrl & (3 << 29) else 'Waiting' if channel.waiting else 'Busy' if channel.busy else 'Idle'
                rows.append((i, status, f'{channel.read_addr:08X}', f'{channel.write_addr:08X}', channel.remaining))
        query = self.filter.text().strip()
        try:
            indices = set()
            for part in query.split(',') if query else ():
                bounds = [int(token) for token in part.split('-')]
                if len(bounds) > 2 or not 0 <= bounds[0] <= bounds[-1] < len(rows):
                    raise ValueError
                indices.update(range(bounds[0], bounds[-1]+1))
            if indices:
                rows = [rows[i] for i in sorted(indices)]
        except ValueError:
            self.note.setText('Enter numbers or ranges separated by commas')
            self.grid.setRowCount(0)
            return
        self.note.setText(f'{len(rows)} ' + {'gpio':'pins', 'dma':'channels', 'pwm':'slices'}[self.kind])
        if self.kind == 'gpio' and self.fmt.currentIndex():
            rows = [(pin, mode, {'HIGH':'1','LOW':'0','FLOATING':'Z','CONFLICT':'X'}.get(v,v), out) for pin, mode, v, out in rows]
        def color(r, c, value):
            previous = self.baseline.get(rows[r][0])
            if previous and previous[c] != value:
                return CHANGED
            if value in ('HIGH', 'Busy') or (self.kind == 'gpio' and c == 2 and value == '1'):
                return MINT
            if value in ('CONFLICT', 'X', 'Error'):
                return ALERT
        self.show_rows(rows, color)
        self.previous = {row[0]:row for row in rows}
