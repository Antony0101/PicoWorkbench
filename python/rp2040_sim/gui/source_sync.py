"""Watch the active host source without changing the running firmware."""
import hashlib
from pathlib import Path

from PySide6.QtCore import QObject, QFileSystemWatcher, QTimer
from PySide6.QtWidgets import QWidget, QHBoxLayout, QLabel, QPushButton, QMessageBox

from .document import fingerprint
from .help import set_help


class SourceSync(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.path = None
        self.pending = False
        self.error = ''
        self.adopting = False
        self.banner = QWidget()
        row = QHBoxLayout(self.banner)
        self.message = QLabel(); self.message.setWordWrap(True)
        self.reload_button = QPushButton('Reload source')
        self.reload_button.clicked.connect(self.reload)
        row.addWidget(self.message, 1); row.addWidget(self.reload_button)
        self.banner.hide()
        window.editor_pane.layout().insertWidget(1, self.banner)
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(self.schedule)
        self.watcher.directoryChanged.connect(self.schedule)
        self.debounce = QTimer(self); self.debounce.setSingleShot(True)
        self.debounce.setInterval(200); self.debounce.timeout.connect(self.check)
        # Editors may replace a file or remove/recreate its parent directory.
        # Polling also restores watches lost during those operations.
        self.poll = QTimer(self); self.poll.setInterval(750)
        self.poll.timeout.connect(self.check); self.poll.start()
        window.auto_reload_source_action.setChecked(window.settings.value('source/auto_reload', True, type=bool))
        window.auto_reload_source_action.toggled.connect(self.set_auto_reload)
        help_text = ('Reload the active host source from disk. Shortcut: Ctrl+Shift+R. '
                     'Unsaved editor changes require confirmation. Automatic reload updates clean buffers; '
                     'conflicting edits show a notice. Deleted or unreadable files keep the editor contents. '
                     'Use F7 afterwards to build C or upload Python; reloading does not restart the chip.')
        for control in (self.banner, self.reload_button, window.reload_source_action):
            set_help(control, 'External source changes', help_text)
        set_help(window.auto_reload_source_action, 'Automatically reload source files', help_text)
        self.refresh()

    def set_auto_reload(self, enabled):
        self.window.settings.setValue('source/auto_reload', enabled)
        self.check()

    def schedule(self, *_):
        self.debounce.start()

    def refresh(self):
        w = self.window
        path = Path(w.source_path) if w.source_path and not w.device_source_path else None
        if path != self.path:
            self.path = path; self.pending = False; self.error = ''; self.banner.hide()
            paths = self.watcher.files() + self.watcher.directories()
            if paths: self.watcher.removePaths(paths)
        if path:
            for candidate in (path, path.parent):
                if candidate.exists() and str(candidate) not in self.watcher.files() + self.watcher.directories():
                    self.watcher.addPath(str(candidate))
        enabled = bool(path and not w.busy and w.build_thread is None and not w.files_busy)
        w.reload_source_action.setEnabled(enabled)
        self.reload_button.setEnabled(enabled and not self.error)

    def read(self):
        if self.path.stat().st_size > 1_000_000:
            raise ValueError('Source exceeds the 1 MB reload limit')
        data = self.path.read_bytes()
        if len(data) > 1_000_000:
            raise ValueError('Source exceeds the 1 MB reload limit')
        return data.decode('utf-8').replace('\r\n', '\n').replace('\r', '\n'), hashlib.sha256(data).hexdigest()

    def notice(self, text):
        changed = not self.banner.isHidden() and self.message.text() == text
        self.message.setText(text); self.banner.show()
        if not changed:
            self.window.statusBar().showMessage(text, 7000)
        self.refresh()

    def check(self):
        w = self.window
        if self.adopting or w._loading_document or w._closing:
            return
        self.refresh()
        if not self.path:
            return
        try:
            text, digest = self.read()
        except (OSError, UnicodeError, ValueError) as error:
            self.error = str(error); self.pending = True
            self.notice(f'Source file unavailable: {self.path.name}. {error}')
            return
        self.error = ''
        self.pending = text != w.source_saved
        if not self.pending:
            self.banner.hide(); return
        safe = not w.busy and w.build_thread is None and not w.files_busy
        buffer = w.editor.toPlainText()
        if safe and (text == buffer or (buffer == w.source_saved and w.auto_reload_source_action.isChecked())):
            self.adopt(text, digest)
        else:
            conflict = buffer != w.source_saved
            self.notice('Source changed on disk. ' + ('Unsaved editor changes were kept. Reload to use the disk version, or save your edits as a copy.'
                        if conflict else 'Reload to use the updated file before building or uploading.'))

    def adopt(self, text, digest):
        w = self.window
        saved_baseline = fingerprint(w.project, w.source_saved) == w.saved_document
        self.adopting = True
        try:
            cursor = w.editor.textCursor(); position = cursor.position()
            scroll = w.editor.verticalScrollBar().value()
            w.source_saved = text
            w.sdk_disk_hash = digest
            if w.editor.toPlainText() != text:
                w.editor.setPlainText(text)
                cursor = w.editor.textCursor(); cursor.setPosition(min(position, w.editor.document().characterCount() - 1))
                w.editor.setTextCursor(cursor); w.editor.verticalScrollBar().setValue(scroll)
            # Folder projects keep source on disk. Legacy embedded recovery
            # buffers still need Ctrl+S to update their JSON snapshot.
            if saved_baseline and (w.project.folder_project or w.project.source_text is None):
                w.saved_document = fingerprint(w.project, text)
            self.pending = False; self.error = ''; self.banner.hide()
            w.document_changed()
            w.statusBar().showMessage(f'Reloaded {self.path.name} from disk. F7 builds or uploads the updated source.', 5000)
        finally:
            self.adopting = False

    def reload(self):
        self.refresh()
        w = self.window
        if not self.path or w.busy or w.build_thread is not None or w.files_busy:
            return False
        try:
            text, digest = self.read()
        except (OSError, UnicodeError, ValueError) as error:
            self.error = str(error); self.pending = True
            self.notice(f'Cannot reload {self.path.name}: {error}')
            return False
        if w.editor.toPlainText() != w.source_saved and w.editor.toPlainText() != text:
            answer = QMessageBox.question(w, 'Reload source from disk?',
                'Replace the unsaved editor changes with the current disk file?',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if answer != QMessageBox.StandardButton.Yes:
                return False
        self.adopt(text, digest)
        return True

    def before_build(self):
        self.check()
        if self.pending or self.error:
            self.window.panels.reveal('editor')
            self.window.statusBar().showMessage('Resolve the source file change or reload it before building or uploading.', 5000)
            return False
        return True
