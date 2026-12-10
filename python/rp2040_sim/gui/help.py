"""Contextual help that explains controls without activating them."""
from html import escape
from weakref import ref

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QHBoxLayout,
                              QLabel, QLineEdit, QFormLayout, QTextBrowser, QToolButton,
                              QVBoxLayout, QWidget)


TITLE_PROPERTY = 'contextHelpTitle'
TEXT_PROPERTY = 'contextHelpText'


def _html(title, text):
    paragraphs = ''.join('<p>' + escape(part).replace('\n', '<br>') + '</p>'
                         for part in text.strip().split('\n\n'))
    return ('<html><head><style>body { line-height: 1.5; } '
            'h2 { color: #73dfbc; font-weight: 600; }</style></head><body><h2>' +
            escape(title) + '</h2>' + paragraphs + '</body></html>')


def set_help(target, title, text):
    """Attach the same explanation to hover, What's This and F1 help."""
    target.setProperty(TITLE_PROPERTY, title)
    target.setProperty(TEXT_PROPERTY, text)
    target.setWhatsThis(_html(title, text))
    summary = ' '.join(text.strip().split('\n\n')[0].split())
    if len(summary) > 220:
        summary = summary[:217].rsplit(' ', 1)[0] + '…'
    target.setToolTip(summary + '\n\nPress F1 for more help.')
    if isinstance(target, QWidget):
        target.setAccessibleDescription(text)
        if target.property('contextHelpButton'):
            target.setAccessibleName('Help: ' + title)
    return target


class HelpDialog(QDialog):
    """One reusable, nonmodal reader per application or setup window."""
    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('contextHelpDialog')
        self.setModal(False)
        self.return_focus = None
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.resize(570, 440)
        layout = QVBoxLayout(self)
        self.browser = QTextBrowser()
        self.browser.setObjectName('contextHelpText')
        self.browser.setAccessibleName('Help explanation')
        self.browser.setOpenExternalLinks(False)
        layout.addWidget(self.browser, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        layout.addWidget(buttons)

    def set_topic(self, title, text):
        self.setWindowTitle('Help · ' + title)
        self.browser.setHtml(_html(title, text))
        self.browser.moveCursor(self.browser.textCursor().MoveOperation.Start)
        self.setAccessibleName('Help: ' + title)

    def done(self, result):
        restore = self.return_focus if self.isActiveWindow() else None
        super().done(result)
        if restore is not None:
            QTimer.singleShot(0, lambda: _restore_focus(restore))


def _restore_focus(reference):
    widget = reference()
    try:
        if widget is not None and widget.isVisible():
            owner = QWidget.window(widget)
            owner.activateWindow()
            widget.setFocus(Qt.FocusReason.OtherFocusReason)
    except RuntimeError:
        # Its panel or setup window may have been closed while help was open.
        pass


def show_help(parent, title, text):
    focused = QApplication.focusWidget()
    owner = QWidget.window(parent)
    dialog = getattr(owner, '_context_help_dialog', None)
    if dialog is None:
        dialog = HelpDialog(owner)
        owner._context_help_dialog = dialog
    if focused is not None and QWidget.window(focused) is not dialog:
        dialog.return_focus = ref(focused)
    dialog.set_topic(title, text)
    dialog.show()
    # This is a separate window: the user can return to the app while reading.
    dialog.raise_()
    dialog.activateWindow()
    return dialog


class HelpButton(QToolButton):
    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # Enter on ? must open help, not submit the surrounding form.
            self.click()
            event.accept()
        else:
            super().keyPressEvent(event)


def help_button(parent, title, text):
    button = HelpButton(parent)
    button.setObjectName('contextHelpButton')
    button.setProperty('contextHelpButton', True)
    button.setText('?')
    button.setFixedSize(24, 24)
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    button.setAccessibleName('Help: ' + title)
    button.setStyleSheet(
        'QToolButton { padding: 0; border: 1px solid #486572; border-radius: 12px; '
        'color: #a5c3ce; background: transparent; font-weight: bold; } '
        'QToolButton:hover { color: #73dfbc; border-color: #73dfbc; background: #20333f; } '
        'QToolButton:focus { border: 2px solid #73dfbc; }')
    set_help(button, title, text)
    button.clicked.connect(lambda: show_help(button, button.property(TITLE_PROPERTY), button.property(TEXT_PROPERTY)))
    return button


def add_help(layout, title, text, parent=None):
    button = help_button(parent or layout.parentWidget(), title, text)
    layout.addWidget(button)
    return button


def help_label(title, text, parent=None):
    container = QWidget(parent)
    layout = QHBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(6)
    label = QLabel(title)
    layout.addWidget(label)
    layout.addWidget(help_button(container, title, text))
    layout.addStretch()
    set_help(container, title, text)
    return container


def show_focused_help(root):
    widget = QApplication.focusWidget()
    while widget is not None:
        action = widget.defaultAction() if isinstance(widget, QToolButton) else None
        for target in (widget, action):
            if target is not None and target.property(TEXT_PROPERTY):
                return show_help(widget, target.property(TITLE_PROPERTY), target.property(TEXT_PROPERTY))
        if widget is root:
            break
        widget = widget.parentWidget()
    return show_help(root, root.property(TITLE_PROPERTY), root.property(TEXT_PROPERTY))


def install_context_help(root, title, text):
    set_help(root, title, text)
    action = QAction('Help for focused control', root)
    action.setShortcut(QKeySequence('F1'))
    action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
    action.triggered.connect(lambda: show_focused_help(root))
    root.addAction(action)
    return action


def ask_text(parent, title, label, text='', *, help_title=None, help_text):
    """A text-entry form with in-place help and ordinary OK/Cancel behavior."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    form = QFormLayout()
    field = QLineEdit(text)
    field.setAccessibleName(label)
    topic = help_title or label
    set_help(field, topic, help_text)
    form.addRow(help_label(label, help_text, dialog), field)
    layout.addLayout(form)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    field.returnPressed.connect(dialog.accept)
    layout.addWidget(buttons)
    install_context_help(dialog, topic, help_text)
    field.selectAll()
    field.setFocus()
    accepted = dialog.exec() == QDialog.DialogCode.Accepted
    value = field.text()
    dialog.deleteLater()
    return value, accepted
