"""Independent, manual verification widgets sharing the project's check files."""
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QThreadPool, Qt, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QHBoxLayout,
    QHeaderView, QInputDialog, QLabel, QMenu, QMessageBox, QPushButton, QSplitter,
    QSizePolicy, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)
from ..verification import check_location, export_report, relative_file
from .check_dialog import CheckDialog
from .help import set_help
from .verification_view import ComparisonView


class ReportExport(QObject):
    """Write the immutable snapshot away from both the GUI and simulator threads."""
    finished = Signal(str)

    def __init__(self, path, report):
        super().__init__()
        self.path, self.report = path, report

    def run(self):
        try:
            export_report(self.path, self.report)
            message = f'Exported results to {self.path}'
        except (OSError, ValueError) as error:
            message = str(error)
        self.finished.emit(message)


def line(layout):
    row = QHBoxLayout()
    row.setSpacing(6)
    layout.addLayout(row)
    return row


def button(row, title, slot):
    b = QPushButton(title)
    b.clicked.connect(slot)
    row.addWidget(b)
    return b


def note():
    widget = QLabel()
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    widget.setObjectName('note')
    return widget


class VerificationPanel(QWidget):
    def __init__(self, board, options):
        super().__init__()
        self.board, self.owner, self.options = board, board.owner, options
        self.store = self.owner.checks
        self.key = options.get('suite', '')
        self.suite = self.stamp = self.report = self.ticket = self.memory = None
        self.export_job = None
        self.revision = self.report_revision = None
        self.entries = []
        self.dependencies = ()
        self.current = -1
        self.stale = False
        self.ready = False
        self.names = None
        self.issue = ''
        self.conflict = False
        self.setMinimumWidth(530)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 8)
        row = line(layout)
        self.choice = QComboBox()
        self.choice.setAccessibleName('Verification suite')
        self.choice.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.choice.setMinimumContentsLength(9)
        self.choice.currentTextChanged.connect(self.select)
        row.addWidget(self.choice, 1)
        self.add = button(row, '+ Add check', self.add_check)
        self.load = button(row, 'Load…', self.load_file)
        self.save = button(row, 'Save', self.save_checks)
        self.reload = button(row, 'Reload', self.reload_suite)
        self.more = QPushButton('More')
        row.addWidget(self.more)
        menu = QMenu(self.more)
        self.more.setMenu(menu)
        menu.addAction('New suite…', self.new_suite)
        self.edit_action = menu.addAction('Edit check…', self.edit_check)
        self.duplicate = menu.addAction('Duplicate check', self.duplicate_check)
        self.delete = menu.addAction('Delete check…', self.delete_check)
        menu.addSeparator()
        self.capture = menu.addAction('Capture current bytes…', self.capture_selected)
        self.copy = menu.addAction('Copy differences', self.copy_differences)
        self.export = menu.addAction('Export results…', self.export_results)
        set_help(self.choice, 'Verification suites', 'Select a suite from checks/ or use More → New suite. '
                 'Several widgets can show different suites at the same time. Edits to a suite are shared.')
        set_help(self.save, 'Save checks', 'Save all changed verification files in checks/. Ctrl+S also saves them with the project.')
        set_help(self.reload, 'Reload checks', 'Read the suite and expected files again. You will be asked before '
                 'pending edits are discarded. Checking remains manual.')
        set_help(self.more, 'Verification actions', 'Start a suite, edit a check or capture a memory block. '
                 'Copy up to 10,000 differences from one block or export all results to JSON or CSV.')
        set_help(self.load, 'Load expectations', 'Load a version 1 JSON suite, a binary file or a text pattern. '
                 'References are copied into checks/. Edit the project copies in your external editor.')
        set_help(self.add, 'Add check', CheckDialog.HELP)
        row = line(layout)
        self.check = button(row, 'Check now', self.check_now)
        self.check.setObjectName('primaryButton')
        set_help(self.check, 'Check paused state', 'Runs all enabled checks together. Pausing and stepping never run them automatically. '
                 'After the chip changes, press Check now again to replace outdated results.')
        self.failures = QCheckBox('Failures only')
        set_help(self.failures, 'Filter results', 'Show comparisons that failed and checks that could not be evaluated.')
        self.failures.toggled.connect(self.filter_rows)
        row.addWidget(self.failures)
        self.summary = QLabel()
        row.addWidget(self.summary, 1)
        self.context = note()
        layout.addWidget(self.context)
        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.split.setMinimumHeight(224)
        self.split.setChildrenCollapsible(False)
        layout.addWidget(self.split, 1)
        self.table = QTableWidget(0, 5)
        self.table.setAccessibleName('Verification checks')
        self.table.setHorizontalHeaderLabels(['Check', 'Location', 'Expected', 'Actual', 'Status'])
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(29)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(4, 98)
        self.table.itemChanged.connect(self.toggle_enabled)
        self.table.currentCellChanged.connect(self.show_selection)
        self.table.cellDoubleClicked.connect(lambda *_: self.edit_check())
        self.split.addWidget(self.table)
        set_help(self.table, 'Verification results', 'Check the box beside each comparison to include it. Double-click to edit. '
                 'Click a row to see differences. Use More for capture, duplicate, delete, copy or export.')
        self.detail = QWidget()
        lower = QVBoxLayout(self.detail)
        lower.setContentsMargins(0, 2, 0, 0)
        self.stats = note()
        lower.addWidget(self.stats)
        row = line(lower)
        self.first = button(row, 'First', lambda: self.jump(0))
        self.prev = button(row, '‹ Prev', lambda: self.jump(-1))
        self.next = button(row, 'Next ›', lambda: self.jump(1))
        self.only = QCheckBox('Differences only')
        set_help(self.only, 'Differences only', 'See one row per mismatched byte. Select a row to use its address in Memory.')
        self.only.toggled.connect(self.show_bytes)
        row.addWidget(self.only)
        row.addStretch(1)
        self.fmt = QComboBox()
        self.fmt.addItems(['Hex', 'Decimal', 'ASCII'])
        self.fmt.setAccessibleName('Memory comparison format')
        self.fmt.currentIndexChanged.connect(self.show_bytes)
        row.addWidget(self.fmt)
        self.open = button(row, 'Open in Memory', self.open_memory)
        set_help(self.open, 'Open in Memory', 'Add a live memory widget at this difference, or at the start of a matching range.')
        self.view = ComparisonView()
        self.view.clicked.connect(self.select_difference)
        lower.addWidget(self.view, 1)
        self.split.addWidget(self.detail)
        self.split.setSizes([165, 240])
        self.detail.hide()
        self.status = note()
        layout.addWidget(self.status)
        self.refresh(force=True)
        if board.packet:
            self.display(board.packet)

    def select(self, name):
        if name:
            self.key = self.options['suite'] = name
            self.report = None
            self.stale = False
            self.status.clear()
            self.refresh(force=True)

    def refresh(self, force=False, *, saved=False):
        try:
            names = self.store.names()
            if self.key and self.key not in names:
                names.insert(0, self.key)
            if names and not self.key:
                self.key = self.options['suite'] = names[0]
            if self.names != names or self.choice.currentText() != self.key:
                self.names = names
                self.choice.blockSignals(True)
                self.choice.clear()
                self.choice.addItems(names)
                self.choice.setCurrentText(self.key)
                self.choice.blockSignals(False)
            current = self.store.stamp((self.key, *self.dependencies)) if self.key else ()
            changed = self.stamp != current
            if not force and not changed:
                self.controls()
                return
            self.issue = ''
            suite = self.store.suite(self.key) if self.key else None
            if self.report and suite != self.suite:
                self.report = None
                self.stale = True
            elif changed and self.report:
                # Saving staged bytes changes their disk timestamp, but the
                # worker has already compared the exact contents we just wrote.
                if not saved or any(old != new and not old[1] for old, new in zip(self.stamp, current)):
                    self.stale = True
            self.suite = suite
            self.entries = suite['checks'] if suite else []
            self.dependencies = tuple(sorted({row['file'] for row in self.entries if 'file' in row}))
        except (ValueError, OSError) as error:
            self.issue = str(error)
            self.entries = []
            self.suite = self.report = None
            self.dependencies = ()
        self.stamp = self.store.stamp((self.key, *self.dependencies)) if self.key else ()
        self.conflict = bool(set(self.store.conflicts()).intersection((self.key, *self.dependencies)))
        if self.issue:
            self.status.setText(self.issue)
        elif self.conflict:
            self.status.setText('Files changed outside the app. Reload or Save project as… to keep your edits.')
        else:
            self.status.clear()
        self.render()

    def display(self, packet):
        self.revision = packet.get('stop_revision')
        state = packet['state']
        ready = state.loaded and state.available and not packet['running'] and not packet.get('files_busy')
        if packet.get('reset'):
            self.report = self.ticket = None
            self.table.setEnabled(True)
            self.stale = False
            if not self.conflict:
                self.status.setText(self.issue)
            self.render()
        elif self.report and not self.stale and self.report_revision != self.revision:
            self.stale = True
            self.render()
        if self.ready != ready:
            self.ready = ready
            self.controls()

    def controls(self):
        idle = self.ticket is None
        index = self.table.currentRow()
        selected = idle and 0 <= index < len(self.entries) and not self.table.isRowHidden(index)
        self.choice.setEnabled(idle and bool(self.names))
        self.save.setEnabled(idle and bool(self.store.pending))
        self.add.setEnabled(idle and not self.issue and not self.conflict)
        self.load.setEnabled(idle)
        self.reload.setEnabled(idle and bool(self.key))
        self.more.setEnabled(idle)
        self.check.setEnabled(bool(idle and self.ready and not self.issue and not self.conflict and
                                   any(row.get('enabled', True) for row in self.entries)))
        self.check.setText('Checking…' if not idle else 'Check now')
        for action in (self.edit_action, self.duplicate, self.delete):
            action.setEnabled(selected and not self.conflict)
        self.capture.setEnabled(bool(selected and self.ready and not self.conflict and
                                     self.entries[index].get('type') == 'memory'))
        self.export.setEnabled(bool(self.report and not self.stale and self.export_job is None))
        self.copy.setEnabled(bool(self.memory and not self.stale and self.current >= 0))
        if not self.key:
            self.context.setText('Add a check or load a JSON suite, binary file or text pattern.')
        elif self.issue:
            self.context.setText(f'Cannot load checks/{self.key}')
        else:
            title = self.suite['name'] if self.suite else self.key
            pending = any(n in self.store.pending for n in (self.key, *self.dependencies))
            info = 'Unsaved' if pending else 'Saved'
            if self.report:
                r = self.report
                info += f'  ·  {r.instructions:,} instructions  ·  CPU{r.core} PC 0x{r.pc:08X}'
            if not self.ready:
                info += '  ·  Pause a loaded program to check'
            self.context.setText(f'{title}  ·  {info}')
        self.choice.setToolTip(str(self.store.root / self.key) if self.store.root and self.key else 'Ctrl+S to save checks/ with this project')

    def render(self):
        results = self.report.results if self.report else ()
        counts = {s: sum(bool(r and r.status == s) for r in results) for s in ('Passed', 'Failed', 'Error')}
        colors = {'Passed':'#73dfbc', 'Failed':'#ff9999', 'Error':'#ffc175', 'Outdated':'#ffc175'}
        if self.stale:
            self.summary.setText('<span style="color:#ffc175">Outdated · check again</span>')
        elif results:
            self.summary.setText(' &nbsp; '.join(f'<span style="color:{colors[s]}">{n} {s.lower()}{"s" if s == "Error" and n != 1 else ""}</span>'
                                                  for s, n in counts.items()))
        else:
            self.summary.setText('Not checked')
        current = self.table.currentRow()
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.entries))
        for i, row in enumerate(self.entries):
            result = results[i] if results else None
            enabled = row.get('enabled', True)
            status = ('Disabled' if not enabled else 'Outdated' if self.stale else
                      result.status if result else 'Not checked')
            expected = result.expected if result else str(row.get('file', row.get('expected', '')))[:80]
            actual = (result.error or result.actual) if result else '—'
            for j, text in enumerate((row['name'], check_location(row), expected, actual, status)):
                item = QTableWidgetItem(text)
                if j == 0:
                    item.setCheckState(Qt.CheckState.Checked if enabled else Qt.CheckState.Unchecked)
                if j == 4 or not enabled:
                    item.setForeground(QColor(colors.get(status, '#98a9bf')))
                if result and result.mask and j in (2, 3, 4):
                    item.setToolTip(f'{text}\nBit mask {result.mask}')
                else:
                    item.setToolTip(text)
                self.table.setItem(i, j, item)
        self.table.blockSignals(False)
        self.filter_rows()
        if self.entries and (current < 0 or current >= len(self.entries)):
            current = 0
        if current >= 0 and current < len(self.entries) and not self.table.isRowHidden(current):
            self.table.setCurrentCell(current, 0)
        self.show_selection()

    def filter_rows(self):
        for i in range(len(self.entries)):
            item = self.table.item(i, 4)
            self.table.setRowHidden(i, self.failures.isChecked() and item.text() not in ('Failed', 'Error'))
        if self.table.currentRow() < 0 or self.table.isRowHidden(self.table.currentRow()):
            visible = next((i for i in range(len(self.entries)) if not self.table.isRowHidden(i)), None)
            if visible is not None:
                self.table.setCurrentCell(visible, 0)
        self.show_selection()

    def show_selection(self):
        index = self.table.currentRow()
        result = (self.report.results[index] if self.report and 0 <= index < len(self.report.results)
                  and not self.table.isRowHidden(index) else None)
        self.memory = result.memory if result else None
        self.detail.setVisible(bool(self.memory))
        if not self.issue and not self.conflict:
            message = result.error if result else ''
            if result and result.mask:
                message = f'Bit mask {result.mask}   ·   Only set bits are compared'
            self.status.setText(message)
        if self.memory:
            stats = self.memory.stats()
            self.current = self.memory.differences.find(b'\1')
            self.stats.setText(f"{stats['address']}   ·   {stats['matched']:,}/{stats['compared']:,} matched"
                               f"   ·   {stats['mismatches']:,} different   ·   {stats['ignored']:,} ignored"
                               f"   ·   {stats['percent']:.3f}%")
            self.show_bytes()
        else:
            self.view.show_memory(None, False, 0, -1)
            self.current = -1
        self.controls()

    def show_bytes(self):
        if self.memory:
            self.view.show_memory(self.memory, self.only.isChecked(), self.fmt.currentIndex(), self.current)
            self.position()

    def position(self):
        changes = self.memory.differences
        self.first.setEnabled(self.current > 0 and changes.find(b'\1', 0, self.current) >= 0)
        self.prev.setEnabled(self.first.isEnabled())
        self.next.setEnabled(self.current >= 0 and changes.find(b'\1', self.current+1) >= 0)
        if self.current >= 0 and not self.conflict:
            d = self.memory.detail(self.current)
            self.status.setText(f"{d['address']}   ·   +0x{self.current:X}   ·   Expected {d['expected']}"
                                f"   ·   Actual {d['actual']}   ·   Mask {d['mask']}   ·   XOR {d['xor']}")

    def jump(self, direction):
        if not self.memory:
            return
        changes = self.memory.differences
        offset = (changes.rfind(b'\1', 0, self.current) if direction < 0 else
                  changes.find(b'\1', self.current+1 if direction else 0))
        if offset >= 0:
            self.current = offset
            self.view.go(offset)
            self.position()

    def select_difference(self, index):
        if not self.memory or not index.isValid():
            return
        model = self.view.rows
        start = model.offset(index.row())
        offset = start if model.only else self.memory.differences.find(b'\1', start, start+model.GROUP)
        if offset >= 0:
            self.current = offset
            self.view.go(offset, center=False)
            self.position()

    def open_memory(self):
        if self.memory:
            address = self.memory.address + max(0, self.current)
            self.board.add('memory', dict(kind='memory', options={'address':f'0x{address:08X}'}))

    def edited(self, key, index=0):
        self.key = self.options['suite'] = key
        self.failures.setChecked(False)
        self.board.refresh_checks()
        self.refresh(force=True)
        if self.entries:
            self.table.setCurrentCell(min(index, len(self.entries)-1), 0)
        self.owner.document_changed()

    def save_checks(self):
        if not self.store.root or not self.store.root.parent.is_dir():
            self.owner.save_project()
            return
        try:
            self.store.save()
            self.board.refresh_checks(saved=True)
            self.owner.document_changed()
            self.status.setText(f'Saved verification files in {self.store.root}')
        except (ValueError, OSError) as error:
            self.status.setText(str(error))

    def reload_suite(self):
        pending = set(self.store.pending).intersection((self.key, *self.dependencies))
        if pending:
            response = QMessageBox.question(self, 'Reload verification files?',
                'Discard unsaved changes to the selected suite and its pending reference files?\n'
                + '\n'.join(sorted(pending)), QMessageBox.StandardButton.Discard |
                QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
            if response != QMessageBox.StandardButton.Discard:
                return
            self.store.discard(pending)
            if self.key not in self.store.names():
                self.key = self.options['suite'] = ''
                self.report = None
                self.stale = False
            self.board.refresh_checks()
            self.owner.document_changed()
        self.refresh(force=True)

    def new_suite(self):
        title, ok = QInputDialog.getText(self, 'New verification suite', 'Suite name')
        if ok and title.strip():
            try:
                self.report = None
                self.stale = False
                self.edited(self.store.create(title.strip()))
            except (ValueError, OSError) as error:
                self.status.setText(str(error))

    def load_file(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Load verification suite or pattern',
            str(self.store.root or ''), 'Verification (*.json *.bin *.txt *.hex);;All files (*)')
        if not path:
            return
        path = Path(path)
        try:
            if path.suffix.lower() == '.json':
                key = self.store.import_suite(path)
                self.select(key)
                self.board.refresh_checks()
                self.owner.document_changed()
            else:
                fmt = 'hex' if path.suffix.lower() in ('.hex', '.txt') else 'binary'
                self.edit(None, dict(type='memory', name=path.stem, format=fmt, file=str(path)))
        except (ValueError, OSError) as error:
            self.status.setText(str(error))

    def add_check(self):
        self.edit(None, None)

    def edit_check(self):
        index = self.table.currentRow()
        if index >= 0:
            self.edit(index, self.entries[index])

    def edit(self, index, initial):
        stamp = self.stamp
        dialog = CheckDialog(self, initial, adding=index is None)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        row, additions = dialog.row, dialog.additions
        dialog.deleteLater()
        if not accepted:
            return
        self.refresh()
        if self.stamp != stamp:
            self.status.setText('Suite changed while editing. Reopen the check.')
            return
        if row['type'] == 'memory' and 'format' not in row:
            self.start_capture(row, index)
        else:
            self.replace_row(index, row, additions)

    def replace_row(self, index, row, additions=None):
        if self.key and (self.conflict or self.issue or self.stamp != self.store.stamp((self.key, *self.dependencies))):
            self.refresh(force=True)
            if not self.issue and not self.conflict:
                self.status.setText('The suite changed on disk. Review it and try again.')
            return
        rows = list(self.entries)
        if index is None:
            index = len(rows)
            rows.append(row)
        elif row is None:
            del rows[index]
        else:
            rows[index] = row
        try:
            if self.suite is None:
                key = self.store.create('Verification', rows, additions)
            else:
                key = self.key
                self.store.update(key, self.suite, rows, additions)
            self.edited(key, index)
        except (ValueError, OSError) as error:
            self.status.setText(str(error))

    def duplicate_check(self):
        index = self.table.currentRow()
        if index >= 0:
            row = self.entries[index]
            self.replace_row(None, dict(row, name=row['name'] + ' copy'))

    def delete_check(self):
        index = self.table.currentRow()
        stamp = self.stamp
        if index >= 0 and QMessageBox.question(self, 'Delete check?',
                'Remove this check from the suite? Reference files will be kept.',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) == QMessageBox.StandardButton.Yes:
            if stamp != self.stamp:
                self.status.setText('Suite changed. Select the check again.')
            else:
                self.replace_row(index, None)

    def toggle_enabled(self, item):
        if item.column() == 0:
            enabled = item.checkState() == Qt.CheckState.Checked
            row = self.entries[item.row()]
            if row.get('enabled', True) != enabled:
                self.replace_row(item.row(), dict(row, enabled=enabled))

    def check_now(self):
        self.refresh(force=True)
        if self.check.isEnabled():
            self.request(suite=deepcopy(self.suite))

    def capture_selected(self):
        index = self.table.currentRow()
        if index >= 0:
            self.start_capture(self.entries[index], index)

    def start_capture(self, row, index):
        if not self.ready or self.conflict:
            self.status.setText('Pause a loaded program and resolve external changes before capturing.')
            return
        try:
            stamp = self.stamp
            key, ok = QInputDialog.getText(self, 'Capture memory reference', 'Binary filename inside checks/',
                text=self.store.available_name('reference.bin'))
            if not ok:
                return
            key = relative_file(key.strip())
            if not key.lower().endswith('.bin'):
                raise ValueError('Choose a .bin filename')
            target_stamp = self.store.stamp([key])
            if key in self.store.pending or self.store.disk_stamp(key) is not None:
                if QMessageBox.question(self, 'Replace expected bytes?',
                        f'Replace checks/{key} for all checks using this file?',
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                        QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
                    return
            self.refresh()
            if stamp != self.stamp or not self.ready:
                raise ValueError('Execution or the suite changed. Capture again while paused.')
            self.capture_target = index, key, row, target_stamp
            self.request(capture=row)
        except (OSError, ValueError) as error:
            self.status.setText(str(error))

    def request(self, **fields):
        if self.ticket is not None:
            return
        self.ticket = uuid4().hex
        self.request_revision = self.revision
        self.request_stamp = self.stamp
        self.table.setEnabled(False)
        self.controls()
        self.status.setText('Reading paused state…')
        self.owner.send('verify', ticket=self.ticket, revision=self.revision,
                        inputs=self.store.inputs(), **fields)

    def completed(self, reply):
        self.ticket = None
        self.table.setEnabled(True)
        self.refresh()
        if 'error' in reply:
            self.status.setText(reply['error'])
        elif self.stamp != self.request_stamp or self.revision != self.request_revision:
            self.status.setText('Data or execution changed. Check again.')
        elif 'data' in reply:
            index, key, row, stamp = self.capture_target
            if self.store.stamp([key]) != stamp:
                self.status.setText('Reference changed during capture. Try again.')
                return
            updated = {k:v for k, v in row.items() if k not in ('mask', 'expected', 'repeat', 'end')}
            updated.update(format='binary', file=key, length=len(reply['data']))
            self.replace_row(index, updated, {key: reply['data']})
        else:
            self.report = reply['report']
            self.report_revision = self.revision
            self.stale = False
            self.render()
            failed = next((i for i, r in enumerate(self.report.results)
                           if r and r.status in ('Failed', 'Error')), None)
            if failed is not None:
                self.table.setCurrentCell(failed, 0)
        self.controls()

    def copy_differences(self):
        if not self.memory:
            return
        lines = ['Address\tOffset\tExpected\tActual\tMask\tXOR']
        for i in self.memory.offsets():
            if len(lines) > 10000:
                self.status.setText('Copied the first 10,000 differences. Export for the complete list.')
                break
            lines.append('\t'.join(str(v) for v in self.memory.detail(i).values()))
        QApplication.clipboard().setText('\n'.join(lines))

    def export_results(self):
        path, selected = QFileDialog.getSaveFileName(self, 'Export verification results',
            'verification-results', 'JSON (*.json);;CSV (*.csv)')
        if path and self.report and not self.stale and self.export_job is None:
            if not Path(path).suffix:
                path += '.csv' if selected.startswith('CSV') else '.json'
            self.export_job = ReportExport(path, self.report)
            self.export_job.finished.connect(self.export_completed)
            self.status.setText('Exporting results…')
            self.controls()
            QThreadPool.globalInstance().start(self.export_job.run)

    @Slot(str)
    def export_completed(self, message):
        self.export_job = None
        self.status.setText(message)
        self.controls()

