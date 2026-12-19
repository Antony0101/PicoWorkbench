"""Independent Runner view of a worker-owned removable SPI card."""
from pathlib import Path, PurePosixPath
from uuid import uuid4

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QBrush
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox,
    QPlainTextEdit, QPushButton, QTabWidget, QTableWidget, QTableWidgetItem,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)
from .help import set_help


def hex_lines(data):
    for i in range(0, len(data), 16):
        chunk = data[i:i+16]
        text = ''.join(chr(v) if 32 <= v < 127 else '.' for v in chunk)
        yield f'{i:04X}   {chunk.hex(" ").upper():47}  {text}'


def number(text):
    text = text.strip()
    return int(text, 16 if text.lower().startswith('0x') else 10)


def button(row, title, callback):
    control = QPushButton(title)
    control.clicked.connect(callback)
    row.addWidget(control)
    return control


def line(layout):
    row = QHBoxLayout()
    row.setSpacing(6)
    layout.addLayout(row)
    return row


def label(text=''):
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)
    result.setWordWrap(True)
    return result


class SDPanel(QWidget):
    def __init__(self, owner, options):
        super().__init__()
        self.owner, self.options = owner, options
        self.cards = {}
        self.info = None
        self.ticket = None
        self.request_key = self.last_list = self.last_raw = None
        self.data = None
        self.log = None
        self.folder = '/'
        self.sector = options.get('sector', 0)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self.refresh(immediate=True))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 8)
        row = line(layout)
        self.choice = QComboBox()
        self.choice.setAccessibleName('SD card')
        self.choice.currentTextChanged.connect(self.select)
        row.addWidget(self.choice)
        self.summary = label()
        row.addWidget(self.summary, 1)
        self.toggle = button(row, 'Eject', self.toggle_card)
        set_help(self.toggle, 'Eject or insert card', 'Close files and unmount in firmware before ejecting. Ejection discards an incomplete transfer. Reinitialize over SPI after insertion.')
        self.disk = QPushButton('Card')
        row.addWidget(self.disk)
        menu = QMenu(self.disk)
        self.disk.setMenu(menu)
        self.protect = menu.addAction('Write protect', self.change_protection)
        self.protect.setCheckable(True)
        menu.addSeparator()
        self.format_action = menu.addAction('Format…', self.format_card)
        self.import_action = menu.addAction('Import disk image…', self.import_image)
        menu.addAction('Export disk image…', self.export_image)
        set_help(self.disk, 'Card storage', 'Eject before changing the image or write protection. Imported images must match the capacity shown here. The original file is left intact.')
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.files_page(self.page('Files'))
        self.raw_page(self.page('Raw sectors'))
        self.activity_page(self.page('Activity'))
        details = self.page('Details')
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setProperty('debugText', True)
        details.addWidget(self.details)
        self.status = label('Add SD Card (SPI) in Circuit, then apply the circuit.')
        self.status.setObjectName('note')
        layout.addWidget(self.status)
        self.tabs.setCurrentIndex(options.get('tab', 0))
        self.tabs.currentChanged.connect(self.tab_changed)
        self.controls()

    def page(self, title):
        page = QWidget()
        self.tabs.addTab(page, title)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(2, 7, 2, 2)
        return layout

    def files_page(self, layout):
        row = line(layout)
        self.up = button(row, '↑', lambda: self.navigate(str(PurePosixPath(self.folder).parent)))
        self.up.setAccessibleName('Parent folder')
        self.path = label('/')
        row.addWidget(self.path, 1)
        button(row, 'Refresh', self.reload)
        self.format_button = button(row, 'Format…', self.format_card)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(['Name', 'Size', 'Type'])
        self.tree.setRootIsDecorated(False)
        self.tree.header().setStretchLastSection(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.itemActivated.connect(lambda *_: self.open_selected())
        self.tree.itemSelectionChanged.connect(self.controls)
        layout.addWidget(self.tree, 1)
        self.space = label()
        layout.addWidget(self.space)
        row = line(layout)
        self.open_button = button(row, 'Open', self.open_selected)
        self.download = button(row, 'Download', self.download_file)
        self.upload = button(row, 'Upload', self.upload_file)
        self.new = button(row, 'New', self.new_file)
        self.more = QPushButton('More')
        row.addWidget(self.more)
        menu = QMenu(self.more)
        self.more.setMenu(menu)
        menu.addAction('New folder…', lambda: self.named('mkdir'))
        self.edit_file = menu.addAction('Edit text…', self.edit_text)
        self.rename = menu.addAction('Rename…', lambda: self.named('rename'))
        self.delete = menu.addAction('Delete…', self.delete_file)
        set_help(self.tree, 'Card files', 'Double-click to open a directory or preview the first 8 KiB of a file. Eject to upload, create, rename or delete files. Firmware may have unflushed changes while inserted.')

    def raw_page(self, layout):
        row = line(layout)
        self.by = QComboBox()
        self.by.addItems(['Sector', 'Byte offset'])
        self.by.currentIndexChanged.connect(self.show_address)
        row.addWidget(self.by)
        self.address = QLineEdit()
        self.address.setAccessibleName('SD address')
        self.address.returnPressed.connect(self.goto)
        row.addWidget(self.address, 1)
        button(row, 'Go', self.goto)
        self.prev = button(row, '−', lambda: self.move(-1))
        self.next = button(row, '+', lambda: self.move(1))
        self.prev.setAccessibleName('Previous sector')
        self.next.setAccessibleName('Next sector')
        self.offset = label()
        layout.addWidget(self.offset)
        self.raw = QTableWidget(32, 3)
        self.raw.setProperty('debugText', True)
        self.raw.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.raw.setHorizontalHeaderLabels(['Offset', 'Hex · 16 bytes per row', 'ASCII'])
        self.raw.setShowGrid(False)
        self.raw.setAlternatingRowColors(True)
        self.raw.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.raw.horizontalHeader().setStretchLastSection(True)
        self.raw.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.raw.verticalHeader().hide()
        self.raw.verticalHeader().setDefaultSectionSize(24)
        for r in range(32):
            for c in range(3):
                self.raw.setItem(r, c, QTableWidgetItem())
        layout.addWidget(self.raw, 1)
        row = line(layout)
        self.edit_button = button(row, 'Edit hex…', self.edit)
        self.fill = button(row, 'Fill…', self.fill_sector)
        self.load_sector = button(row, 'Import…', self.import_sector)
        self.save_sector = button(row, 'Export…', self.export_sector)
        set_help(self.address, 'Raw SD storage', 'Enter a decimal or 0x-prefixed sector or byte address. Byte navigation selects the containing 512-byte sector. Amber rows changed since the previous read. Raw writes can destroy files or FAT structures.')
        self.show_address()

    def activity_page(self, layout):
        self.search = QLineEdit()
        self.search.setPlaceholderText('Filter by command, sector or result')
        self.search.textChanged.connect(self.render_log)
        layout.addWidget(self.search)
        self.activity = QTreeWidget()
        self.activity.setHeaderLabels(['Time (ms)', 'Command', 'Sector', 'Result'])
        self.activity.setRootIsDecorated(False)
        self.activity.setAlternatingRowColors(True)
        self.activity.setProperty('debugText', True)
        layout.addWidget(self.activity, 1)

    def select(self, key):
        if key not in self.cards:
            return
        self.choice.blockSignals(True)
        self.choice.setCurrentText(key)
        self.choice.blockSignals(False)
        self.options['card'] = key
        self.info = self.cards[key]
        self.sector = min(self.sector, self.info['sectors'] - 1)
        self.clear_view()
        self.show_address()
        self.update_card()

    def clear_view(self):
        self.timer.stop()
        self.data = self.last_raw = self.last_list = self.log = None
        self.folder = '/'
        self.path.setText(self.folder)
        self.tree.clear()
        self.space.clear()
        self.raw.hide()
        self.details.clear()
        self.activity.clear()
        self.summary.clear()
        self.status.clear()

    def tab_changed(self, index):
        self.options['tab'] = index
        self.refresh()

    def display(self, packet):
        cards = packet.get('cards', {})
        changed = (list(self.cards) != list(cards) or
                   any(self.cards[k]['token'] != v['token'] for k, v in cards.items()))
        self.cards = cards
        if changed:
            self.choice.blockSignals(True)
            self.choice.clear()
            self.choice.addItems(list(cards))
            self.choice.blockSignals(False)
            if cards:
                saved = self.options.get('card')
                self.select(saved if saved in cards else next(iter(cards)))
            else:
                self.info = None
                self.clear_view()
                self.status.setText('Add SD Card (SPI) in Circuit, then apply the circuit.')
                self.controls()
        elif cards:
            info = cards[self.choice.currentText()]
            if any(self.info[k] != info[k] for k in ('inserted', 'protected')):
                self.status.clear()
            self.info = info
            self.update_card()

    def update_card(self):
        info = self.info
        if not self.status.text():
            self.show_state()
        state = 'Inserted' if info['inserted'] else 'Ejected'
        self.summary.setText(f"{state}  ·  {info['type']}  ·  {info['sectors']//2048} MiB" +
                             ('  ·  Protected' if info['protected'] else ''))
        if info['activity'] != self.log:
            self.log = info['activity']
            self.render_log()
        text = (f"{info['type']}   {info['sectors']:,} × 512 bytes\n"
                f"State    {'Ejected' if not info['inserted'] else 'Idle' if info['idle'] else 'Ready'}\n"
                f"Reads    {info['reads']:,} blocks    {info['reads']*512:,} bytes\n"
                f"Writes   {info['writes']:,} blocks    {info['writes']*512:,} bytes\n"
                f"Erased   {info['erased']:,} blocks\n"
                f"Errors   {info['errors']:,} total     {info['crc_errors']:,} CRC\n\n"
                f"CID   {info['cid']}\nCSD   {info['csd']}\nOCR   {info['ocr']}\n\n"
                + ('Temporary image · Ctrl+S to save\n' if info['temporary'] else 'Project image\n') + info['path'])
        if text != self.details.toPlainText():
            self.details.setPlainText(text)
        self.refresh()
        self.controls()

    def show_state(self):
        self.status.setText('Firmware may have unflushed changes. Eject to edit.' if self.info['inserted']
                            else 'Write protected' if self.info['protected'] else 'Ejected · Insert to use in firmware.')

    def controls(self):
        ready = self.info is not None and self.ticket is None
        self.tabs.setEnabled(self.info is not None)
        self.choice.setEnabled(self.ticket is None)
        self.disk.setEnabled(ready)
        self.toggle.setEnabled(ready)
        inserted = bool(self.info and self.info['inserted'])
        locked = bool(self.info and self.info['protected'])
        self.toggle.setText('Eject' if inserted else 'Insert')
        self.protect.setChecked(locked)
        self.protect.setEnabled(ready and not inserted)
        write = ready and not inserted and not locked
        for widget in (self.format_action, self.import_action, self.format_button, self.edit_button,
                       self.fill, self.load_sector):
            widget.setEnabled(write)
        self.edit_button.setEnabled(write and self.data is not None)
        self.save_sector.setEnabled(ready)
        selected = self.tree.currentItem()
        self.open_button.setEnabled(ready and bool(selected))
        self.download.setEnabled(ready and bool(selected and selected.text(2) == 'File'))
        self.edit_file.setEnabled(bool(selected and selected.text(2) == 'File'))
        self.rename.setEnabled(bool(selected))
        self.delete.setEnabled(bool(selected))
        for widget in (self.upload, self.new, self.more):
            widget.setEnabled(write and self.tree.isEnabled())
        self.up.setEnabled(ready and self.folder != '/')
        self.prev.setEnabled(self.sector > 0)
        self.next.setEnabled(bool(self.info and self.sector+1 < self.info['sectors']))

    def request(self, action, **fields):
        if not self.info or self.ticket is not None:
            return
        self.ticket = uuid4().hex
        self.request_key = self.key()
        self.request_path = fields.get('path')
        if action not in ('list', 'read'):
            self.status.setText('Working…')
        self.controls()
        self.owner.send('sd', ticket=self.ticket, card=self.choice.currentText(), token=self.info['token'],
                        revision=self.info['revision'], action=action, fields=fields)

    def key(self):
        return (self.info['token'], self.info['revision'], self.folder, self.sector)

    def reload(self):
        self.last_list = self.last_raw = None
        self.refresh()

    def refresh(self, *, immediate=False):
        if not self.info or self.ticket or not self.isVisible() or not hasattr(self.owner, 'worker'):
            return
        key = self.key()
        if self.tabs.currentIndex() == 0 and self.last_list != key:
            if self.owner.running and self.last_list and not immediate:
                if not self.timer.isActive():
                    self.timer.start(600)
                return
            self.request('list', path=self.folder)
        elif self.tabs.currentIndex() == 1 and self.last_raw != key:
            self.request('read', sector=self.sector)

    def completed(self, reply):
        self.ticket = None
        if not self.info or self.request_key[0] != self.info['token']:
            self.controls()
            self.refresh()
            return
        action = reply['action']
        error = reply.get('error', '')
        data = reply.get('data')
        if action == 'list':
            self.last_list = self.request_key
            self.tree.clear()
            self.tree.setEnabled(not error)
            if error:
                self.space.setText(error)
            else:
                for name, size, folder in sorted(data['items'], key=lambda item: (not item[2], item[0].lower())):
                    QTreeWidgetItem(self.tree, [name, '' if folder else f'{size:,} B', 'Folder' if folder else 'File'])
                self.space.setText(f"FAT{data['fat']}   ·   {data['free']/1048576:.2f} MiB free of {data['total']/1048576:.2f} MiB")
            self.show_state()
        elif action == 'read':
            self.last_raw = self.request_key
            if error:
                self.data = None
                self.raw.hide()
                self.status.setText(error)
            elif self.request_key[3] == self.sector:
                self.render_bytes(data)
        elif error:
            self.status.setText(error)
        elif action == 'preview':
            self.status.clear()
            self.preview(data)
        elif action == 'edit_text':
            self.finish_edit(data)
        else:
            self.status.setText(action.replace('_', ' ').capitalize() + ' completed')
            if action in ('format', 'import'):
                self.navigate('/')
            self.last_list = self.last_raw = None
        self.controls()
        self.refresh()

    def render_bytes(self, data):
        previous, self.data = self.data, data
        self.raw.show()
        for row, line_text in enumerate(hex_lines(data)):
            offset = row*16
            changed = previous and previous[offset:offset+16] != data[offset:offset+16]
            for c, value in enumerate((line_text[:4], line_text[7:54], line_text[56:])):
                item = self.raw.item(row, c)
                item.setText(value)
                item.setForeground(QBrush(QColor('#ffc175')) if changed else QBrush())

    def render_log(self):
        self.activity.clear()
        query = self.search.text().casefold()
        for when, command, sector, text in reversed(self.log or ()):
            values = [f'{when/1e6:.3f}', command, '' if sector is None else str(sector), text]
            if query in ' '.join(values).casefold():
                QTreeWidgetItem(self.activity, values)

    def show_address(self):
        self.options['sector'] = self.sector
        self.address.setText(hex(self.sector*512) if self.by.currentIndex() else str(self.sector))
        self.offset.setText(f'Sector {self.sector:,}    ·    0x{self.sector*512:08X}    ·    512 bytes')
        self.controls()

    def goto(self):
        try:
            target = number(self.address.text())
            if self.by.currentIndex():
                target //= 512
            if not 0 <= target < self.info['sectors']:
                raise ValueError
        except ValueError:
            self.status.setText('Address outside the card')
            return
        if target != self.sector:
            self.data = self.last_raw = None
            self.raw.hide()
        self.sector = target
        self.show_address()
        self.refresh()

    def move(self, delta):
        self.address.setText(str((self.sector + delta) * (512 if self.by.currentIndex() else 1)))
        self.goto()

    def toggle_card(self):
        if self.info['inserted'] and self.owner.running and not self.confirm('Eject during execution? Pending firmware writes may be lost.'):
            return
        self.request('eject' if self.info['inserted'] else 'insert')

    def change_protection(self):
        self.request('protect', enabled=self.protect.isChecked())

    def confirm(self, text):
        return QMessageBox.question(self, 'SD card', text, QMessageBox.StandardButton.Yes |
            QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Yes

    def format_card(self):
        sizes = ['FAT16', 'FAT32']
        if self.info['type'] == 'SDHC':
            sizes = ['FAT32']
        elif self.info['sectors'] < 131072:
            sizes = ['FAT16']
        choice, ok = QInputDialog.getItem(self, 'Format SD card', 'Filesystem', sizes, editable=False)
        if ok and self.confirm(f"Erase all data on {self.choice.currentText()} and format as {choice}?"):
            self.request('format', fmt=int(choice[3:]))

    def import_image(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Copy image onto card')
        if path and self.confirm('Replace the entire card with a copy of this image?'):
            self.request('import', host=Path(path))

    def export_image(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Export disk image', self.choice.currentText()+'.img')
        if path:
            self.request('export', host=Path(path))

    def write(self, data):
        if self.confirm(f'Overwrite sector {self.sector}? Raw writes may corrupt the filesystem.'):
            self.request('write', sector=self.sector, data=data)

    def edit(self):
        if self.data is None:
            return
        value, ok = QInputDialog.getMultiLineText(self, 'Edit raw sector', '512 bytes in hexadecimal',
            '\n'.join(self.data[i:i+16].hex(' ') for i in range(0, 512, 16)))
        if ok:
            try:
                data = bytes.fromhex(value)
                if len(data) != 512:
                    raise ValueError
            except ValueError:
                self.status.setText('Enter exactly 512 hexadecimal bytes')
                return
            self.write(data)

    def fill_sector(self):
        value, ok = QInputDialog.getText(self, 'Fill sector', 'Byte (0–255 or hexadecimal)', text='0xFF')
        if ok:
            try:
                self.write(bytes([number(value)] * 512))
            except (ValueError, OverflowError):
                self.status.setText('Enter a byte from 0 to 255')

    def import_sector(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Import 512-byte sector')
        if path and self.confirm(f'Overwrite sector {self.sector} with this file?'):
            self.request('import_sector', sector=self.sector, host=Path(path))

    def export_sector(self):
        path, _ = QFileDialog.getSaveFileName(self, 'Export sector', f'sector-{self.sector}.bin')
        if path:
            self.request('export_sector', sector=self.sector, host=Path(path))

    def navigate(self, folder):
        self.last_list = None
        self.folder = folder
        self.path.setText(folder)
        self.tree.clear()
        self.refresh()

    def selected(self):
        item = self.tree.currentItem()
        return str(PurePosixPath(self.folder) / item.text(0)) if item else None

    def open_selected(self):
        if self.ticket or not self.selected():
            return
        if self.tree.currentItem().text(2) == 'Folder':
            self.navigate(self.selected())
        else:
            self.request('preview', path=self.selected())

    def name(self, title, default=''):
        value, ok = QInputDialog.getText(self, title, 'Name', text=default)
        if ok and value.strip() and value not in ('.', '..') and not any(c in value for c in '/\\:'):
            return str(PurePosixPath(self.folder) / value)
        if ok:
            self.status.setText('Enter one file or directory name')

    def named(self, action):
        path = self.selected() if action == 'rename' else None
        name = self.name('Rename' if path else 'New folder', PurePosixPath(path).name if path else '')
        if name:
            if path:
                self.request('rename', path=path, new=name)
            else:
                self.request('mkdir', path=name)

    def new_file(self):
        path = self.name('Create file')
        if path:
            text, ok = QInputDialog.getMultiLineText(self, 'New file', 'UTF-8 text')
            if ok:
                self.request('create', path=path, data=text.encode())

    def edit_text(self):
        path = self.selected()
        if path:
            self.request('edit_text', path=path)

    def finish_edit(self, data):
        key, path = self.request_key, self.request_path
        try:
            text = data.decode('utf-8')
            if len(data) > 8192 or '\0' in text:
                raise ValueError
        except ValueError:
            self.status.setText('Use Download for binary files or files larger than 8 KiB.')
            return
        self.status.clear()
        value, ok = QInputDialog.getMultiLineText(self, 'Edit text file', path, text)
        if ok and value != text and self.confirm(f'Replace {path}?'):
            if not self.info or key != self.key():
                self.status.setText('Card changed during editing. Reopen the file.')
                return
            self.request('replace', path=path, data=value.encode())

    def delete_file(self):
        path = self.selected()
        if path and self.confirm(f'Delete {path}? Folders must be empty.'):
            self.request('delete', path=path)

    def upload_file(self):
        host, _ = QFileDialog.getOpenFileName(self, 'Upload to card')
        if host:
            self.request('upload', host=Path(host), path=str(PurePosixPath(self.folder) / Path(host).name))

    def download_file(self):
        path = self.selected()
        if path:
            host, _ = QFileDialog.getSaveFileName(self, 'Download file', PurePosixPath(path).name)
            if host:
                self.request('download', host=Path(host), path=path)

    def preview(self, data):
        dialog = QDialog(self)
        dialog.setWindowTitle('File preview · first 8 KiB')
        dialog.resize(660, 440)
        layout = QVBoxLayout(dialog)
        tabs = QTabWidget()
        layout.addWidget(tabs)
        for title, value in [('Text', data.decode('utf8', 'replace')), ('Hex', '\n'.join(hex_lines(data)))]:
            text = QPlainTextEdit()
            text.setPlainText(value)
            text.setReadOnly(True)
            text.setProperty('debugText', True)
            tabs.addTab(text, title)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.exec()
        dialog.deleteLater()
