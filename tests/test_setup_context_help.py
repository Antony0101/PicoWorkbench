"""Setup explanations are accessible without applying or running setup actions."""
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QToolButton, QWidget

from rp2040_sim.gui.assistance import CodeAssistance
from rp2040_sim.gui.help import TITLE_PROPERTY
from rp2040_sim.gui.sdk import SetupDialog


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def question(dialog, title):
    return next(button for button in dialog.findChildren(QToolButton)
                if button.property(TITLE_PROPERTY) == title)


def test_sdk_field_help_explains_cross_compiler_without_applying_settings(app, tmp_path, monkeypatch):
    monkeypatch.setattr(SetupDialog, 'check', lambda self: None)
    window = QWidget()
    window.settings = QSettings(str(tmp_path/'sdk.ini'), QSettings.IniFormat)
    window.build_thread = None
    calls = []
    window.invalidate_sdk = lambda: calls.append('apply')
    window.configure_sdk = lambda: calls.append('configure')
    dialog = SetupDialog(window)
    try:
        dialog.show()
        before = dialog.options()
        question(dialog, 'ARM GCC').click()
        app.processEvents()
        help_dialog = dialog._context_help_dialog
        assert help_dialog.isVisible() and not help_dialog.isModal()
        assert 'arm-none-eabi-gcc' in help_dialog.browser.toPlainText()
        assert 'ARM toolchain' in help_dialog.browser.toPlainText()
        assert dialog.options() == before
        assert calls == [] and window.settings.allKeys() == []
        help_dialog.close()
        dialog.activateWindow()
        dialog.timeouts['configure_timeout'].setFocus()
        app.processEvents()
        QTest.keyClick(dialog.timeouts['configure_timeout'], Qt.Key.Key_F1)
        app.processEvents()
        assert '120 seconds' in help_dialog.browser.toPlainText()
        assert '15 to 3600' in help_dialog.browser.toPlainText()
        assert calls == [] and window.settings.allKeys() == []
    finally:
        if hasattr(dialog, '_context_help_dialog'):
            dialog._context_help_dialog.close()
        dialog.close()
        window.close()
        app.processEvents()


def test_assistance_setup_help_explains_stubs_without_restarting_service(app, tmp_path, monkeypatch):
    dialogs, restarts = [], []
    monkeypatch.setattr(QDialog, 'exec', lambda dialog: dialogs.append(dialog) or QDialog.DialogCode.Rejected)
    owner = QWidget()
    assistant = SimpleNamespace(pane=owner,
        settings=QSettings(str(tmp_path/'editor.ini'), QSettings.IniFormat),
        restart=lambda: restarts.append(True))
    CodeAssistance.setup_dialog(assistant)
    dialog = dialogs[0]
    try:
        dialog.show()
        question(dialog, 'MicroPython 1.26 stubs directory').click()
        app.processEvents()
        help_dialog = dialog._context_help_dialog
        assert 'machine.pyi' in help_dialog.browser.toPlainText()
        assert 'do not add simulator hardware support' in help_dialog.browser.toPlainText()
        assert restarts == [] and assistant.settings.allKeys() == []
        help_dialog.close()
        field = next(field for field in dialog.findChildren(QLineEdit)
                     if field.accessibleName() == 'Pyright executable')
        dialog.activateWindow()
        field.setFocus()
        app.processEvents()
        QTest.keyClick(field, Qt.Key.Key_F1)
        app.processEvents()
        assert 'pyright-langserver' in help_dialog.browser.toPlainText()
        assert restarts == [] and assistant.settings.allKeys() == []
    finally:
        if hasattr(dialog, '_context_help_dialog'):
            dialog._context_help_dialog.close()
        dialog.close()
        owner.close()
        app.processEvents()
