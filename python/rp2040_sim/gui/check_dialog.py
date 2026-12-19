"""Editor for one row of a verification suite."""
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QCompleter, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget,
)
from ..verification import GPIO_FIELDS, REGISTERS, number, prepare_memory, relative_file
from .help import help_button, install_context_help, set_help


def choices(items, current):
    box = QComboBox()
    for value, title in items.items():
        box.addItem(title, value)
    box.setCurrentIndex(max(0, box.findData(current)))
    return box


def entry(value='', hint=''):
    field = QLineEdit(str(value))
    field.setPlaceholderText(hint)
    return field


class CheckDialog(QDialog):
    HELP = ('Choose one location to compare when you press Check now. Use a start address or a global '
            'variable in the loaded ELF. Leave length and end blank to use the expected data size.\n\n'
            'For a hex pattern enter bytes such as DE AD ?? EF. ?? ignores a byte. # starts a comment. '
            'Repeat tiles the pattern exactly across the region. Text uses UTF-8 including spaces and newlines. '
            'File inputs are copied into checks/ when saving the project.\n\n'
            'A mask bit of 1 is compared. A 0 bit is ignored. Enter one hex mask byte or one per pattern byte. '
            'CPU and peripheral masks are numeric, such as 0xFF. Banked peripheral registers use Core 0.')

    def __init__(self, panel, original=None, *, adding=False):
        super().__init__(panel)
        self.panel = panel
        self.store = panel.owner.checks
        self.objects = getattr(panel.owner.symbols, 'objects', {})
        self.additions = {}
        self.row = None
        row = original or {}
        editing = bool(original) and not adding
        self.setWindowTitle('Edit check' if editing else 'Add check')
        self.resize(550, 360)
        install_context_help(self, 'Verification check', self.HELP)
        box = QVBoxLayout(self)
        header = QHBoxLayout()
        box.addLayout(header)
        header.addWidget(QLabel('Compare with the paused program'), 1)
        header.addWidget(help_button(self, 'Verification check', self.HELP))
        self.form = form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        box.addLayout(form)
        self.name = entry(row.get('name', ''), 'e.g. Output buffer')
        self.kind = choices({'memory':'Memory', 'gpio':'GPIO pin', 'cpu':'CPU register',
                             'peripheral':'Peripheral register'}, row.get('type'))
        self.enabled = QCheckBox('Include when checking this suite')
        self.enabled.setChecked(row.get('enabled', True))
        form.addRow('Name', self.name)
        form.addRow('Type', self.kind)
        self.mode = choices({'address':'Start address', 'symbol':'ELF global variable'},
                            'symbol' if 'symbol' in row else 'address')
        self.address = entry(row.get('address', '0x20000000'))
        self.symbol = entry(row.get('symbol', ''), 'e.g. received')
        self.symbol.setCompleter(QCompleter(sorted(self.objects), self.symbol))
        self.length = entry(row.get('length', ''), 'Automatic')
        self.end = entry(row.get('end', ''), 'Inclusive · optional')
        self.extent = 'end' if 'end' in row else 'length'
        self.range_note = QLabel()
        self.range_note.setObjectName('note')
        self.range_note.setWordWrap(True)
        self.pin = QSpinBox()
        self.pin.setRange(0, panel.owner.project.target.gpio_count-1)
        self.pin.setPrefix('GP')
        try:
            pin = number(row.get('pin', 0), 'GPIO pin', self.pin.maximum())
            core = number(row.get('core', 0), 'Core', 1)
        except ValueError:
            pin = core = 0
        self.pin.setValue(pin)
        self.field = choices({'input':'Input level', 'output':'Output latch', 'direction':'Direction'}, row.get('field'))
        self.level = QComboBox()
        self.set_levels()
        self.level.setCurrentText(str(row.get('expected', 'HIGH')))
        self.core = choices({0:'Core 0', 1:'Core 1'}, core)
        register = str(row.get('register', '')).upper()
        self.register = choices({r:r for r in REGISTERS}, 'xPSR' if register == 'XPSR' else register)
        self.value = entry(row.get('expected', '') if row.get('type') != 'memory' else '', '0x00 or decimal')
        self.mask = entry(row.get('mask', ''))
        fmt = str(row.get('format', 'hex'))
        source = fmt+'-file' if 'file' in row else fmt
        self.source = choices({'hex':'Hexadecimal bytes', 'text':'UTF-8 text',
            'binary-file':'Binary file', 'hex-file':'Hex text file', 'text-file':'UTF-8 text file',
            'capture':'Capture current bytes…'}, source)
        self.inline = QPlainTextEdit()
        self.inline.setFixedHeight(86)
        self.inline.setPlainText(str(row.get('expected', '')) if row.get('type') == 'memory' else '')
        self.file_box = QWidget()
        line = QHBoxLayout(self.file_box)
        line.setContentsMargins(0, 0, 0, 0)
        self.file = entry(row.get('file', ''), 'Name inside checks/ or browse')
        line.addWidget(self.file, 1)
        browse = QPushButton('Browse…')
        browse.clicked.connect(self.browse)
        line.addWidget(browse)
        self.repeat = QCheckBox('Repeat the pattern to fill the region')
        self.repeat.setChecked(row.get('repeat') is True)
        for text, widget in [('Location', self.mode), ('Address', self.address), ('Variable', self.symbol),
                ('Length in bytes', self.length), ('End address', self.end), ('', self.range_note),
                ('Pin', self.pin), ('Compare', self.field), ('Level', self.level),
                ('Core', self.core), ('Register', self.register), ('Expected data', self.source),
                ('Pattern', self.inline), ('File', self.file_box), ('', self.repeat),
                ('Expected value', self.value), ('Bit mask', self.mask), ('', self.enabled)]:
            form.addRow(text, widget)
        self.error = QLabel()
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setStyleSheet('color: #ff9999')
        self.error.setWordWrap(True)
        box.addWidget(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.ok = buttons.addButton('Update check' if editing else 'Add check', QDialogButtonBox.ButtonRole.AcceptRole)
        self.ok.setObjectName('primaryButton')
        self.ok.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        box.addWidget(buttons)
        self.field.currentIndexChanged.connect(self.set_levels)
        for combo in (self.mode, self.source, self.kind):
            combo.currentIndexChanged.connect(self.fields)
        self.length.textEdited.connect(lambda *_: self.sync_range('length'))
        self.end.textEdited.connect(lambda *_: self.sync_range('end'))
        self.address.textChanged.connect(lambda *_: self.sync_range(self.extent))
        self.symbol.textChanged.connect(lambda *_: self.sync_range(self.extent))
        set_help(self.mask, 'Compare selected bits', self.HELP)
        set_help(self.field, 'GPIO checks', 'Input reads the same state as GPIO monitor, including floating and conflict. '
                 'Output reads the latch even when the output is disabled. Direction uses output enable.')
        self.fields()
        self.name.setFocus()

    def set_levels(self):
        self.level.clear()
        self.level.addItems(GPIO_FIELDS[self.field.currentData()])

    def fields(self):
        kind, source = self.kind.currentData(), self.source.currentData()
        mem = kind == 'memory'
        for widget, show in [
            (self.mode, mem), (self.address, kind == 'peripheral' or mem and self.mode.currentData() == 'address'),
            (self.symbol, mem and self.mode.currentData() == 'symbol'),
            (self.length, mem), (self.end, mem), (self.range_note, mem),
            (self.pin, kind == 'gpio'), (self.field, kind == 'gpio'), (self.level, kind == 'gpio'),
            (self.register, kind == 'cpu'), (self.core, kind == 'cpu'), (self.source, mem),
            (self.inline, mem and source in ('hex','text')), (self.file_box, mem and source.endswith('-file')),
            (self.repeat, mem and source != 'capture'), (self.value, kind in ('cpu','peripheral')),
            (self.mask, kind in ('cpu','peripheral') or mem and source != 'capture')]:
            self.form.setRowVisible(widget, show)
        self.mask.setPlaceholderText('Optional · FF F0 00 FF or F0' if mem else 'Optional · 0xFFFFFFFF')
        self.inline.setPlaceholderText('DE AD ?? EF   # ignore byte 3' if source == 'hex' else 'Exact text, including newlines')
        self.sync_range(self.extent)

    def sync_range(self, mode):
        self.extent = mode
        other = self.end if mode == 'length' else self.length
        other.clear()
        if self.kind.currentData() != 'memory':
            return
        try:
            if self.mode.currentData() == 'symbol':
                start, size = self.objects[self.symbol.text().strip()]
                self.range_note.setText(f'0x{start:08X}   ·   {size:,} bytes in loaded ELF')
            else:
                start = number(self.address.text())
                self.range_note.setText('Leave both fields blank to match the expected data size.')
            if mode == 'length' and self.length.text().strip():
                other.setText(f'0x{start+number(self.length.text())-1:08X}')
            elif mode == 'end' and self.end.text().strip():
                other.setText(str(number(self.end.text())-start+1))
        except (KeyError, ValueError):
            self.range_note.setText('Enter an address or a global variable from the loaded ELF.')

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Copy expected data to checks/', str(self.store.root or ''))
        if path:
            self.file.setText(path)

    def accept(self):
        try:
            self.additions = {}
            self.row = self.build_row()
        except (ValueError, OSError) as error:
            self.error.setText(str(error))
            return
        super().accept()

    def build_row(self):
        kind = self.kind.currentData()
        row = dict(type=kind, name=self.name.text().strip(), enabled=self.enabled.isChecked())
        if not row['name']:
            raise ValueError('Give the check a name')
        if kind == 'gpio':
            return dict(row, pin=self.pin.value(), field=self.field.currentData(), expected=self.level.currentText())
        if kind == 'cpu':
            row.update(core=self.core.currentData(), register=self.register.currentData())
        if kind == 'peripheral' or kind == 'memory' and self.mode.currentData() == 'address':
            start = number(self.address.text(), 'Address')
            row['address'] = f'0x{start:08X}'
            if kind == 'peripheral' and start % 4:
                raise ValueError('Peripheral registers must be 4-byte aligned')
        if kind != 'memory':
            row['expected'] = f'0x{number(self.value.text(), "Expected value"):08X}'
            if self.mask.text().strip():
                mask = number(self.mask.text(), 'Mask')
                if not mask:
                    raise ValueError('Select at least one bit')
                row['mask'] = f'0x{mask:08X}'
            return row
        if self.mode.currentData() == 'symbol':
            row['symbol'] = self.symbol.text().strip()
            if not row['symbol']:
                raise ValueError('Enter a variable name')
        extent = self.length if self.extent == 'length' else self.end
        if extent.text().strip():
            row[self.extent] = number(extent.text(), 'Region size or end address')
        source = self.source.currentData()
        if source == 'capture':
            if not any(k in row for k in ('length', 'end', 'symbol')):
                raise ValueError('Give the capture a length, end address or variable')
            return row
        row['format'] = source.split('-')[0]
        if source.endswith('-file'):
            path = self.file.text().strip()
            row['file'] = (self.store.import_pattern(Path(path), self.additions)
                           if Path(path).is_absolute() else relative_file(path))
        else:
            row['expected'] = self.inline.toPlainText()
        if self.repeat.isChecked():
            row['repeat'] = True
        if self.mask.text().strip():
            row['mask'] = self.mask.text().strip()
        # Permit writing a suite ahead of the first build. Resolve its symbol at Check now.
        if 'symbol' not in row or row['symbol'] in self.objects:
            inputs = self.store.inputs()
            inputs.pending.update(self.additions)
            prepare_memory(row, self.objects, inputs.read)
        return row

