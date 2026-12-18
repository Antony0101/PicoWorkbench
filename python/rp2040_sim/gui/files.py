"""Single-buffer editor integration with the simulated MicroPython filesystem."""
from pathlib import Path
import posixpath

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QFileDialog, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QMenu, QMessageBox, QProgressBar, QPushButton,
    QScrollArea, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ..device_files import device_path
from .menus import popup_menu
from .help import ask_text, help_button, set_help


FILES_HELP = (
    'Manage files inside the simulated Pico’s MicroPython flash filesystem. These are device files, separate from files in your host project folder. '
    'The panel is available in MicroPython projects and requires an idle, confirmed REPL prompt and an applied circuit.\n\n'
    'Pico uses the B2 ROM and 2 MiB flash; Pico 2 uses the A2 ROM, a separate Arm UART firmware and 4 MiB flash with a 3 MiB filesystem. USB and Python threads are disabled on Pico 2.\n\n'
    'Click Boot/connect to REPL. If a Python program or saved main.py is running, use Interrupt Python explicitly first; pausing CPU execution alone does not make the interpreter idle. '
    'The panel does not automatically interrupt your program.\n\n'
    'Open Python copies a device .py file into the editor; Save to Pico writes the editor to a device path. Upload and Download transfer arbitrary files. '
    'Folders can be created, renamed, entered, or deleted when empty; recursive folder transfers and deletion are not supported.\n\n'
    'File operations use the interpreter and advance simulated time. Execution controls and manual UART input are unavailable while a transfer owns the REPL. '
    'Export flash image preserves the device filesystem for another session; Ctrl+S saves host project files rather than exporting the entire device flash.'
)


