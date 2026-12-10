"""Help is contextual, keyboard-accessible and independent of simulator actions."""
import os
import time

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QToolButton

from rp2040_sim.gui.app import STYLE, Window
from rp2040_sim.gui.document import fingerprint
from rp2040_sim.gui.help import TITLE_PROPERTY, TEXT_PROPERTY, ask_text
from rp2040_sim.gui.help_content import WORKSPACES


def wait(app, condition, timeout=8):
    end = time.monotonic() + timeout
    while not condition():
        app.processEvents()
        time.sleep(.005)
        assert time.monotonic() < end


@pytest.fixture
def view(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv('RP2040_CODE_ASSIST', '0')
    window = Window(settings=QSettings(str(tmp_path/'help.ini'), QSettings.IniFormat))
    window.setStyleSheet(STYLE)
    window.resize(1366, 800)
    window.show()
    wait(app, lambda: window.state is not None and not window.busy)
    yield app, window
    window._closing = True
    window.close()
    app.processEvents()
    assert not window.thread.isRunning()


def question(widget, title):
    return next(button for button in widget.findChildren(QToolButton)
                if button.property('contextHelpButton') and button.property(TITLE_PROPERTY) == title)


def test_workspace_question_tracks_view_and_reuses_one_help_reader(view):
    app, window = view
    state = window.state
    before = fingerprint(window.project, window.editor.toPlainText())
    reader = None
    for name in ('Circuit', 'Code', 'Runner', 'Info'):
        window.select_workspace(name)
        window.view_help_button.click()
        app.processEvents()
        current = window._context_help_dialog
        assert current.isVisible() and not current.isModal()
        assert current is reader or reader is None
        reader = current
        assert WORKSPACES[name][0] in current.browser.toPlainText()
        assert window.view_help_button.accessibleName() == 'Help: ' + WORKSPACES[name][0]
        assert window.state == state
        assert fingerprint(window.project, window.editor.toPlainText()) == before
        current.close()


def test_memory_field_f1_gives_address_examples_without_inspecting_or_writing(view):
    app, window = view
    window.panels.reveal('memory')
    window.activateWindow()
    window.memory_address.setFocus()
    app.processEvents()
    state, memory = window.state, window.memory_text.toPlainText()
    QTest.keyClick(window.memory_address, Qt.Key.Key_F1)
    app.processEvents()
    reader = window._context_help_dialog
    text = reader.browser.toPlainText()
    assert '0x20000000' in text and '128 bytes' in text
    assert 'side-effect-free' in text and 'decimal' in text
    assert window.memory_text.toPlainText() == memory and window.state == state
    reader.close()
    wait(app, window.memory_address.hasFocus)


def test_toolbar_f1_explains_run_without_triggering_it(view):
    app, window = view
    window.select_workspace('Runner')
    run = window.simulation_toolbar.widgetForAction(window.run_action)
    triggered = QSignalSpy(window.run_action.triggered)
    window.activateWindow()
    run.setFocus()
    app.processEvents()
    state = window.state
    QTest.keyClick(run, Qt.Key.Key_F1)
    app.processEvents()
    assert 'Run or resume firmware' in window._context_help_dialog.browser.toPlainText()
    assert triggered.count() == 0 and not window.running and window.state == state


def test_component_type_help_explains_selected_device_without_adding_it(view):
    app, window = view
    before = fingerprint(window.project, window.editor.toPlainText())
    window.part_kind.setCurrentIndex(window.part_kind.findData('ssd1306'))
    window.component_help_button.click()
    app.processEvents()
    text = window._context_help_dialog.browser.toPlainText()
    assert '128×64' in text and '0x3C' in text and 'sda' in text
    assert fingerprint(window.project, window.editor.toPlainText()) == before
    window._context_help_dialog.close()
    window.part_kind.setCurrentIndex(window.part_kind.findData('button'))
    window.component_help_button.click()
    assert 'GP14' in window._context_help_dialog.browser.toPlainText()
    assert fingerprint(window.project, window.editor.toPlainText()) == before


def test_i2c_form_help_distinguishes_device_address_from_cpu_memory(view):
    app, window = view
    window.add_part(kind='ssd1306')
    component = window.project.components[-1]
    window.component_choice.setCurrentText(component.id)
    label = window.property_form.labelForField(window.property_address)
    assert label.isVisible()
    before = fingerprint(window.project, window.editor.toPlainText())
    question(label, 'I²C address').click()
    app.processEvents()
    text = window._context_help_dialog.browser.toPlainText()
    assert 'bus device address' in text and 'CPU memory address' in text
    assert '0x3C' in text and '0x3D' in text
    assert component.address == 0x3c and window.circuit_pending
    assert fingerprint(window.project, window.editor.toPlainText()) == before


def test_help_remains_available_when_a_related_setting_is_disabled(view):
    app, window = view
    window.select_workspace('Runner')
    window.advanced_action.setChecked(True)
    window.clock_spin.setEnabled(False)
    before = window.state
    question(window.execution_toolbar, 'Advanced execution controls').click()
    app.processEvents()
    text = window._context_help_dialog.browser.toPlainText()
    assert '1,000 to 133,000,000 Hz' in text
    assert 'restarts the chip' in text
    assert not window.clock_spin.isEnabled() and window.state == before


def test_inspector_help_tracks_selected_panel_and_context_menu(view):
    app, window = view
    window.panels.reveal('memory')
    window.panels.inspector_help_button.click()
    app.processEvents()
    assert 'side-effect-free debug peeks' in window._context_help_dialog.browser.toPlainText()
    window._context_help_dialog.close()
    window.panels.reveal('cores')
    window.panels.inspector_help_button.click()
    app.processEvents()
    assert 'core 1' in window._context_help_dialog.browser.toPlainText().lower()
    window._context_help_dialog.close()
    window.panels.show_panel_help('build')
    assert 'compiler' in window._context_help_dialog.browser.toPlainText()


def test_f1_in_detached_panel_keeps_help_with_its_owning_window(view):
    app, window = view
    window.panels.detach('memory')
    host = window.panels.panels['memory'].host
    host.activateWindow()
    window.memory_address.setFocus()
    app.processEvents()
    before = window.state
    QTest.keyClick(window.memory_address, Qt.Key.Key_F1)
    app.processEvents()
    reader = host._context_help_dialog
    assert reader.isVisible() and '0x20000000' in reader.browser.toPlainText()
    assert reader.parentWidget() is host and window.state == before
    reader.close()
    window.panels.dock('memory')
    app.processEvents()
    assert window.panels.panels['memory'].host is None


def test_saving_help_explains_separate_source_and_runtime_artifacts(view):
    _, window = view
    action = next(action for action in window.session_actions if action.text() == 'Save all project files')
    explanation = action.property(TEXT_PROPERTY)
    assert 'main.c' in explanation and 'circuit.json' in explanation
    assert 'last available build' in explanation and 'Export flash image' in explanation
    assert action.whatsThis() and 'F1' in action.toolTip()


def test_opening_help_does_not_pause_a_running_program(view):
    app, window = view
    window.run_action.trigger()
    wait(app, lambda: window.state.instructions > 100)
    window.view_help_button.click()
    instructions = window.state.instructions
    wait(app, lambda: window.state.instructions > instructions)
    assert window.running and window._context_help_dialog.isVisible()
    window._context_help_dialog.close()
    window.send('pause')
    wait(app, lambda: not window.running)


@pytest.mark.parametrize('text,key,line,column', [
    ('4:3', Qt.Key.Key_Return, 3, 2),
    ('4:3', Qt.Key.Key_Escape, 0, 0),
    ('0', Qt.Key.Key_Return, 0, 0),
])
def test_go_to_form_preserves_enter_cancel_and_invalid_input(view, text, key, line, column):
    app, window = view
    window.select_workspace('Code')
    window.editor.go_to_line(1, 1)
    errors = []

    def complete_form():
        dialog = app.activeModalWidget()
        try:
            assert isinstance(dialog, QDialog)
            field = next(field for field in dialog.findChildren(QLineEdit)
                         if field.accessibleName() == 'Source line or line and column')
            assert question(dialog, 'Line or line:column').property(TEXT_PROPERTY)
            field.setText(text)
            QTest.keyClick(field, key)
        except Exception as error:
            errors.append(error)
            if dialog is not None:
                dialog.reject()

    QTimer.singleShot(0, complete_form)
    window.editor_pane.go_to()
    assert not errors
    cursor = window.editor.textCursor()
    assert cursor.blockNumber() == line and cursor.positionInBlock() == column
    if text == '0':
        assert 'positive line' in window.editor_pane.service_status.text()


@pytest.mark.parametrize('accept', [False, True])
def test_text_form_question_enter_opens_help_without_submitting(view, accept):
    app, window = view
    errors = []

    def complete_form():
        dialog = app.activeModalWidget()
        try:
            field = dialog.findChild(QLineEdit)
            field.setText('/lib/example.py')
            accepted = QSignalSpy(dialog.accepted)
            button = question(dialog, 'Device path')
            button.setFocus()
            QTest.keyClick(button, Qt.Key.Key_Return)
            app.processEvents()
            assert dialog.isVisible() and accepted.count() == 0
            assert dialog._context_help_dialog.isVisible()
            assert 'inside the simulated Pico' in dialog._context_help_dialog.browser.toPlainText()
            dialog._context_help_dialog.close()
            field.setFocus()
            QTest.keyClick(field, Qt.Key.Key_Return if accept else Qt.Key.Key_Escape)
        except Exception as error:
            errors.append(error)
            if dialog is not None:
                dialog.reject()

    QTimer.singleShot(0, complete_form)
    value, ok = ask_text(window, 'Save to Pico', 'Device path', '/main.py',
                         help_text='Choose a path inside the simulated Pico.\n\nThis does not save a host file.')
    assert not errors
    assert value == '/lib/example.py' and ok is accept


def test_component_edit_form_provides_help_before_committing(view):
    app, window = view
    errors = []
    before = window.state

    def complete_form():
        dialog = app.activeModalWidget()
        try:
            question(dialog, 'Label').click()
            assert window.project.components[0].label == 'External LED'
            assert '256 characters' in dialog._context_help_dialog.browser.toPlainText()
            dialog._context_help_dialog.close()
            field = dialog.findChild(QLineEdit)
            field.setText('Status LED')
            QTest.keyClick(field, Qt.Key.Key_Return)
        except Exception as error:
            errors.append(error)
            if dialog is not None:
                dialog.reject()

    QTimer.singleShot(0, complete_form)
    window.edit_part('led1')
    assert not errors
    assert window.project.components[0].label == 'Status LED'
    assert window.state == before
