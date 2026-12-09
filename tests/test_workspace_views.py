"""Four workspaces keep design, source, execution and project information separate."""
from copy import deepcopy
import os
import time

import pytest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
pytest.importorskip('PySide6')
from PySide6.QtCore import QPointF, QSettings, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QGraphicsItem

from rp2040_sim.gui.app import STYLE, Window
from rp2040_sim.gui.document import fingerprint


def wait(app, condition, timeout=8):
    deadline = time.monotonic() + timeout
    while not condition():
        app.processEvents()
        time.sleep(.005)
        assert time.monotonic() < deadline


@pytest.fixture
def view(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv('RP2040_CODE_ASSIST', '0')
    window = Window(settings=QSettings(str(tmp_path/'views.ini'), QSettings.IniFormat))
    window.setStyleSheet(STYLE)
    window.resize(1280, 800)
    window.show()
    wait(app, lambda: window.state is not None and not window.busy)
    yield app, window
    window._closing = True
    window.close()
    app.processEvents()
    assert not window.thread.isRunning()


def test_view_switches_share_the_menu_row_and_route_shortcuts(view):
    app, window = view
    assert [window.workspace_tabs.tabText(i) for i in range(4)] == ['Circuit', 'Code', 'Runner', 'Info']
    assert window.workspace_tabs.parentWidget() is window.main_menu.parentWidget() is window.header
    assert window.header.height() < 60
    assert window.workspace_stack.count() == 4
    window.activateWindow()
    window.setFocus()
    app.processEvents()
    for number, name in enumerate(('Circuit', 'Code', 'Runner', 'Info'), 1):
        QTest.keyClick(window, getattr(Qt.Key, f'Key_{number}'),
                       Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        assert window.current_workspace == name
        assert window.workspace_stack.currentIndex() == number - 1


def test_circuit_view_has_only_design_and_component_details(view):
    app, window = view
    assert window.view.isVisible() and window.properties_panel.isVisible()
    assert not window.runner_view.isVisible() and not window.editor.isVisible()
    assert not window.inspector_panel.isVisible() and not window.tabs.isVisible()
    assert not window.simulation_toolbar.isVisible() and not window.execution_toolbar.isVisible()
    assert window.scene.editable
    window.component_choice.setCurrentText('led1')
    assert 'Ports: signal' in window.component_summary.text()
    assert 'pico:GP25' in window.component_summary.text()
    assert 'led1:signal' in window.component_summary.text()
    window.property_label.setText('unsaved component label')
    window.update_actions()
    assert window.property_label.text() == 'unsaved component label'
    window.apply_properties()
    assert window.project.components[0].label == 'unsaved component label'
    window.component_choice.setCurrentText('pico')
    assert 'GP0–GP29' in window.component_summary.text()
    assert not window.properties_apply.isEnabled()


def test_code_and_info_stay_separate_from_runtime_panels(view):
    app, window = view
    window.select_workspace('Code')
    app.processEvents()
    assert window.editor.isVisible() and window.code_toolbar.isVisible()
    assert not window.view.isVisible() and not window.runner_view.isVisible()
    assert not window.inspector_panel.isVisible() and not window.tabs.isVisible()
    assert not window.logs.isVisible()
    assert window.editor.height() > window.height() * .65
    window.panels.reveal('build')
    assert window.current_workspace == 'Info' and window.logs.isVisible()
    assert not window.editor.isVisible() and not window.simulation_toolbar.isVisible()
    assert not window.execution_toolbar.isVisible() and not window.runner_view.isVisible()
    window.panels.reveal('project')
    assert window.project.name in window.project_details.toPlainText()
    assert window.project_details.isReadOnly()
    window.panels.reveal('editor')
    window.output_action.trigger()
    assert window.current_workspace == 'Runner' and window.tabs.isVisible()
    assert not window.editor.isVisible()


def test_runner_locks_wiring_and_positions_even_when_paused(view):
    app, window = view
    window.select_workspace('Runner')
    app.processEvents()
    assert window.runner_view.isVisible() and window.inspector_panel.isVisible()
    assert window.simulation_toolbar.isVisible() and window.execution_toolbar.isVisible()
    assert not window.properties_panel.isVisible() and not window.editor.isVisible()
    assert not window.running and not window.scene.editable
    before = deepcopy(window.project)
    part = window.scene.parts['led1']
    assert not part.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable
    window.scene.port_clicked('pico:GP0')
    window.scene.port_clicked('pico:GP1')
    assert window.scene.pending is None
    window.move_part('led1', part.pos().x() + 40, part.pos().y())
    window.add_part(kind='led')
    part.setSelected(True)
    QTest.keyClick(window.runner_view, Qt.Key.Key_Delete)
    assert window.project == before
    menu = window.runner_view.context_menu(window.runner_view.mapFromScene(QPointF(900, 700)))
    assert not any(action.text() in ('Add component', 'Delete selected', 'Connect from this port') for action in menu.actions())
    menu.close()
    count = window.state.instructions
    window.send('step')
    wait(app, lambda: window.state.instructions > count)
    assert not part.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable
    # Runtime inputs remain usable on the locked circuit.
    window.runner_view.fit_canvas()
    button = window.scene.parts['button1']
    point = window.runner_view.mapFromScene(button.mapToScene(QPointF(60, 50)))
    events = QSignalSpy(window.scene.button)
    QTest.mousePress(window.runner_view.viewport(), Qt.MouseButton.LeftButton, pos=point)
    QTest.mouseRelease(window.runner_view.viewport(), Qt.MouseButton.LeftButton, pos=point)
    assert events.count() == 2
    assert window.project == before
    window.select_workspace('Circuit')
    assert part.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsMovable


def test_switching_views_preserves_execution_source_and_dirty_state(view):
    app, window = view
    window.run_action.trigger()
    assert window.current_workspace == 'Runner'
    wait(app, lambda: window.state.instructions > 100)
    window.send('pause')
    wait(app, lambda: not window.running)
    window.select_workspace('Code')
    window.editor.insertPlainText('// keep this edit\n')
    source, document = window.editor.toPlainText(), window.editor.document()
    state, worker = window.state, window.worker
    identity = fingerprint(window.project, source)
    for name in ('Info', 'Runner', 'Circuit', 'Code'):
        window.select_workspace(name)
        app.processEvents()
        assert window.worker is worker and window.state == state
        assert window.editor.document() is document and window.editor.toPlainText() == source
        assert window.document_dirty and fingerprint(window.project, source) == identity


def test_legacy_debug_preferences_migrate_to_runner(view):
    app, window = view
    window.settings.setValue('version', 1)
    window.settings.setValue('workspace', 'Debug')
    window.restore_preferences()
    assert window.current_workspace == 'Runner'
    assert not window.scene.editable
    window.save_preferences()
    assert window.settings.value('version', type=int) == 2
    assert window.settings.value('workspace') == 'Runner'