class FilesPanel(QWidget):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.number = 0
        self.pending = None
        self.connected = self.active = self.python = False
        self.refresh_pending = False
        self.seen_idle = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        connect = QHBoxLayout()
        self.connect_button = QPushButton('Boot/connect to REPL')
        self.connect_button.clicked.connect(self.connect_device)
        set_help(self.connect_button, 'Boot or connect to the MicroPython prompt',
            'Boot or connect to the bundled MicroPython UART interpreter and confirm that its REPL prompt is idle. '
            'Use this before file operations. If an existing program or saved main.py is running, click Interrupt Python first. '
            'This action does not silently interrupt your program.')
        connect.addWidget(self.connect_button)
        self.interrupt = QPushButton('Interrupt Python')
        self.interrupt.clicked.connect(lambda: window.send('interrupt_python'))
        set_help(self.interrupt, 'Interrupt the Python program',
            'Send an interrupt to the running MicroPython program so that the interpreter can return to its REPL prompt. '
            'This stops Python execution rather than merely pausing CPU time. Use it when main.py or an uploaded script keeps running and you need to manage device files.')
        connect.addWidget(self.interrupt)
        connect.addWidget(help_button(self, 'Pico files and the MicroPython REPL', FILES_HELP))
        set_help(self, 'Pico files and the MicroPython REPL', FILES_HELP)
        layout.addLayout(connect)
        row = QHBoxLayout()
        self.path = QLineEdit('/')
        self.path.setAccessibleName('Device directory')
        set_help(self.path, 'Device directory path',
            'Enter a directory in the simulated Pico’s filesystem, such as / or /lib, then press Enter or Refresh. '
            'This is a device path, not a folder on your computer. Activate a folder in the list to enter it, or use Up to go to its parent.')
        self.path.returnPressed.connect(self.refresh)
        row.addWidget(self.path, 1)
        self.up = QPushButton('Up')
        self.up.clicked.connect(lambda: self.navigate(posixpath.dirname(self.path.text()) or '/'))
        set_help(self.up, 'Parent device directory',
            'List the parent of the current MicroPython device directory. From /, Up stays at /. This does not change host directories or program execution.')
        row.addWidget(self.up)
        self.refresh_button = QPushButton('Refresh')
        self.refresh_button.clicked.connect(self.refresh)
        set_help(self.refresh_button, 'Refresh device files',
            'Ask the idle MicroPython interpreter to list the device directory in the path field and report available flash space. '
            'This advances simulated time while the directory helper runs. It does not read a folder from your computer.')
        row.addWidget(self.refresh_button)
        layout.addLayout(row)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(['Name', 'Size', 'Type'])
        self.tree.setRootIsDecorated(False)
        self.tree.setAccessibleName('Pico files')
        set_help(self.tree, 'Files stored on the simulated Pico',
            'Select an entry for Open Python, Download, Rename, or Delete. Activate a folder to enter it. '
            'Size is shown in bytes for files. The right-click menu offers the same actions as the buttons. '
            'Only UTF-8 .py files can be opened in the editor; use Download for binary or other file types.')
        self.tree.itemActivated.connect(lambda *_: self.open_selected())
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.context_menu)
        body = QHBoxLayout()
        body.addWidget(self.tree, 1)
        layout.addLayout(body, 1)
        grid = QGridLayout()
        self.actions = {}
        action_help = {
            'Open Python': 'Read the selected UTF-8 .py file from the simulated Pico into the existing editor. Unsaved editor changes are protected. '
                           'This does not run the file or change the identity of the last uploaded program. If you edit the buffer while the read is pending, '
                           'the received text does not overwrite those new edits. A selected folder is opened instead.',
            'Save to Pico…': 'Write the editor’s current text as a UTF-8 file at a device path that you choose, such as /main.py. '
                             'You are asked before replacing an existing destination. Saving does not execute the buffer. '
                             'Ctrl+S saves host project files; use this action to update a file inside MicroPython flash.',
            'Upload…': 'Choose a file on your computer and copy it into the current device directory. Binary files are supported, and existing destinations require confirmation. '
                       'Uploads stage data in a temporary device file and replace the destination after the transfer completes. This does not automatically run uploaded Python code.',
            'Download…': 'Copy the selected device file to a location on your computer. Binary files are supported. '
                         'Downloads use a temporary host file before replacing the chosen destination on successful completion. Folder downloads are not recursive.',
            'New folder…': 'Create one folder inside the current device directory. Its parent directory must already exist. '
                           'For example, create lib under / before uploading a module to /lib.',
            'Rename…': 'Change the selected device file or folder to the device path you enter. This changes the MicroPython filesystem, not the name of a host source file. '
                       'It requires an idle REPL and follows the interpreter’s normal filesystem rules.',
            'Delete…': 'Delete the selected device file or empty directory after confirmation. Nonempty folders are not deleted recursively. '
                      'This modifies simulated flash; export a flash image if you need a saved copy of the device filesystem.'}
        for i, (label, fn) in enumerate([
            ('Open Python', self.open_selected), ('Save to Pico…', self.save_editor),
            ('Upload…', self.upload), ('Download…', self.download),
            ('New folder…', self.mkdir), ('Rename…', self.rename), ('Delete…', self.delete)]):
            button = QPushButton(label)
            set_help(button, label.replace('…', '') + ' — Pico files', action_help[label])
            button.clicked.connect(fn)
            grid.addWidget(button, i//2, i%2)
            self.actions[label] = button
        controls = QWidget()
        controls.setLayout(grid)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(controls)
        scroll.setMinimumWidth(240)
        scroll.setMaximumWidth(360)
        body.addWidget(scroll)
        self.progress = QProgressBar()
        self.progress.setAccessibleName('Device transfer progress')
        set_help(self.progress, 'Device transfer progress',
            'Progress is reported for the active file helper or transfer. File operations execute through the MicroPython interpreter in chunks, advancing simulated time. '
            'Wait for completion before using manual UART or execution controls.')
        footer = QHBoxLayout()
        footer.addWidget(self.progress, 1)
        self.cancel = QPushButton('Cancel file operation')
        self.cancel.clicked.connect(lambda: window.send('files_cancel'))
        set_help(self.cancel, 'Cancel a device file operation',
            'Request cancellation of the current file job. Transfers stop between interpreter helpers and clean up staging files. '
            'If an upload’s final rename has already begun, it completes. Read the status message before starting another operation; '
            'a recovery error can identify a temporary file that needs removal after reconnecting.')
        footer.addWidget(self.cancel)
        layout.addLayout(footer)
        self.status = QLabel('MicroPython files require an idle REPL. Interrupt a running program first.')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

    def connect_device(self):
        self.refresh_pending = True
        self.window.send('files_connect')

    def display(self, packet):
        stepping = packet.get('execution_mode') == 'step'
        self.python = self.window.project.builtin == 'micropython'
        self.connected = self.python and packet.get('python_idle', False)
        self.active = packet.get('files_busy', False) or self.pending is not None
        if packet.get('reset'):
            self.seen_idle = False
            self.refresh_pending = False
            self.tree.clear()
        enabled = self.connected and not self.active and not self.window.busy and not self.window.circuit_pending and not stepping
        for button in [*self.actions.values(), self.up, self.refresh_button, self.path]:
            button.setEnabled(enabled)
        self.connect_button.setEnabled(self.python and not self.active and not packet.get('repl_connect') and not self.connected and not stepping)
        self.interrupt.setEnabled(self.python and not self.active and not stepping)
        self.cancel.setEnabled(bool(packet.get('files_busy')))
        progress = packet.get('files_progress')
        if progress:
            done, total = progress
            self.progress.setRange(0, max(1, total))
            self.progress.setValue(done)
        else:
            self.progress.setRange(0, 1)
        if stepping and self.python:
            self.status.setText('Select Normal mode to use Python uploads and device files.')
        elif not self.python:
            self.status.setText('Files are available in MicroPython projects.')
        elif packet.get('repl_connect'):
            self.status.setText('Waiting for the idle REPL; use Interrupt Python if main.py is running.')
        elif self.active:
            self.status.setText('Transferring through the interpreter; virtual time advances.')
        elif not self.connected:
            self.status.setText('Program running or REPL unconfirmed. Boot/connect, or Interrupt Python first.')
        # A dashboard can keep this tool visible while a script finishes.
        # Only an explicit connect or filesystem operation may claim the REPL.
        if enabled and not self.active and not self.seen_idle:
            self.status.setText('Connected. Refresh to list device files.')
        if enabled and self.isVisible() and self.refresh_pending:
            self.seen_idle = True
            self.refresh_pending = False
            self.refresh()

    def start(self, operation, path=None, callback=None, **fields):
        if self.pending is not None or not self.connected:
            self.status.setText('Wait for an idle Python prompt before using files.')
            return
        try:
            path = device_path(path or self.path.text())
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.number += 1
        self.pending = (self.number, callback)
        self.window.send('files', id=self.number, operation=operation, path=path, **fields)
        for button in self.actions.values():
            button.setEnabled(False)

    def completed(self, result):
        if self.pending is None or result.request != self.pending[0]:
            return
        _, callback = self.pending
        self.pending = None
        self.progress.setRange(0, 1)
        self.progress.setValue(1 if result.ok else 0)
        if not result.ok:
            self.status.setText(result.error)
            self.window.logs.appendPlainText(f'Pico files: {result.error}')
        elif callback:
            callback(result)
        else:
            self.status.setText(f'{result.operation.title()} completed: Pico:{result.path}')
        if result.ok and result.operation in ('upload', 'mkdir', 'rename', 'delete'):
            self.refresh_pending = True

    def refresh(self):
        self.seen_idle = True
        def listed(result):
            self.tree.clear()
            self.path.setText(result.path)
            for entry in sorted(result.value['entries'], key=lambda e: (not e['directory'], e['name'])):
                item = QTreeWidgetItem([entry['name'], '' if entry['directory'] else str(entry['size']),
                                       'Folder' if entry['directory'] else 'File'])
                item.setData(0, Qt.ItemDataRole.UserRole, entry['directory'])
                self.tree.addTopLevelItem(item)
            self.tree.resizeColumnToContents(0)
            self.status.setText(f'{len(result.value["entries"])} entries · {result.value["free"]:,} bytes free')
        self.start('list', callback=listed)

    def navigate(self, path):
        self.path.setText(device_path(path))
        self.refresh()

    def selected(self):
        item = self.tree.currentItem()
        if item is None:
            self.status.setText('Select a file or folder first.')
            return None
        return device_path(posixpath.join(self.path.text(), item.text(0))), bool(item.data(0, Qt.ItemDataRole.UserRole))

    def open_selected(self):
        selected = self.selected()
        if selected is None:
            return
        path, directory = selected
        if directory:
            self.navigate(path)
            return
        if not path.endswith('.py'):
            self.status.setText('Use Download for binary and non-Python files.')
            return
        if not self.window.confirm_unsaved():
            return
        revision = self.window.editor.document().revision()
        def opened(result):
            if self.window.editor.document().revision() != revision:
                self.status.setText('Editor changed during transfer; file was not opened. Retry Open or Download.')
                return
            try:
                text = result.value.decode('utf8')
            except UnicodeError:
                self.status.setText('File is not UTF-8 Python source. Use Download.')
                return
            window = self.window
            window.device_source_path = result.path
            window.device_source_saved = text
            window.source_path = None
            window.project.source = ''
            window.source_saved = text
            window.editor.setPlainText(text)
            window.document_changed()
            window.panels.reveal('editor')
            self.status.setText('Opened Pico:' + result.path + ' · use Save to Pico for device changes')
        self.start('read', path, opened)

    def save_editor(self):
        window = self.window
        path, ok = ask_text(self, 'Save editor to Pico', 'Device file path',
            text=getattr(window, 'device_source_path', None) or posixpath.join(self.path.text(), 'main.py'),
            help_title='Save the editor to a device file',
            help_text='Enter the destination inside the simulated Pico’s MicroPython filesystem, such as /main.py or /lib/example.py. '
                      'This is a device path, not a path on your computer. The parent directory must already exist.\n\n'
                      'After you confirm the path and replacement prompt, the current editor text is written as UTF-8 through the idle REPL. '
                      'Saving does not execute the code. Ctrl+S saves host project files; Export flash image preserves the entire device filesystem for another session.')
        if not ok:
            return
        if QMessageBox.question(self, 'Save to Pico', 'Replace the device file if it exists?\nPico:' + path) != QMessageBox.StandardButton.Yes:
            return
        text = window.editor.toPlainText()
        revision = window.editor.document().revision()
        def saved(result):
            if window.editor.document().revision() == revision:
                window.device_source_path = result.path
                window.device_source_saved = text
                window.document_changed()
            elif window.device_source_path == result.path:
                window.device_source_saved = text
                window.document_changed()
            self.status.setText('Saved Pico:' + result.path + ('; editor has newer changes' if window.editor.document().revision()!=revision else ''))
        self.start('upload', path, saved, data=text.encode('utf8'))

    def upload(self):
        host, _ = QFileDialog.getOpenFileName(self, 'Upload file to Pico')
        if not host:
            return
        path = posixpath.join(self.path.text(), Path(host).name)
        if any(self.tree.topLevelItem(i).text(0) == Path(host).name for i in range(self.tree.topLevelItemCount())):
            if QMessageBox.question(self, 'Replace device file?', 'Replace Pico:' + path + '?') != QMessageBox.StandardButton.Yes:
                return
        self.start('upload', path, host=host)

    def download(self):
        selected = self.selected()
        if not selected or selected[1]:
            return
        path = selected[0]
        host, _ = QFileDialog.getSaveFileName(self, 'Download from Pico', posixpath.basename(path))
        if host:
            self.start('download', path, host=host)

    def mkdir(self):
        name, ok = ask_text(self, 'New device folder', 'Folder name',
            help_title='Create a MicroPython device folder',
            help_text='Enter a folder name, such as lib, to create inside the current device directory. '
                      'For example, entering lib while viewing / creates /lib on the simulated Pico. Parent directories must already exist.\n\n'
                      'This creates a directory in MicroPython flash, not on your computer. The interpreter must be idle. '
                      'Export flash image to preserve device filesystem changes for another session. Cancel leaves the filesystem unchanged.')
        if ok and name:
            self.start('mkdir', posixpath.join(self.path.text(), name))

    def rename(self):
        selected = self.selected()
        if not selected:
            return
        path = selected[0]
        name, ok = ask_text(self, 'Rename device entry', 'New path', text=path,
            help_title='Rename or move a device file',
            help_text='Enter the new device path for the selected file or folder, such as /lib/example.py. '
                      'The prefilled path identifies the selected entry. Use an absolute path beginning with / to make the destination clear. '
                      'The destination’s parent directory must already exist.\n\n'
                      'This changes the MicroPython filesystem rather than renaming a host project source file. It requires an idle REPL and follows the interpreter’s normal rename rules. '
                      'Export flash image to preserve the changed device filesystem for another session. Cancel leaves the entry unchanged.')
        if ok:
            self.start('rename', path, destination=name)

    def delete(self):
        selected = self.selected()
        if selected and QMessageBox.question(self, 'Delete device entry?', 'Delete Pico:' + selected[0] + '?\nFolders must be empty.') == QMessageBox.StandardButton.Yes:
            self.start('delete', selected[0])

    def context_menu(self, position):
        item = self.tree.itemAt(position)
        if item:
            self.tree.setCurrentItem(item)
        menu = QMenu(self)
        for name in ('Open Python', 'Save to Pico…', 'Upload…', 'Download…', 'New folder…', 'Rename…', 'Delete…'):
            button = self.actions[name]
            action = menu.addAction(name)
            action.setEnabled(button.isEnabled())
            action.triggered.connect(button.click)
        action = menu.addAction('Refresh')
        action.setEnabled(self.refresh_button.isEnabled())
        action.triggered.connect(self.refresh)
        popup_menu(self.tree, menu, self.tree.viewport().mapToGlobal(position))
