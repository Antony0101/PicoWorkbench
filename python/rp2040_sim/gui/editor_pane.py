"""Editor chrome, in-document search, and navigation of compiler/live diagnostics."""
import re
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QAction, QTextCursor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QSizePolicy, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from .editor import utf16_offsets
from .help import help_button, help_label, install_context_help, set_help


FIND_HELP = (
    'Search looks through the current editor buffer, including unsaved edits. It does not search other project files. '
    'Matches are highlighted as you type. Enter or F3 selects the next match; Shift+F3 selects the previous one. '
    'Navigation wraps around at the beginning or end of the source.\n\n'
    'Case makes the search case-sensitive: GPIO and gpio are different. Word matches a complete word; '
    'for example, count matches count but not counter. Regex interprets the search as a Python regular expression. '
    r'For example, GPIO(\d+) matches GPIO25 and captures 25. With Regex enabled, replacement PIN\1 produces PIN25.'
    '\n\nReplace changes the selected match and moves to the next one. If no match is selected, it first selects one. '
    'Replace all changes every match in the current buffer as one undoable edit. Ctrl+Z undoes that edit. '
    'Invalid expressions or replacement groups are reported below the fields without changing the source.\n\n'
    'Ctrl+F opens Find; Ctrl+H also shows replacement controls. Escape or Close returns to the editor. '
    'Closing search keeps your source edits. Rebuild or upload edited source before expecting it to affect execution.'
)

PROBLEMS_HELP = (
    'Problems lists messages about your source and lets you jump to the relevant location. '
    'The button shows the number of listed messages and opens or closes the list.\n\n'
    'Analysis messages come from the optional language server while you edit. Compiler messages come from the last build. '
    'The Severity column distinguishes errors, warnings, information and hints. The Origin column tells you which source '
    'produced a message. A clean Analysis list alone does not prove that the firmware builds or that its hardware is simulated.\n\n'
    'Click a message to visit its source location. Messages marked old build refer to an earlier source buffer. '
    'They stay listed for reference but do not annotate or navigate a newer buffer. Undoing back to the built source '
    'can make those locations current again.\n\n'
    'Read the full compiler output in Info → Build & logs. MicroPython program output and exceptions appear in '
    'Runner → Serial · UART0. Language-server setup is available through Code assistance….'
)

SOURCE_HELP = (
    'Edit the host source in another editor if you prefer. Clean files reload automatically after an external save. '
    'If this editor has unsaved changes, a notice keeps them safe. File → Reload source from disk (Ctrl+Shift+R) '
    'loads the disk version after confirmation. File → Automatically reload source files controls this behavior. '
    'Use F7 afterwards to build or upload the new code.\n\n'
    'The header shows the source filename and its language: C or MicroPython. A star (*) means the editor differs '
    'from its last source-file save. Project changes are also tracked in the main window title.\n\n'
    'Ctrl+S saves the circuit and editor source in the selected host project folder. The first folder save asks '
    'where to put them. Ctrl+Shift+S saves a separate source copy. Saving does not compile C or upload Python; '
    'use F7 for Build + Load or Run Python.\n\n'
    'A filename beginning Pico: identifies a file opened from the simulated Pico filesystem. Save to Pico in '
    'Runner → Pico files writes that device file. A host project save and a runtime flash export serve different purposes: '
    'export flash to preserve the complete simulated device filesystem.'
)

EDITOR_HELP = (
    'Edit the active C or MicroPython source here. Standard copy, paste, selection and undo apply to this editor. '
    'Switching views keeps the source buffer, cursor and undo history.\n\n'
    'Use Ctrl+F to find text, Ctrl+H to replace, and Ctrl+G to visit a line or line:column. '
    'Tab and Shift+Tab indent or unindent; Ctrl+/ toggles line comments. Choose the indentation width and optional '
    'bracket pairing in the footer. The cursor indicator uses line and column numbers starting at 1.\n\n'
    'F7 builds and loads C, or uploads and runs MicroPython. F5 opens Runner and starts execution. '
    'F9 toggles a supported C source breakpoint when matching debug information is available. '
    'F10 executes one machine instruction; it is not source-line Step Over or Python line debugging.\n\n'
    'Code assistance… configures optional local tools for completion, hover information and analysis. '
    'Basic source editing works without them.'
)

LOCATION_HELP = (
    'Enter a positive line number or line:column, with both numbers starting at 1. For example, 25 goes to line 25 '
    'and 25:8 goes to column 8 of that line. The editor moves the cursor and scrolls the location into view. '
    'This does not change the source or set a breakpoint. Cancel keeps the current cursor location. '
    'Shortcut: Ctrl+G from the editor.'
)


class FindBar(QWidget):
    def __init__(self, editor, parent=None):
        super().__init__(parent)
        self.editor = editor
        set_help(self, 'Find and replace', FIND_HELP)
        self.matches = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        row = QHBoxLayout()
        self.find_text = QLineEdit()
        self.find_text.setPlaceholderText('Find in source')
        self.find_text.setAccessibleName('Find in source')
        set_help(self.find_text, 'Search the current source',
                 'Enter text to find in the current editor buffer, including unsaved changes. Matches update as you type. '
                 'Use Enter or F3 for the next match. Case, Word and Regex change how the search is interpreted.\n\n' + FIND_HELP)
        row.addWidget(self.find_text, 1)
        self.case = QCheckBox('Case')
        self.words = QCheckBox('Word')
        self.regex = QCheckBox('Regex')
        set_help(self.case, 'Case-sensitive search',
                 'Enable this to distinguish upper- and lowercase letters. GPIO matches GPIO but not gpio. '
                 'Leave it off to find either spelling.')
        set_help(self.words, 'Whole-word search',
                 'Enable this to match a complete word. Searching count finds count but excludes counter and count_value. '
                 'Letters, digits and underscores are treated as word characters.')
        set_help(self.regex, 'Regular-expression search',
                 r'Enable Python regular expressions instead of literal text. For example, GPIO\d+ matches GPIO25. '
                 r'Parentheses capture groups: search GPIO(\d+) and replace with PIN\1 to produce PIN25. '
                 'Check the highlights before replacing. Invalid patterns are reported without changing source.')
        for control in (self.case, self.words, self.regex):
            row.addWidget(control)
            control.toggled.connect(self.refresh)
        for label, callback in [('Previous', lambda: self.navigate(-1)), ('Next', self.navigate), ('Close', self.dismiss)]:
            button = QPushButton(label)
            button.clicked.connect(lambda checked=False, fn=callback: fn())
            set_help(button, label + ' search match' if label != 'Close' else 'Close search', {
                'Previous': 'Select the previous match in this source buffer, wrapping around at the beginning. Shortcut: Shift+F3.',
                'Next': 'Select the next match in this source buffer, wrapping around at the end. Shortcuts: Enter in the search field or F3.',
                'Close': 'Hide the search and replacement controls, remove search highlights and return focus to the editor. '
                         'Source edits are kept. Shortcut: Escape in a search field.',
            }[label])
            row.addWidget(button)
        row.addWidget(help_button(self, 'Find and replace', FIND_HELP))
        layout.addLayout(row)
        self.replace_row = QWidget()
        replacement = QHBoxLayout(self.replace_row)
        replacement.setContentsMargins(0, 0, 0, 0)
        self.replace_text = QLineEdit()
        self.replace_text.setPlaceholderText('Replace with')
        self.replace_text.setAccessibleName('Replacement text')
        set_help(self.replace_text, 'Replacement text',
                 'Enter the text to insert in place of a match. Leave it empty to remove matched text. '
                 r'With Regex enabled, use capture groups such as \1 or \g<1>; with Regex off, replacement text is literal. '
                 'Changes affect the editor buffer and can be undone before saving or rebuilding.')
        replacement.addWidget(self.replace_text, 1)
        for label, callback in [('Replace', self.replace_one), ('Replace all', self.replace_all)]:
            button = QPushButton(label)
            button.clicked.connect(callback)
            set_help(button, label + ' in source',
                     ('Replace every current match in the editor buffer as one undoable edit. ' if label == 'Replace all' else
                      'Replace the currently selected match, then select the next one. If no match is selected, first select one. ') +
                     'Ctrl+Z undoes the replacement. Read-only source cannot be changed. Regex or replacement errors are shown below the fields.')
            replacement.addWidget(button)
        layout.addWidget(self.replace_row)
        self.message = QLabel()
        self.message.setAccessibleName('Search results')
        set_help(self.message, 'Search results',
                 'Shows the number of matches, the selected match position, replacement results, or an invalid search/replacement explanation. '
                 'These messages describe the current editor buffer.')
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.find_text.textChanged.connect(self.refresh)
        self.find_text.returnPressed.connect(self.navigate)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.setInterval(100)
        self.refresh_timer.timeout.connect(self.refresh)
        editor.textChanged.connect(lambda: self.refresh_timer.start() if self.isVisible() else None)
        for field in (self.find_text, self.replace_text):
            action = QAction('Close find', field)
            action.setShortcut('Escape')
            action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
            action.triggered.connect(self.dismiss)
            field.addAction(action)
        self.hide()

    def open(self, replace=False):
        self.setVisible(True)
        self.replace_row.setVisible(replace)
        selected = self.editor.textCursor().selectedText()
        if selected and '\u2029' not in selected:
            self.find_text.setText(re.escape(selected) if self.regex.isChecked() else selected)
        self.find_text.setFocus()
        self.find_text.selectAll()
        self.refresh()

    def dismiss(self):
        self.hide()
        self.editor.search_ranges = []
        self.editor.update_annotations()
        self.editor.setFocus()

    def refresh(self, *_):
        self.refresh_timer.stop()
        self.valid = True
        self.matches = []
        self.editor.search_ranges = []
        query = self.find_text.text()
        if query:
            pattern = query if self.regex.isChecked() else re.escape(query)
            if self.words.isChecked():
                pattern = r'(?<!\w)(?:' + pattern + r')(?!\w)'
            try:
                text = self.editor.toPlainText()
                self.matches = list(re.finditer(pattern, text, re.MULTILINE | (0 if self.case.isChecked() else re.IGNORECASE)))
                offsets = utf16_offsets(text)
                self.editor.search_ranges = [(offsets[m.start()], offsets[m.end()]) for m in self.matches]
                self.message.setText(f'{len(self.matches)} matches' if self.matches else 'No matches')
            except re.error as error:
                self.valid = False
                self.message.setText(f'Invalid regular expression: {error}')
        else:
            self.message.setText('Enter text to search')
        self.editor.update_annotations()

    def navigate(self, direction=1):
        self.refresh()
        ranges = self.editor.search_ranges
        if not ranges:
            return
        cursor = self.editor.textCursor()
        if direction == -1:
            candidates = [i for i, (a, b) in enumerate(ranges) if a < cursor.selectionStart()]
            index = candidates[-1] if candidates else len(ranges) - 1
        else:
            candidates = [i for i, (a, b) in enumerate(ranges) if a >= cursor.selectionEnd() and
                          not (cursor.hasSelection() and a == cursor.selectionStart())]
            index = candidates[0] if candidates else 0
            if ranges[index][0] == ranges[index][1] == cursor.position():
                index = (index + 1) % len(ranges)
        start, end = ranges[index]
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        self.editor.setTextCursor(cursor)
        self.editor.ensureCursorVisible()
        self.message.setText(f'{index + 1} of {len(ranges)} matches')

    def _replacement(self, match):
        return match.expand(self.replace_text.text()) if self.regex.isChecked() else self.replace_text.text()

    def replace_one(self):
        if self.editor.isReadOnly():
            return
        self.refresh()
        cursor = self.editor.textCursor()
        for index, (start, end) in enumerate(self.editor.search_ranges):
            if (start, end) == (cursor.selectionStart(), cursor.selectionEnd()):
                try:
                    replacement = self._replacement(self.matches[index])
                except (re.error, IndexError) as error:
                    self.message.setText(f'Invalid replacement: {error}')
                    return
                cursor.insertText(replacement)
                self.editor.setTextCursor(cursor)
                break
        self.navigate()

    def replace_all(self):
        if self.editor.isReadOnly():
            return
        self.refresh()
        if not self.valid:
            return
        try:
            edits = [(a, b - a, self._replacement(match)) for (a, b), match in zip(self.editor.search_ranges, self.matches)]
        except (re.error, IndexError) as error:
            self.message.setText(f'Invalid replacement: {error}')
            return
        self.editor.edit_offsets(edits)
        self.refresh()
        self.message.setText(f'Replaced {len(edits)} matches')


class EditorPane(QWidget):
    setup_requested = Signal()
    diagnostic_activated = Signal(object)

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        set_help(self, 'Code editor', EDITOR_HELP)
        set_help(editor, 'Code editor', EDITOR_HELP)
        self.live_diagnostics = []
        self.build_diagnostics = []
        self.filename = 'firmware.c'
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header = header = QHBoxLayout()
        self.title = QLabel('firmware.c · C')
        self.title.setMinimumWidth(0)
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title.setAccessibleName('Source filename and language')
        set_help(self.title, 'Source file and unsaved changes', SOURCE_HELP)
        header.addWidget(self.title, 1)
        self.problems_button = QPushButton('Problems · 0')
        self.problems_button.setCheckable(True)
        self.problems_button.toggled.connect(lambda checked: self.problems.setVisible(checked))
        set_help(self.problems_button, 'Source problems', PROBLEMS_HELP)
        header.addWidget(self.problems_button)
        header.addWidget(help_button(self, 'Source problems', PROBLEMS_HELP))
        setup = QPushButton('Code assistance…')
        set_help(setup, 'Code assistance setup',
                 'Configure optional local language-server tools: clangd for C, or Pyright with MicroPython stubs for Python. '
                 'They provide completion, hover information, definition navigation and live Analysis messages. '
                 'The dialog reports missing tools and lets you choose their paths. Basic editing works without these tools.')
        setup.clicked.connect(self.setup_requested.emit)
        header.addWidget(setup)
        layout.addLayout(header)
        self.find_bar = FindBar(editor, self)
        layout.addWidget(self.find_bar)
        layout.addWidget(editor, 1)
        self.problems = QTreeWidget()
        self.problems.setColumnCount(4)
        self.problems.setHeaderLabels(['Severity', 'Origin', 'Location', 'Message'])
        self.problems.setRootIsDecorated(False)
        self.problems.setAccessibleName('Source problems')
        set_help(self.problems, 'Source problems', PROBLEMS_HELP)
        self.problems.setMinimumHeight(60)
        self.problems.setMaximumHeight(160)
        self.problems.itemActivated.connect(lambda item, column: self.diagnostic_activated.emit(item.data(0, Qt.ItemDataRole.UserRole)))
        self.problems.itemClicked.connect(lambda item, column: self.diagnostic_activated.emit(item.data(0, Qt.ItemDataRole.UserRole)))
        layout.addWidget(self.problems)
        self.problems.hide()
        footer = QHBoxLayout()
        self.cursor_label = QLabel()
        set_help(self.cursor_label, 'Cursor position',
                 'Ln is the current line and Col is the current column, both starting at 1. '
                 'Press Ctrl+G to enter a line or line:column, for example 25 or 25:8. This moves the cursor without changing source.')
        footer.addWidget(self.cursor_label)
        self.indentation = QComboBox()
        self.indentation.setAccessibleName('Indentation width in spaces')
        set_help(self.indentation, 'Indentation width',
                 'Choose 2, 4 or 8 spaces for indentation. Tab inserts spaces to the next indentation stop, '
                 'and Tab/Shift+Tab can indent or unindent selected lines. Automatic indentation after Enter uses this width. '
                 'Changing the setting does not reformat existing source. The preference is remembered for later sessions.')
        for width in (2, 4, 8):
            self.indentation.addItem(f'{width} spaces', width)
        self.indentation.setCurrentIndex(1)
        self.indentation.currentIndexChanged.connect(self.set_indentation)
        footer.addWidget(self.indentation)
        self.pairs = QCheckBox('Pair brackets')
        set_help(self.pairs, 'Automatic bracket and quote pairs',
                 'When enabled, typing an opening bracket or quote in code inserts its matching closer when appropriate. '
                 'A selected passage can be wrapped in the pair. Typing an existing closer advances over it, and Backspace '
                 'between an empty automatic pair removes both characters. Pair insertion is avoided inside comments and strings. '
                 'Turn this off to type both characters yourself. This preference is remembered.')
        self.pairs.setChecked(True)
        self.pairs.toggled.connect(lambda value: setattr(editor, 'auto_pairs', value))
        footer.addWidget(self.pairs)
        self.service_status = QLabel('Code assistance: not configured')
        self.service_status.setMinimumWidth(0)
        self.service_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.service_status.setAccessibleName('Code assistance status')
        set_help(self.service_status, 'Code assistance status',
                 'Reports the current language server, setup or connection state. Ready means the editing service is available; '
                 'it does not mean the current firmware builds or runs. Missing-tool and preparation errors can be investigated '
                 'through Code assistance…. Compiler results are separate from live language-server Analysis messages.')
        footer.addWidget(self.service_status, 1)
        layout.addLayout(footer)
        editor.cursorPositionChanged.connect(self.update_cursor)
        editor.escape_requested.connect(self.find_bar.dismiss)
        self.update_cursor()
        self.actions = list(editor.editor_actions)
        action_help = {
            'Indent selection': 'Indent the selected lines by the number of spaces chosen in the footer. With no selection, '
                                'Tab inserts spaces up to the next indentation stop. Ctrl+Z undoes the edit.',
            'Unindent selection': 'Remove one indentation level from the selected lines. The footer controls the width. '
                                  'Shortcut: Shift+Tab. Ctrl+Z undoes the edit.',
            'Toggle line comment': 'Add or remove the current language’s line comment marker on the current line or '
                                   'selected lines. Shortcut: Ctrl+/. This is one undoable editor change.',
            'Complete code': 'Request completion suggestions at the cursor from the optional local language server. '
                             'Use the arrows to choose a suggestion, Enter or Tab to accept it, and Escape to dismiss. '
                             'Configure the server with Code assistance…. Shortcut: Ctrl+Space.',
            'Go to definition': 'Ask the optional local language server for the definition of the symbol at the cursor. '
                                'Source in the active file is visited in place; external definitions can open in a read-only '
                                'preview. Configure the server with Code assistance…. Shortcut: F12.',
        }
        for action in self.actions:
            if action.text() in action_help:
                set_help(action, action.text(), action_help[action.text()])
        for title, shortcut, callback in [
            ('Find in source', 'Ctrl+F', lambda: self.find_bar.open()),
            ('Replace in source', 'Ctrl+H', lambda: self.find_bar.open(True)),
            ('Go to line / column', 'Ctrl+G', self.go_to),
            ('Find next', 'F3', self.find_bar.navigate),
            ('Find previous', 'Shift+F3', lambda: self.find_bar.navigate(-1)),
        ]:
            action = QAction(title, self)
            action.setShortcut(shortcut)
            action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            action.triggered.connect(lambda checked=False, fn=callback: fn())
            set_help(action, title, FIND_HELP if title.startswith(('Find', 'Replace')) else LOCATION_HELP)
            self.addAction(action)
            self.actions.append(action)

    def set_indentation(self, *_):
        self.editor.indent_width = self.indentation.currentData() or 4
        self.editor.update_margins()

    def update_cursor(self):
        cursor = self.editor.textCursor()
        self.cursor_label.setText(f'Ln {cursor.blockNumber() + 1}, Col {cursor.positionInBlock() + 1}')

    def update_document(self, path, language, modified):
        self.filename = str(path or ('main.py' if language == 'python' else 'firmware.c'))
        title = (self.filename if self.filename.startswith('Pico:') else Path(self.filename).name) + (' *' if modified else '') + (' · MicroPython' if language == 'python' else ' · C')
        self.title.setText(title)
        self.title.setToolTip(self.filename + ('\nSource differs from its last source-file save. Ctrl+S saves all project files; '
                                             'Save to Pico writes a device file.' if modified and self.filename.startswith('Pico:') else
                                             '\nSource differs from its last source-file save. Ctrl+S saves the circuit and source; '
                                             'Ctrl+Shift+S saves a source copy.' if modified else '') +
                              '\n\nPress F1 for source-file help.')
        self.editor.set_language(language)

    def go_to(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('Go to source location')
        layout = QVBoxLayout(dialog)
        field = QLineEdit()
        field.setAccessibleName('Source line or line and column')
        field.setPlaceholderText('For example, 25 or 25:8')
        set_help(field, 'Go to source location', LOCATION_HELP)
        form = QFormLayout()
        form.addRow(help_label('Line or line:column', LOCATION_HELP, dialog), field)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        field.returnPressed.connect(dialog.accept)
        layout.addWidget(buttons)
        install_context_help(dialog, 'Go to source location', LOCATION_HELP)
        field.setFocus()
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        text = field.text()
        dialog.deleteLater()
        if accepted:
            match = re.fullmatch(r'\s*([1-9]\d*)(?::([1-9]\d*))?\s*', text)
            if match:
                self.editor.go_to_line(int(match[1]), int(match[2] or 1))
            else:
                self.service_status.setText('Enter a positive line or line:column')

    def set_diagnostics(self, origin, diagnostics):
        if origin == 'Compiler':
            self.build_diagnostics = diagnostics
        else:
            self.live_diagnostics = diagnostics
        self.problems.clear()
        combined = self.build_diagnostics + self.live_diagnostics
        self.editor.diagnostics = [d for d in combined if not d.get('external') and not d.get('stale')]
        for diagnostic in combined:
            start = diagnostic.get('range', {}).get('start', {})
            location = f"{diagnostic.get('display_file', Path(diagnostic.get('file', self.filename)).name)}:{start.get('line', 0) + 1}:{start.get('character', 0) + 1}"
            item = QTreeWidgetItem([{1:'Error', 2:'Warning', 3:'Info', 4:'Hint'}.get(diagnostic.get('severity'), 'Info'),
                diagnostic.get('origin', origin) + (' · old build' if diagnostic.get('stale') else ''),
                location, diagnostic.get('message', '')])
            item.setData(0, Qt.ItemDataRole.UserRole, diagnostic)
            item.setToolTip(3, diagnostic.get('message', ''))
            item.setToolTip(2, diagnostic.get('file', self.filename))
            self.problems.addTopLevelItem(item)
        for column in (0, 1, 2):
            self.problems.resizeColumnToContents(column)
        self.problems_button.setText(f'Problems · {len(combined)}')
        self.editor.update_annotations()
