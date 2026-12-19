from copy import deepcopy
from pathlib import Path
import os
import re
import sys

from PySide6.QtCore import QObject, QThread, QTimer, Qt, Signal, Slot, QSize
from PySide6.QtGui import QAction, QColor, QFont, QPainter, QIcon
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QHBoxLayout, QHeaderView,
    QLabel, QLineEdit, QMainWindow, QPlainTextEdit, QPushButton, QSplitter,
    QTabWidget, QTableWidget, QTableWidgetItem, QToolBar, QVBoxLayout, QWidget, QSlider, QSpinBox,
    QScrollArea, QCheckBox, QListWidget, QTabBar, QSizePolicy, QMenuBar, QMenu, QStackedWidget, QToolButton,
)

from .. import demo
from ..check_files import CheckStore
from ..build import FirmwareBuild, ROOT, SdkFirmwareBuild
from ..project import Project
from ..symbols import Symbols
from ..engine import Stop
from .canvas import CircuitScene, CircuitView, PART_NAMES
from .waveform import Waveform
from .worker import Worker
from .pio import PioInspector
from .dma import DmaInspector
from .cores import CoresInspector
from .menus import install_table_menu, popup_menu, text_menu
from .editor import SourceEditor
from .editor_pane import EditorPane
from .document import CircuitHistory, fingerprint
from .workspace import Workspace
from .workflow import Workflow
from .sdk import SdkWorkflow
from .help import add_help, help_button, help_label, install_context_help, set_help
from .help_content import COMPONENTS, CONTROLS, WORKSPACES

STYLE = """
QMainWindow, QWidget { background: #111d26; color: #d6e4ec; font-size: 12px; }
QMenuBar, QMenu, QToolBar { background: #182a35; border: 0; padding: 5px; }
QMenu::item:selected { background: #2c5261; }
QMenu::item:disabled { color: #607685; }
QToolBar { spacing: 8px; border-bottom: 1px solid #2b414f; }
QToolButton, QPushButton { background: #223c49; border: 1px solid #355361; border-radius: 5px; padding: 7px 12px; }
QToolButton:hover, QPushButton:hover { background: #315867; }
QToolButton:disabled, QPushButton:disabled { color: #607685; background: #192c36; }
QPushButton:focus, QToolButton:focus, QComboBox:focus, QLineEdit:focus { border: 2px solid #84d8ae; }
QLineEdit, QComboBox, QSpinBox { background: #142630; border: 1px solid #355361; border-radius: 4px; padding: 5px; }
QPlainTextEdit, QTableWidget { background: #101d25; border: 0; selection-background-color: #275061; }
QHeaderView::section { background: #1d3440; color: #93adbd; border: 0; padding: 5px; }
QTabWidget::pane { border: 1px solid #2a414e; }
QTabBar::tab { background: #182b36; color: #8ca8b9; padding: 9px 17px; }
QTabBar::tab:selected { color: #68e0b7; background: #203b45; border-bottom: 2px solid #68e0b7; }
QTabBar#workspaceTabs { background: transparent; }
QTabBar#workspaceTabs::tab { background: transparent; padding: 10px 19px; border: 0; border-bottom: 2px solid transparent; }
QTabBar#workspaceTabs::tab:hover { background: #20333f; color: #d6e4ec; }
QTabBar#workspaceTabs::tab:selected { background: #20333f; border-bottom: 2px solid #68e0b7; }
QTabBar#workspaceTabs:focus { border: 1px solid #84d8ae; }
QWidget#appHeader { background: #182a35; border-bottom: 1px solid #2b414f; }
QWidget#appHeader QMenuBar { padding: 0; }
QWidget#appHeader QMenuBar::item { padding: 8px 9px; }
QWidget#appHeader QMenuBar::item:selected { background: #2c5261; }
QLabel#sectionTitle { color: #73dfbc; font-size: 11px; font-weight: 600; padding: 6px 0; }
QSplitter::handle { background: #29414e; height: 4px; width: 4px; }
QStatusBar { background: #182c36; color: #91acbb; }
QScrollBar:vertical { background: #182b35; width: 10px; }
QScrollBar::handle:vertical { background: #3c5968; min-height: 20px; }
QScrollBar:horizontal { background: #182b35; height: 10px; }
QScrollBar::handle:horizontal { background: #3c5968; min-width: 20px; }
"""


class ElidedLabel(QLabel):
    """Keep status text on one line without forcing a wider main window."""
    def minimumSizeHint(self):
        return QSize(0, self.fontMetrics().height() + 8)

    def sizeHint(self):
        return QSize(min(480, super().sizeHint().width()), self.fontMetrics().height() + 8)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().windowText().color())
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.contentsRect().width())
        painter.drawText(self.contentsRect(), self.alignment(), text)


class BuildTask(QObject):
    done = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, text, source, output, linker, startup="direct", options=None, target=None):
        super().__init__()
        self.text, self.source, self.output, self.linker = text, source, output, linker
        self.job = None
        self.startup = startup
        self.canceled = False
        self.options = options or {}
        from ..targets import resolve_target
        self.target = resolve_target(target)

    def cancel(self):
        self.canceled = True
        if self.job:
            self.job.cancel()

    @Slot()
    def run(self):
        try:
            if self.canceled:
                return
            self.source.parent.mkdir(parents=True, exist_ok=True)
            self.source.write_text(self.text)
            builder = SdkFirmwareBuild if self.startup in ("sdk", "rom") else FirmwareBuild
            extra = {}
            if self.startup in ('sdk', 'rom'):
                from ..images import rom_sha256
                extra = {'startup': self.startup, 'rom_sha256': rom_sha256(self.target) if self.startup == 'rom' else ''}
            self.job = builder(self.source, self.output, self.linker, options=self.options, target=self.target, **extra)
            if self.canceled:
                self.job.cancel()
                return
            log = self.job.finish()
            if not self.canceled:
                self.done.emit((self.output, log, self.startup))
        except Exception as error:
            if not self.canceled:
                self.failed.emit(str(error))
        finally:
            self.finished.emit()


class Window(SdkWorkflow, Workflow, Workspace, QMainWindow):
    dispatch = Signal(object)

    def __init__(self, project_path=None, *, settings=None):
        super().__init__()
        self.setWindowTitle("RP2040 Lab")
        self.resize(1280, 760)
        self.settings = settings
        self.project = Project.open_location(project_path) if project_path else Project.demo()
        self.checks = CheckStore(self.project)
        self.running = False
        self.execution_mode = 'normal'
        self.playback_speed = 1.0
        self.state = None
        self.symbols = None
        self.breakpoints = set()
        self.build_thread = None
        self.build_task = None
        self.history = CircuitHistory()
        self.callbacks = {}
        self.request_number = 0
        self.busy = False
        self.saved_document = None
        self.applied = fingerprint(self.project, circuit=True) if not project_path else None
        self.loaded_source = None
        self.loaded_name = ''
        self.flash_dirty = False
        self.discard_flash = False
        self._loading_document = True
        self._after_load_run = False
        self._closing = False
        self.source_path = self.project.resolve(self.project.source).resolve() if self.project.source else None
        self.device_source_path = None
        self.device_source_saved = None
        self.files_busy = False
        self._display_frames = {}
        self._memory_watch_key = None
        self.session_actions = []
        self._make_ui()
        if self.project.builtin == "pio_blink":
            self.inspector.setCurrentWidget(self.pio_inspector)
        elif self.project.builtin == "dma_pio":
            self.inspector.setCurrentWidget(self.dma_inspector)
        elif self.project.builtin == "multicore":
            self.inspector.setCurrentWidget(self.cores_inspector)
        initial = self.project.source_text
        if self.project.folder_project and self.source_path:
            initial = self.source_path.read_text()
        if initial is None:
            initial = self.source_path.read_text() if self.source_path and self.source_path.is_file() else '' if self.project.sdk_project else self.project.source_text if self.project.source_text is not None else demo.source(self.project.builtin, target=self.project.target) if self.project.builtin else ''
        self.editor.setPlainText(initial)
        self.source_saved = self.source_path.read_text() if self.source_path and self.source_path.is_file() else self.editor.toPlainText()
        self.saved_document = (None if project_path and not self.project.path.exists() else
                               fingerprint(self.project, self.editor.toPlainText()))
        self._loading_document = False
        self.setup_workspace()
        self.setup_sdk()
        from .source_sync import SourceSync
        self.source_sync = SourceSync(self)
        self.thread = QThread(self)
        self.worker = Worker()
        self.worker.moveToThread(self.thread)
        self.dispatch.connect(self.worker.command, Qt.ConnectionType.QueuedConnection)
        self.thread.started.connect(self.worker.initialize)
        self.worker.updated.connect(self.update_state)
        self.worker.failed.connect(self.error)
        self.worker.acknowledged.connect(self.command_completed)
        self.worker.memory.connect(self.show_memory)
        self.worker.file_result.connect(self.file_completed)
        self.worker.sd_result.connect(self.dashboard.sd_completed)
        self.worker.verification_result.connect(self.dashboard.verification_completed)
        self.worker.finished.connect(self.thread.quit, Qt.ConnectionType.DirectConnection)
        self.thread.finished.connect(self.worker.deleteLater)
        self.thread.start()
        self.memory_refresh_timer = QTimer(self)
        self.memory_refresh_timer.setInterval(100)
        self.memory_refresh_timer.timeout.connect(self.refresh_memory_watch)
        self.memory_refresh_timer.start()
        if self.plotter.uart.currentIndex():
            self.send('plot_port', port=self.plotter.uart.currentIndex())
        if project_path:
            self.request('project', lambda ok: None, project=deepcopy(self.project), source=self.editor.toPlainText())
        self._read_symbols(self.project.resolve(self.project.firmware) if self.project.firmware else None)
        self.document_changed()

    def action(self, title, callback, shortcut=None):
        action = QAction(title, self)
        if shortcut:
            action.setShortcut(shortcut)
        action.triggered.connect(callback)
        self.session_actions.append(action)
        return action

    def _make_ui(self):
        self.header = QWidget()
        self.header.setObjectName('appHeader')
        header_layout = QHBoxLayout(self.header)
        header_layout.setContentsMargins(14, 0, 6, 0)
        header_layout.setSpacing(16)
        self.brand = QLabel('RP2040 LAB')
        self.brand.setStyleSheet('color: #73dfbc; font-size: 13px; font-weight: 700;')
        header_layout.addWidget(self.brand)
        self.main_menu = QMenuBar()
        self.main_menu.setNativeMenuBar(False)
        header_layout.addWidget(self.main_menu)
        header_layout.addStretch(1)
        self.setMenuWidget(self.header)
        file_menu = self.main_menu.addMenu("File")
        file_menu.addAction(self.action('New project with board…', self.new_board_project, 'Ctrl+Shift+N'))
        file_menu.addAction(self.action('Project board…', self.change_board))
        file_menu.addAction(self.action('Open Pico SDK project…', self.open_sdk_project))
        file_menu.addAction(self.action('Save source', lambda: self.save_sdk_source() if self.project.sdk_project else self.save_source()))
        self.reload_source_action = self.action('Reload source from disk', self.reload_source, 'Ctrl+Shift+R')
        file_menu.addAction(self.reload_source_action)
        self.auto_reload_source_action = self.action('Automatically reload source files', lambda: None)
        self.auto_reload_source_action.setCheckable(True)
        file_menu.addAction(self.auto_reload_source_action)
        file_menu.addAction(self.action('Official Pico SDK examples…', self.official_sdk_examples))
        examples_menu = None
        for title, callback, shortcut in [
            ("New project / examples…", self.choose_example, "Ctrl+N"),
            ("New demo project", self.new_project, None),
            ("New peripheral workbench", self.new_workbench, None),
            ("New PIO blink demo", self.new_pio_blink, None),
            ("New DMA to PIO demo", self.new_dma_pio, None),
            ("New two-core demo", self.new_multicore, None),
            ("New Pico SDK blink", lambda: self.new_sdk("sdk_blink"), None),
            ("New Pico SDK UART", lambda: self.new_sdk("sdk_uart"), None),
            ("New ROM boot blink", self.new_rom, None),
            ("New ROM flash test", lambda: self.new_rom(True), None),
            ("New MicroPython project", lambda: self.new_micropython(), None),
            ("New Pico 2 MicroPython project", lambda: self.new_micropython('pico2'), None),
            ("New C temperature dashboard", lambda: self.new_dashboard(), None),
            ("New MicroPython temperature dashboard", lambda: self.new_dashboard(True), None),
            ("Select boot ROM…", self.select_bootrom, None),
            ("Open project…", self.open_project, "Ctrl+O"),
            ("Open project folder…", self.open_project_folder, None),
            ("Save all project files", self.save_project, "Ctrl+S"),
            ("Save project as…", self.save_project_as, None),
            ("Load firmware ELF / UF2…", self.open_firmware, "Ctrl+L"),
            ("Open source…", self.open_source, None),
            ("Save source as…", self.save_source, "Ctrl+Shift+S"),
            ("Export input recording…", self.export_recording, None),
            ("Export flash image…", self.export_flash, None),
        ]:
            if title.startswith('New ') and title != 'New project / examples…':
                if examples_menu is None:
                    examples_menu = file_menu.addMenu('Examples')
                examples_menu.addAction(self.action(title, callback, shortcut))
            else:
                file_menu.addAction(self.action(title, callback, shortcut))
        verification = ROOT / 'examples/verification/array'
        if (verification / 'circuit.json').is_file():
            examples_menu.addAction(self.action('Verify an array and GPIO25 · Pico 2 C',
                lambda: self.open_project_path(verification)))
        if (ROOT / 'examples/sdcard-raw-c.json').is_file():
            storage = examples_menu.addMenu('SD Card (SPI)')
            for slug, title in [('raw-c', 'Raw sectors · Pico 2 C'),
                                ('fat-c', 'Files with FatFs · Pico SDK'),
                                ('datalogger', 'ADC data logger · Pico SDK'),
                                ('custom-filesystem', 'Custom filesystem · Pico SDK'),
                                ('micropython', 'Mount FAT volume · MicroPython')]:
                path = ROOT / f'examples/sdcard-{slug}.json'
                storage.addAction(self.action(title, lambda checked=False, p=path: self.open_project_path(p)))
        edit = self.main_menu.addMenu('Edit')
        self.edit_menu = edit
        self.undo_action = self.action('Undo circuit', self.undo, 'Ctrl+Z')
        self.redo_action = self.action('Redo circuit', self.redo, 'Ctrl+Shift+Z')
        edit.addActions([self.undo_action, self.redo_action,
                         self.action('Duplicate selected', self.duplicate_selected, 'Ctrl+D')])
        view_menu = self.main_menu.addMenu('View')
        self.panels_menu = view_menu.addMenu('Panels')
        self.inspector_action = self.action('Runner inspector', lambda: self.show_runner_panel('inspector'))
        self.output_action = self.action('Runner output', lambda: self.show_runner_panel('output'), 'Ctrl+J')
        self.advanced_action = self.action('Advanced execution controls', lambda: None)
        for action in (self.inspector_action, self.output_action, self.advanced_action):
            action.setCheckable(True)
            view_menu.addAction(action)
        view_menu.addSeparator()
        for number, name in enumerate(('Circuit', 'Code', 'Runner', 'Info'), 1):
            view_menu.addAction(self.action(name + ' view', lambda checked=False, name=name: self.select_workspace(name), f'Ctrl+Alt+{number}'))
        view_menu.addAction(self.action('Reset layout', self.reset_layout))
        view_menu.addAction(self.action('Larger editor text', lambda: self.set_editor_font(self.editor.font().pointSize() + 1)))
        view_menu.addAction(self.action('Smaller editor text', lambda: self.set_editor_font(self.editor.font().pointSize() - 1)))
        view_menu.addSeparator()
        view_menu.addAction(self.action('Appearance…', lambda: self.dashboard.appearance()))
        for title, shortcut, delta in [('Larger interface', 'Ctrl++', 1), ('Smaller interface', 'Ctrl+-', -1), ('Reset interface scale', 'Ctrl+0', 0)]:
            view_menu.addAction(self.action(title, lambda checked=False, d=delta: self.dashboard.apply_appearance(
                self.dashboard.font_px+d if d else 13, self.dashboard.data_pt+d if d else 10), shortcut))
        run_menu = self.main_menu.addMenu('Run')
        help_menu = self.main_menu.addMenu('Help')
        help_menu.addAction(self.action('Pico SDK setup…', self.show_sdk_setup))
        help_menu.addAction(self.action('Getting started', self.show_guide))
        help_menu.addAction(self.action('ROM and compiler setup…', self.show_setup))
        help_menu.addAction(self.action('Code assistance setup…', lambda: self.assistance.setup_dialog()))
        toolbar = QToolBar("Simulation", self)
        toolbar.setMovable(False)
        self.simulation_toolbar = toolbar
        self.execution_mode_combo = QComboBox()
        self.execution_mode_combo.setAccessibleName('Execution mode')
        self.execution_mode_combo.addItem('Normal mode', 'normal')
        self.execution_mode_combo.addItem('Step mode', 'step')
        self.execution_mode_combo.currentIndexChanged.connect(self.change_execution_mode)
        toolbar.addWidget(self.execution_mode_combo)
        set_help(self.execution_mode_combo, 'Normal and Step modes',
            'Normal mode: Run (F5) starts or resumes execution. Selecting Step mode resets the loaded program '
            'and pauses before its first instruction. Step instruction (F10), or Step (F5), advances one machine '
            'instruction and pauses again. Reset returns to the beginning without leaving Step mode. '
            'Switching to Normal pauses at the current position; Run then resumes. ROM startup steps through ROM first. '
            'Python source-line stepping is unavailable; select Normal for Python uploads and device files.')
        self.run_action = self.action("▶ Run", self.run_in_runner, "F5")
        self.pause_action = self.action("Ⅱ Pause", lambda: self.send("pause"), "F6")
        self.step_action = self.action("Step instruction", lambda: self.send("step"), "F10")
        self.step_action.setToolTip('One instruction on the next runnable core; peripherals advance. This is not source-line Step Over.')
        self.reset_action = self.action("Reset", lambda: self.send("reset"), "Ctrl+R")
        self.normal_mode_action = self.action('Normal mode', lambda: self.execution_mode_combo.setCurrentIndex(0))
        self.step_mode_action = self.action('Step mode · restart from beginning', self.start_stepping)
        for action in [self.run_action, self.pause_action, self.step_action, self.reset_action]:
            toolbar.addAction(action)
            set_help(action, *CONTROLS['execution'])
        toolbar.addWidget(help_button(self, *CONTROLS['execution']))
        self.build_action = self.action("Build + Load", self.build_source, "F7")
        self.cancel_action = self.action("Cancel build", self.cancel_build)
        self.cancel_action.setEnabled(False)
        self.apply_action = self.action('Apply circuit + Reset', self.apply_circuit)
        set_help(self.build_action, *CONTROLS['build'])
        set_help(self.cancel_action, 'Cancel build',
                 'Stop the active C/SDK configure or build job and its child processes. The previously loaded program remains available.\n\n'
                 'This cancels compilation, not a running MicroPython script. Use Interrupt Python in Runner → Serial for a script, or F6 to pause the chip.')
        set_help(self.apply_action, 'Apply circuit + Reset',
                 'Activate pending wiring or device-setting changes and restart CPU/RAM execution. Breakpoints are cleared. '
                 'Moving or relabeling components does not require a circuit reset.\n\n'
                 'Pause first. ROM-mode application retains runtime flash files; other modified-flash cases can ask for export or discard. Ctrl+S saves the design separately.')
        run_menu.addActions([self.run_action, self.pause_action, self.step_action, self.reset_action])
        run_menu.addActions([self.normal_mode_action, self.step_mode_action])
        run_menu.addSeparator()
        run_menu.addActions([self.build_action, self.cancel_action, self.apply_action])
        self.trace_action = self.action('Load Python tracing firmware…', self.load_trace_profile)
        run_menu.addAction(self.trace_action)
        toolbar.addAction(self.build_action)
        toolbar.widgetForAction(self.run_action).setObjectName('runnerPrimary')
        self.build_action.changed.connect(lambda: self.dashboard.redraw() if hasattr(self, 'dashboard') else None)
        self.code_toolbar = QToolBar('Code controls')
        self.code_toolbar.setMovable(False)
        self.code_toolbar.addActions([self.build_action, self.cancel_action])
        self.code_toolbar.addSeparator()
        self.code_toolbar.addWidget(QLabel(' Startup '))
        self.workspace_tabs = QTabBar()
        self.workspace_tabs.setObjectName('workspaceTabs')
        self.workspace_tabs.setAccessibleName('Workspace layout')
        self.workspace_tabs.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.workspace_tabs.setExpanding(False)
        self.workspace_tabs.setUsesScrollButtons(False)
        self.workspace_tabs.setElideMode(Qt.TextElideMode.ElideNone)
        self.workspace_tabs.setDrawBase(False)
        self.workspace_tabs.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Preferred)
        for name, description in [('Circuit', 'Wire components and inspect the circuit'),
                                  ('Code', 'Edit C or MicroPython source'),
                                  ('Runner', 'Run firmware and inspect the live circuit and chip'),
                                  ('Info', 'Project details, build output, logs and support')]:
            index = self.workspace_tabs.addTab(name)
            self.workspace_tabs.setTabToolTip(index, description)
        header_layout.addWidget(self.workspace_tabs)
        self.view_help_button = help_button(self, *WORKSPACES['Circuit'])
        header_layout.addWidget(self.view_help_button)
        set_help(self.workspace_tabs, 'Workspace views',
                 'Circuit designs the circuit, Code edits source, Runner executes and inspects firmware, and Info shows project details and logs. '
                 'Use Ctrl+Alt+1–4 to switch.\n\nSwitching views preserves the source buffer and the current chip state. '
                 'The nearby ? button explains the selected view.')
        self.startup_label = QLabel()

        execution = QToolBar("Execution controls", self)
        execution.setMovable(False)
        self.execution_toolbar = execution
        self.startup_combo = QComboBox()
        self.startup_combo.setAccessibleName('Firmware startup mode')
        self.startup_combo.addItem('Direct load', 'direct')
        self.startup_combo.addItem('ROM boot', 'rom')
        self.startup_combo.addItem('SDK shortcut', 'sdk')
        self.startup_combo.setItemData(0, 'Build freestanding C with an explicit vector table and reset_handler. Skip boot ROM.', Qt.ItemDataRole.ToolTipRole)
        self.startup_combo.setItemData(1, 'Build SDK C with main(); execute the selected chip’s pinned ROM, then firmware. Pico 2 uses A2/PICOBIN; Pico uses B2/boot2.', Qt.ItemDataRole.ToolTipRole)
        self.startup_combo.setItemData(2, 'Build Pico SDK C with main(); start at firmware vectors, skipping ROM and boot2.', Qt.ItemDataRole.ToolTipRole)
        self.startup_combo.setCurrentIndex(self.startup_combo.findData(self.project.build_mode))
        self.startup_combo.currentIndexChanged.connect(self.change_build_mode)
        self.code_toolbar.addWidget(self.startup_combo)
        self.code_toolbar.addWidget(help_button(self, *CONTROLS['startup']))
        set_help(self.startup_combo, *CONTROLS['startup'])
        self.code_toolbar.addSeparator()
        self.code_toolbar.addAction(self.action('Build output', lambda: self.panels.reveal('build')))
        execution.addWidget(QLabel("  Playback speed "))
        self.speed_combo = QComboBox()
        for speed in (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 4.0):
            self.speed_combo.addItem(f"{speed:g}×", speed)
        self.speed_combo.setCurrentIndex(self.speed_combo.findData(1.0))
        self.speed_combo.setToolTip("Target virtual seconds per real second. Preserves chip timing; limited by host performance.")
        self.speed_combo.currentIndexChanged.connect(
            lambda _: self.send("speed", value=self.speed_combo.currentData()))
        execution.addWidget(self.speed_combo)
        execution.addWidget(help_button(self, *CONTROLS['playback']))
        set_help(self.speed_combo, *CONTROLS['playback'])
        advanced = QWidget()
        advanced_row = QHBoxLayout(advanced)
        advanced_row.setContentsMargins(0, 0, 0, 0)
        advanced_row.addWidget(QLabel("Functional CPU clock "))
        self.clock_spin = QSpinBox()
        self.clock_spin.setRange(1_000, self.project.target.max_clock_hz)
        self.clock_spin.setSingleStep(1_000)
        self.clock_spin.setGroupSeparatorShown(True)
        self.clock_spin.setSuffix(" Hz")
        self.clock_spin.setValue(self.project.clock_hz)
        self.clock_spin.setToolTip("Functional instruction clock. Applying reloads firmware and resets chip state and breakpoints.")
        advanced_row.addWidget(self.clock_spin)
        set_help(self.clock_spin, *CONTROLS['clock'])
        self.clock_button = QPushButton("Apply + Reset")
        self.clock_button.clicked.connect(lambda: self.send("clock", hz=self.clock_spin.value()))
        advanced_row.addWidget(self.clock_button)
        set_help(self.clock_button, *CONTROLS['clock'])
        self.instruction_spin = QSpinBox()
        self.instruction_spin.setRange(1, 1_000_000)
        self.instruction_spin.setGroupSeparatorShown(True)
        self.instruction_spin.setValue(1_000)
        self.instruction_spin.setSuffix(" instructions")
        advanced_row.addWidget(self.instruction_spin)
        set_help(self.instruction_spin, *CONTROLS['instructions'])
        self.run_n_button = QPushButton("Run N")
        self.run_n_button.setToolTip("Run at the selected playback speed, then pause after N instructions or at a breakpoint.")
        self.run_n_button.clicked.connect(lambda: self.send("run_instructions", count=self.instruction_spin.value()))
        advanced_row.addWidget(self.run_n_button)
        set_help(self.run_n_button, *CONTROLS['instructions'])
        add_help(advanced_row, 'Advanced execution controls', CONTROLS['clock'][1] + '\n\n' + CONTROLS['instructions'][1], parent=self)
        self.advanced_widget_action = execution.addWidget(advanced)
        self.advanced_action.toggled.connect(self.advanced_widget_action.setVisible)
        self.advanced_widget_action.setVisible(False)
        self.identity_label = ElidedLabel('Initializing…')
        self.identity_label.setMinimumWidth(0)
        self.identity_label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        execution.addWidget(self.identity_label)

        self.scene = CircuitScene(self)
        self.scene.set_project(self.project)
        self.view = CircuitView(self.scene)
        self.runner_view = CircuitView(self.scene)
        self.runner_view.setInteractive(False)
        self.runner_view.setAccessibleName('Live circuit; wiring and component positions are read-only')
        self.scene.connect_requested.connect(self.add_wire)
        self.scene.button.connect(lambda key, down: self.send("button", id=key, pressed=down))
        self.scene.moved.connect(self.move_part)
        self.scene.edit_requested.connect(self.edit_part)
        self.view.delete_requested.connect(self.delete_selected)
        self.view.add_requested.connect(lambda kind, x, y: self.add_part(kind=kind, x=x, y=y))
        self.view.disconnect_requested.connect(self.disconnect_port)
        self.view.simulation_actions = [self.run_action, self.pause_action, self.step_action, self.reset_action]
        workspace = QWidget()
        layout = QVBoxLayout(workspace)
        layout.setContentsMargins(0, 0, 0, 0)
        controls = QHBoxLayout()
        controls.addWidget(QLabel("  COMPONENTS"))
        self.part_kind = QComboBox()
        for kind, title in PART_NAMES.items():
            self.part_kind.addItem(title, kind)
        self.part_kind.setMaximumWidth(180)
        self.part_kind.setAccessibleName('Component type to add')
        controls.addWidget(self.part_kind)
        self.component_help_button = add_help(controls, *COMPONENTS['led'], parent=self)
        set_help(self.part_kind, 'Component type',
                 'Choose a virtual component, then press + Add to place it in the circuit. Selecting a type alone does not change the circuit.\n\n'
                 'Click the nearby ? for that component’s purpose, ports and example wiring. Edit the circuit while paused, then Apply circuit + Reset to activate new connections.')
        self.part_kind.currentIndexChanged.connect(self.update_component_help)
        self.add_part_button = QPushButton("+ Add")
        self.add_part_button.clicked.connect(self.add_part)
        controls.addWidget(self.add_part_button)
        set_help(self.add_part_button, 'Add a component',
                 'Place one component of the selected type on the circuit canvas. Pause before adding it. '
                 'Choose its ports and connections in Component details, then apply the circuit to activate the new design.')
        fit = QPushButton("Fit canvas")
        fit.clicked.connect(self.view.fit_canvas)
        controls.addWidget(fit)
        set_help(fit, 'Fit canvas', 'Zoom and pan the circuit so the board and components fit in the visible area. This changes only the view, not connections, component positions or execution.')
        for title, factor in [('−', 1 / 1.15), ('+', 1.15)]:
            zoom = QPushButton(title)
            zoom.setAccessibleName('Zoom out' if factor < 1 else 'Zoom in')
            zoom.clicked.connect(lambda checked=False, factor=factor: self.view.scale(factor, factor))
            controls.addWidget(zoom)
            set_help(zoom, 'Circuit zoom', 'Make the circuit drawing larger or smaller without changing the design or chip state. Ctrl+mouse wheel also zooms. Use Fit canvas to show the whole design again.')
        grid = QCheckBox('Snap')
        grid.toggled.connect(lambda value: setattr(self.scene, 'grid', value))
        controls.addWidget(grid)
        set_help(grid, 'Snap components to grid', 'Round dragged component positions to a 16-unit grid for a neater drawing. This affects placement, not electrical connectivity or firmware pin numbers. Connections follow the component ports.')
        controls.addStretch()
        apply_button = QToolButton()
        apply_button.setDefaultAction(self.apply_action)
        controls.addWidget(apply_button)
        self.connection_status = QLabel('Logical GPIOs · not Pico header numbers')
        self.connection_status.setWordWrap(True)
        layout.addLayout(controls)
        layout.addWidget(self.connection_status)
        layout.addWidget(self.view)

        self.inspector = inspector = QTabWidget()
        inspector.setMinimumWidth(260)
        cpu = QWidget()
        set_help(cpu, *CONTROLS['cpu'])
        cpu_layout = QVBoxLayout(cpu)
        self.location_label = QLabel("PC · direct-load entry")
        self.location_label.setWordWrap(True)
        cpu_layout.addWidget(self.location_label)
        self.registers = QTableWidget(17, 2)
        self.registers.setHorizontalHeaderLabels(["Register", "Value"])
        self.registers.verticalHeader().hide()
        self.registers.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.registers.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for i, name in enumerate([f"R{i}" for i in range(13)] + ["SP", "LR", "PC", "xPSR"]):
            self.registers.setItem(i, 0, QTableWidgetItem(name))
            self.registers.setItem(i, 1, QTableWidgetItem("0x00000000"))
        cpu_layout.addWidget(self.registers)
        set_help(self.registers, *CONTROLS['cpu'])
        self.break_address = QLineEdit("0x10000008")
        self.break_address.setPlaceholderText("Breakpoint address or ELF function")
        breakpoint_row = QHBoxLayout()
        breakpoint_row.addWidget(self.break_address, 1)
        add_help(breakpoint_row, *CONTROLS['breakpoint'], parent=self)
        cpu_layout.addLayout(breakpoint_row)
        set_help(self.break_address, *CONTROLS['breakpoint'])
        bp = QPushButton("Toggle breakpoint")
        bp.clicked.connect(self.toggle_breakpoint)
        cpu_layout.addWidget(bp)
        set_help(bp, *CONTROLS['breakpoint'])
        self.break_list = QLabel("No breakpoints")
        self.break_list.setWordWrap(True)
        cpu_layout.addWidget(self.break_list)
        self.breakpoint_items = QListWidget()
        self.breakpoint_items.setMaximumHeight(100)
        self.breakpoint_items.setAccessibleName('Breakpoints; activate an entry to remove it')
        self.breakpoint_items.itemActivated.connect(lambda item: self.toggle_address(int(item.data(Qt.ItemDataRole.UserRole))))
        cpu_layout.addWidget(self.breakpoint_items)
        set_help(self.breakpoint_items, 'Active breakpoints', 'These addresses pause execution when reached. Activate a list entry to remove it. The breakpoint address/function field toggles a breakpoint at another address. Pause with F6 to inspect a stopped chip.')
        inspector.addTab(cpu, "CPU0")
        memory = QWidget()
        self.memory_panel = memory
        set_help(memory, *CONTROLS['memory'])
        memory_layout = QVBoxLayout(memory)
        memory_layout.addWidget(help_label('Start address', CONTROLS['memory'][1], self))
        self.memory_address = QLineEdit("0x20000000")
        memory_layout.addWidget(self.memory_address)
        set_help(self.memory_address, *CONTROLS['memory'])
        self.memory_live_label = QLabel('Live · refreshes automatically while visible')
        memory_layout.addWidget(self.memory_live_label)
        self.memory_address_timer = QTimer(self)
        self.memory_address_timer.setSingleShot(True)
        self.memory_address_timer.setInterval(180)
        self.memory_address_timer.timeout.connect(self.refresh_memory_watch)
        self.memory_address.textChanged.connect(self.memory_address_changed)
        self.memory_address.returnPressed.connect(self.refresh_memory_watch)
        self.memory_text = QPlainTextEdit()
        self.memory_text.setReadOnly(True)
        self.memory_text.setFont(QFont("monospace", 10))
        memory_layout.addWidget(self.memory_text)
        set_help(self.memory_text, *CONTROLS['memory'])
        inspector.addTab(memory, "Memory")
        inputs = QWidget()
        set_help(inputs, 'I/O inputs and PWM', CONTROLS['adc'][1] + '\n\n' + CONTROLS['pwm'][1])
        inputs_layout = QVBoxLayout(inputs)
        inputs_layout.addWidget(help_label('ADC input · 12-bit sample', CONTROLS['adc'][1], self))
        self.adc_sliders = []
        for channel in range(5):
            name = f"ADC{channel} / GP{26 + channel}" if channel < 4 else 'ADC4 / temperature raw sample'
            label = QLabel(f"{name}: 0")
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, 4095)
            set_help(slider, *CONTROLS['adc'])

            def change(value, channel=channel, label=label, name=name):
                label.setText(f"{name}: {value}")
                self.send("adc", channel=channel, value=value)

            slider.valueChanged.connect(change)
            inputs_layout.addWidget(label)
            inputs_layout.addWidget(slider)
            self.adc_sliders.append((slider, label, channel))
        inputs_layout.addWidget(help_label('PWM frequency and duty', CONTROLS['pwm'][1], self))
        self.pwm_table = QTableWidget(8, 4)
        self.pwm_table.setHorizontalHeaderLabels(["Slice", "Hz", "A %", "B %"])
        self.pwm_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.pwm_table.verticalHeader().hide()
        self.pwm_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for row in range(8):
            for col in range(4):
                self.pwm_table.setItem(row, col, QTableWidgetItem(str(row) if col == 0 else "0"))
        inputs_layout.addWidget(self.pwm_table)
        set_help(self.pwm_table, *CONTROLS['pwm'])
        inspector.addTab(inputs, "I/O")
        self.pio_inspector = PioInspector()
        inspector.addTab(self.pio_inspector, "PIO")
        self.dma_inspector = DmaInspector()
        inspector.addTab(self.dma_inspector, "DMA")
        self.cores_inspector = CoresInspector()
        inspector.addTab(self.cores_inspector, "Cores")
        self.properties_panel = self.make_properties()
        limits = QPlainTextEdit()
        limits.setReadOnly(True)
        limits.setPlainText(
            "IMPLEMENTED\n\nReal Thumb firmware execution through Unicorn's Cortex-M0 backend.\n\n"
            "264 KiB SRAM, 2 MiB mapped flash.\n\nSIO GPIO, pin functions/overrides, pads, digital nets, "
            "pulls and contention.\n\nRead-only timer clock and alarms.\n\nNVIC, timer/GPIO/UART interrupts, SysTick, SVC/PendSV, "
            "PRIMASK, exception frames and WFI/WFE.\n\nUART register-level byte I/O.\n\n"
            "I2C master transfers to a Python register sensor; SPI master transfers to a Python loopback device.\n\n"
            "Free-running PWM and wrap interrupts; ADC conversions, FIFO and manually supplied inputs.\n\n"
            "PIO0/PIO1 state machines, instruction memory, FIFOs, side-set, clock dividers and IRQs.\n\n"
            "DMA: 12 channels, byte/halfword/word transfers, chaining, rings, PIO/ADC/timer pacing and IRQs.\n\n"
            "Two CPU contexts share SRAM and peripherals. Core-local NVIC/SysTick, inter-core FIFOs/IRQs, "
            "32 spinlocks, SEV/WFE and core 1 reset/launch handshake.\n\n"
            "B2 ROM boot, boot2 CRC/execution, RP2040 UF2 loading and serial flash erase/program. "
            "Calendar RTC and a pinned MicroPython 1.26.1 UART profile with script upload and persistent files.\n\n"
            "APPROXIMATIONS\n\nOne instruction advances one timing tick. The demo uses 1 MHz ticks. "
            "This is not cycle-accurate timing.\n\nUART transmission completes immediately; baud and pin waveforms are not modeled.\n\n"
            "I2C/SPI transfers complete at transaction boundaries. Bit-banging, arbitration, clock stretching and bus waveforms are not modeled.\n\n"
            "Direct and SDK ELF modes bypass boot ROM and boot2. SDK mode runs real SDK 2.2.0 crt0, "
            "RAM initialization, clock setup and timer IRQs with functional clock/reset registers and ROM ABI shims. "
            "SDK clock writes do not change the configured timing tick.\n\n"
            "PIO input synchronizer latency and bus contention are not modeled. OUT_STICKY and INLINE_OUT_EN stop with diagnostics.\n\n"
            "DMA uses one functional transfer beat per tick, level-gated FIFO pacing, and instant aborts. "
            "Other DREQ sources and checksum sniffing stop with diagnostics.\n\n"
            "Both runnable cores alternate single instructions on the functional clock; bus contention and simultaneous "
            "hardware cycles are not modeled. The core 1 launch protocol is a ROM shim.\n\n"
            "PICO 2\n\nBoth Arm cores support I2C/SPI/PWM/ADC, PIO, DMA, FIFO/doorbell interrupts and spinlocks. "
            "The SDK shortcut and ordinary Arm Secure flash boot through the authentic A2 ROM are separate startup modes. "
            "SAU/MPU and access controls are modeled. The separate MicroPython 1.26.1 UART profile supports GPIO, ADC, clocks, RTC and persistent files in 4 MiB flash. "
            "Python threads and USB are disabled; signed/encrypted boot and OTP provisioning remain unavailable.\n\n"
            "NOT YET IMPLEMENTED\n\nUSB transfers/BOOTSEL USB and RP2040 watchdog countdown/reset. "
            "Other SDK/MicroPython modules require validation. Unsupported accesses stop with diagnostics.\n\n"
            "The board drawing shows logical chip GPIOs, including pins that have no Pico header connection."
        )
        self.support_panel = limits
        self.circuit_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.circuit_splitter.addWidget(workspace)
        self.circuit_splitter.addWidget(self.properties_panel)
        self.circuit_splitter.setStretchFactor(0, 1)
        self.circuit_splitter.setSizes([920, 340])
        live = QWidget()
        live_layout = QVBoxLayout(live)
        live_layout.setContentsMargins(0, 0, 0, 0)
        live_header = QHBoxLayout()
        live_header.addWidget(QLabel('  Read-only wiring · interactive inputs'))
        live_header.addStretch()
        live_fit = QPushButton('Fit circuit')
        live_fit.clicked.connect(self.runner_view.fit_canvas)
        live_header.addWidget(live_fit)
        live_layout.addLayout(live_header)
        live_layout.addWidget(self.runner_view, 1)
        set_help(self.view, *WORKSPACES['Circuit'])
        set_help(self.runner_view, *WORKSPACES['Runner'])
        set_help(live_fit, 'Fit live circuit', 'Show the complete live circuit in the available view. This changes zoom and pan only; it does not reset execution or modify wiring.')
        self.inspector_panel = QWidget()
        panel_layout = QVBoxLayout(self.inspector_panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        self.inspector_choice = QComboBox()
        self.inspector_choice.setAccessibleName('Inspector panel')
        self.inspector_header = QHBoxLayout()
        self.inspector_header.addWidget(self.inspector_choice, 1)
        panel_layout.addLayout(self.inspector_header)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setMinimumSize(270, 100)
        scroll.setWidget(inspector)
        panel_layout.addWidget(scroll)
        self.inspector_action.setChecked(True)

        self.tabs = QTabWidget()
        self.editor = SourceEditor()
        self.editor.setFont(QFont("monospace", 11))
        self.editor.setTabStopDistance(32)
        self.highlighter = self.editor.highlighter
        self.addAction(self.action('Toggle source breakpoint', lambda: self.source_breakpoint(self.editor.textCursor().blockNumber() + 1), 'F9'))
        self.editor_pane = EditorPane(self.editor)
        self.edit_menu.addSeparator()
        self.edit_menu.addActions(self.editor_pane.actions)
        serial = QWidget()
        serial_layout = QVBoxLayout(serial)
        self.serial = QPlainTextEdit()
        self.serial.setReadOnly(True)
        self.serial.setMaximumBlockCount(5000)
        self.serial.setFont(QFont("monospace", 11))
        self.serial_uart = QComboBox()
        self.serial_uart.addItems(['UART0', 'UART1 · monitor'])
        self.serial_uart.setAccessibleName('Serial port')
        self.serial_aux = QPlainTextEdit()
        self.serial_aux.setReadOnly(True)
        self.serial_aux.setMaximumBlockCount(5000)
        self.serial_aux.setProperty('debugText', True)
        self.serial_aux.hide()
        self.serial_uart.currentIndexChanged.connect(self.change_serial_port)
        serial_layout.addWidget(self.serial_uart)
        serial_layout.addWidget(self.serial)
        serial_layout.addWidget(self.serial_aux)
        set_help(serial, *CONTROLS['serial'])
        set_help(self.serial, *CONTROLS['serial'])
        send_row = QHBoxLayout()
        self.serial_input = QLineEdit()
        self.serial_input.setPlaceholderText("UART0 input (Enter appends newline)")
        self.serial_input.returnPressed.connect(self.send_serial)
        send_row.addWidget(self.serial_input)
        set_help(self.serial_input, *CONTROLS['serial'])
        add_help(send_row, *CONTROLS['serial'], parent=self)
        send_button = QPushButton("Send")
        self.serial_send_button = send_button
        send_button.clicked.connect(self.send_serial)
        send_row.addWidget(send_button)
        set_help(send_button, *CONTROLS['serial'])
        serial_layout.addLayout(send_row)
        self.interrupt_button = QPushButton('Interrupt Python · Ctrl+C')
        self.interrupt_action = self.action('Interrupt Python', lambda: self.send('interrupt_python'))
        self.interrupt_action.setEnabled(False)
        set_help(self.interrupt_action, *CONTROLS['serial'])
        set_help(self.interrupt_button, *CONTROLS['serial'])
        self.interrupt_button.setEnabled(False)
        self.interrupt_button.clicked.connect(self.interrupt_action.trigger)
        serial_layout.addWidget(self.interrupt_button)
        self.serial_panel = serial
        self.tabs.addTab(serial, "Serial · UART0")
        self.waveform = Waveform()
        self.tabs.addTab(self.waveform, "Logic analyzer")
        self.logs = QPlainTextEdit()
        self.logs.setReadOnly(True)
        self.logs.setMaximumBlockCount(5000)
        self.logs.setFont(QFont("monospace", 10))
        self.info_tabs = QTabWidget()
        self.info_tabs.setAccessibleName('Project information and logs')
        self.project_details = QPlainTextEdit()
        self.project_details.setReadOnly(True)
        self.project_details.setAccessibleName('Project overview')
        self.info_tabs.addTab(self.project_details, 'Project overview')
        self.info_tabs.addTab(self.logs, 'Build & logs')
        self.info_tabs.addTab(limits, 'Support')
        from .runtime import SerialPlotter, BusInspector
        self.plotter = SerialPlotter(self.send)
        self.bus_inspector = BusInspector(self.send)
        self.tabs.addTab(self.plotter, 'Serial plotter')
        self.tabs.addTab(self.bus_inspector, 'Bus inspector')
        from .files import FilesPanel
        self.files_panel = FilesPanel(self)
        self.tabs.addTab(self.files_panel, 'Pico files')
        from .dashboard import Dashboard
        self.dashboard = Dashboard(self, live)
        self.top_splitter = self.dashboard
        self.editor_area = QSplitter(Qt.Orientation.Vertical)
        self.editor_area.addWidget(self.editor_pane)
        self.workspace_stack = QStackedWidget()
        self.workspace_stack.setAccessibleName('Workspace views')
        self.workspace_stack.addWidget(self.circuit_splitter)
        self.code_page = QWidget()
        code_layout = QVBoxLayout(self.code_page)
        code_layout.setContentsMargins(0, 0, 0, 0)
        code_layout.setSpacing(0)
        code_layout.addWidget(self.code_toolbar)
        code_layout.addWidget(self.editor_area, 1)
        self.workspace_stack.addWidget(self.code_page)
        self.runner_page = QWidget()
        runner_layout = QVBoxLayout(self.runner_page)
        runner_layout.setContentsMargins(0, 0, 0, 0)
        runner_layout.setSpacing(0)
        runner_controls = QWidget()
        self.runner_controls_layout = runner_controls_layout = QHBoxLayout(runner_controls)
        runner_controls_layout.setContentsMargins(0, 0, 0, 0)
        runner_controls_layout.setSpacing(0)
        runner_controls_layout.addWidget(toolbar)
        runner_controls_layout.addWidget(execution, 1)
        self.add_widget_button = QPushButton('+  Add widget')
        self.add_widget_button.setObjectName('primaryButton')
        self.add_widget_button.clicked.connect(self.dashboard.library)
        set_help(self.add_widget_button, 'Add a widget', 'Search for a tool and press Enter. Add multiple memory or register widgets to follow several addresses or both cores. Drag the handle to reorder or use the widget menu.')
        self.layout_button = QPushButton('Layout')
        self.layout_button.setMenu(QMenu(self.layout_button))
        set_help(self.layout_button, 'Runner layout', 'Switch between presets, lock your arrangement or save it under a name for reuse. Export a layout to share widget settings without sharing source, memory or execution state.')
        self.layout_button.menu().aboutToShow.connect(self.dashboard.layout_menu)
        runner_controls_layout.addWidget(self.add_widget_button)
        runner_controls_layout.addSpacing(8)
        runner_controls_layout.addWidget(self.layout_button)
        runner_controls_layout.addSpacing(10)
        runner_layout.addWidget(runner_controls)
        runner_layout.addWidget(self.dashboard, 1)
        self.advanced_action.toggled.connect(self.fit_runner_controls)
        self.workspace_stack.addWidget(self.runner_page)
        self.info_page = QWidget()
        info_layout = QVBoxLayout(self.info_page)
        info_layout.setContentsMargins(8, 8, 8, 8)
        self.workspace_stack.addWidget(self.info_page)
        self.output_action.setChecked(True)
        central = QWidget()
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        self.guide = QWidget()
        guide_layout = QHBoxLayout(self.guide)
        guide = QLabel('Circuit to design · Code to edit · Runner to execute · Info for project details and logs.')
        guide.setWordWrap(True)
        guide_layout.addWidget(guide)
        examples = QPushButton('Examples…')
        examples.setMaximumWidth(120)
        examples.clicked.connect(self.choose_example)
        guide_layout.addWidget(examples)
        dismiss = QPushButton('Dismiss')
        dismiss.setMaximumWidth(90)
        dismiss.clicked.connect(self.guide.hide)
        guide_layout.addWidget(dismiss)
        info_layout.addWidget(self.guide)
        info_layout.addWidget(self.info_tabs, 1)
        self.fault_banner = QLabel()
        self.fault_banner.setWordWrap(True)
        self.fault_banner.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.fault_banner.hide()
        central_layout.addWidget(self.fault_banner)
        self.recovery = QWidget()
        recovery_layout = QHBoxLayout(self.recovery)
        recovery_layout.setContentsMargins(4, 0, 4, 0)
        for title, callback in [('Details', lambda: self.panels.reveal('build')),
                                ('ROM / compiler setup', self.show_setup),
                                ('Export runtime flash…', self.export_flash),
                                ('Dismiss', lambda: (self.fault_banner.hide(), self.recovery.hide()))]:
            button = QPushButton(title)
            button.clicked.connect(callback)
            recovery_layout.addWidget(button)
        recovery_layout.addStretch()
        self.recovery.hide()
        central_layout.addWidget(self.recovery)
        central_layout.addWidget(self.workspace_stack, 1)
        self.setCentralWidget(central)
        for table in self.findChildren(QTableWidget):
            install_table_menu(table)
        for editor in (self.editor, self.serial, self.logs):
            editor.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            editor.customContextMenuRequested.connect(
                lambda position, editor=editor: popup_menu(
                    editor, self.output_context_menu(editor, position),
                    editor.viewport().mapToGlobal(position)))
        self.status = ElidedLabel("Initializing engine…")
        self.statusBar().addWidget(self.status, 1)
        self.status.setMinimumWidth(0)
        self.status.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.statusBar().addPermanentWidget(self.startup_label)
        self.project_label = ElidedLabel(self.project.name)
        self.project_label.setMaximumWidth(240)
        self.statusBar().addPermanentWidget(self.project_label)
        self.context_help_action = install_context_help(self, *WORKSPACES['Circuit'])
        self.session_actions.append(self.context_help_action)
        help_menu.insertAction(help_menu.actions()[0], self.context_help_action)
        self.setup_action_help()
        QTimer.singleShot(100, self.view.fit_canvas)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'runner_controls_layout'):
            self.fit_runner_controls()

    def fit_runner_controls(self):
        row = self.runner_controls_layout
        playback = self.execution_toolbar
        narrow = self.width() < 86 * self.dashboard.font_px or self.advanced_action.isChecked()
        if narrow and row.indexOf(playback) >= 0:
            row.removeWidget(playback)
            self.runner_page.layout().insertWidget(1, playback)
        elif not narrow and row.indexOf(playback) < 0:
            self.runner_page.layout().removeWidget(playback)
            row.insertWidget(1, playback, 1)

    def output_context_menu(self, editor, position):
        actions = ([*self.editor_pane.actions, self.build_action, self.cancel_action] if editor is self.editor else
                   [self.interrupt_action] if editor is self.serial else [])
        menu = text_menu(editor, position, actions, clear=editor in (self.serial, self.logs))
        key = 'editor' if editor is self.editor else 'serial' if editor is self.serial else 'build'
        menu.addSeparator()
        floating = self.panels.panels[key].host is not None
        menu.addAction('Dock back' if floating else 'Open in separate window',
                       lambda: self.panels.dock(key) if floating else self.panels.detach(key))
        return menu

    # Register slots on the QObject subclass so Qt always dispatches GUI work
    # on its owning thread, including handlers implemented in Python mixins.
    @Slot(object)
    def command_completed(self, result):
        Workflow.command_completed(self, result)

    @Slot(object)
    def file_completed(self, result):
        self.files_panel.completed(result)

    @Slot(object)
    def built(self, result):
        Workflow.built(self, result)

    @Slot(str)
    def build_failed(self, message):
        self.assistance.compiled(message, self.build_text, [self.source_path])
        self.error(message)

    @Slot()
    def build_finished(self):
        Workflow.build_finished(self)
        self.refresh_sdk_controls()

    @Slot(object)
    def sdk_done(self, packet):
        SdkWorkflow.sdk_done(self, packet)

    @Slot(object)
    def sdk_failed(self, packet):
        SdkWorkflow.sdk_failed(self, packet)

    @Slot(str)
    def sdk_log(self, text):
        SdkWorkflow.sdk_log(self, text)

    @Slot(object)
    def show_memory(self, result):
        Workflow.show_memory(self, result)

    @Slot(QWidget, QWidget)
    def editor_focus_changed(self, old, new):
        if hasattr(self, 'panels') and not self.panels.owns_widget(new):
            return
        self.update_actions()


    @Slot(object)
    def update_state(self, packet):
        self._runtime_packet = packet
        if packet.get('reset'):
            self._display_frames.clear()
        self._display_frames.update(packet.get('displays', {}))
        self.state, self.running = packet["state"], packet["running"]
        self.execution_mode = packet.get('execution_mode', 'normal')
        self.execution_mode_combo.blockSignals(True)
        self.execution_mode_combo.setCurrentIndex(self.execution_mode_combo.findData(self.execution_mode))
        self.execution_mode_combo.blockSignals(False)
        self.files_busy = packet.get('files_busy', False)
        state = self.state
        self.applied = packet.get('applied', self.applied)
        self.loaded_source = packet.get('loaded_source')
        self.loaded_manifest = packet.get('manifest')
        self.watch_sdk_manifest(self.loaded_manifest)
        self.loaded_name = packet.get('loaded_name', '')
        self.flash_dirty = packet.get('flash_dirty', False)
        profile = packet.get('target', self.project.target)
        mode = {"sdk": "SDK ELF", "rom": "A2 ROM" if profile.native_id==1 else "B2 ROM + boot2", "direct": "direct load"}[packet.get('startup', self.project.startup)]
        self.startup_label.setText(f"{profile.chip.upper()} · {mode}" if state.available else
                                   f'{profile.chip.upper()} · project editing · execution unavailable')
        self.startup_label.setToolTip('Two cores · approximate functional timing')
        self.playback_speed = packet["speed"]
        previous_python = getattr(self, 'python_status', '')
        self.python_status = packet.get('python_status', '')
        if self.python_status != previous_python and self.python_status in ('finished', 'error'):
            self.logs.appendPlainText('Python program finished' if self.python_status == 'finished' else 'Python program raised an exception; see UART output')
        python = self.project.builtin == 'micropython'
        self.interrupt_action.setEnabled(python and state.loaded and not self.files_busy and self.execution_mode == 'normal')
        self.interrupt_button.setEnabled(self.interrupt_action.isEnabled())
        self.interrupt_button.setVisible(python)
        self.build_action.setText('Run Python' if python else 'Build + Load')
        self.serial_input.setPlaceholderText('MicroPython UART REPL command' if python else 'UART0 input (Enter appends newline)')
        if packet.get("clock_changed"):
            self.project.clock_hz = state.clock_hz
            self.clock_spin.setValue(state.clock_hz)
            self.breakpoints.clear()
            self.break_list.setText("No breakpoints")
        if packet["reset"]:
            self.serial.clear()
            self.serial_aux.clear()
            for slider, label, channel in self.adc_sliders:
                slider.blockSignals(True)
                slider.setValue(0)
                slider.blockSignals(False)
                name = f"ADC{channel} / GP{26 + channel}" if channel < 4 else 'ADC4 / temperature raw sample'
                label.setText(f"{name}: 0")
        self.run_action.setEnabled(not self.running and state.loaded)
        self.pause_action.setEnabled(self.running)
        self.step_action.setEnabled(not self.running and state.loaded)
        self.run_n_button.setEnabled(not self.running and state.loaded)
        self.instruction_spin.setEnabled(not self.running)
        self.clock_spin.setEnabled(not self.running)
        self.clock_button.setEnabled(not self.running and state.loaded)
        self.add_part_button.setEnabled(not self.running)
        self.part_kind.setEnabled(not self.running)
        self.scene.display(state, packet["pins"], self.running, packet.get("devices"), packet.get("endpoints"), self._display_frames)
        self.pio_inspector.display(packet["pio"], state.clock_hz)
        self.dma_inspector.display(packet["dma"])
        self.cores_inspector.display(packet["cores"])
        previous_values = getattr(self, 'register_values', ())
        values = state.registers + (state.xpsr,)
        for i, value in enumerate(values):
            self.registers.item(i, 1).setText(f"0x{value:08x}" if state.available else 'Unavailable')
            self.registers.item(i, 1).setForeground(QColor('#efc57e' if previous_values and previous_values[i] != value else '#d6e4ec'))
        self.register_values = values
        pwm = packet.get('pwm', [])
        self.pwm_table.setRowCount(len(pwm))
        for i, (csr, div, cc, top) in enumerate(pwm):
            if self.pwm_table.item(i, 0) is None:
                for column in range(4):
                    self.pwm_table.setItem(i, column, QTableWidgetItem(str(i) if column == 0 else ''))
            effective_div = div or 4096
            frequency = state.clock_hz * 16 / effective_div / (top + 1) / (2 if csr & 2 else 1) if csr & 1 else 0
            a, b = min(1, (cc & 65535) / (top + 1)), min(1, (cc >> 16) / (top + 1))
            if csr & 4:
                a = 1 - a
            if csr & 8:
                b = 1 - b
            for column, text in enumerate((f"{frequency:.1f}", f"{100 * a:.1f}", f"{100 * b:.1f}"), 1):
                self.pwm_table.item(i, column).setText(text if state.pwm_available else 'Unavailable')
        location = self.symbols.location(state.registers[15]) if self.symbols else None
        mapped = location and self.source_matches(location.file)
        self.location_label.setText(f"{Path(location.file).name}:{location.line}" if mapped else f"PC 0x{state.registers[15]:08x} · source unavailable")
        self.editor.set_execution(location.line if mapped else 0)
        text = "".join(chr(e.value) for e in packet["events"] if e.kind == 2 and e.source == 0)
        if text:
            from PySide6.QtGui import QTextCursor
            self.serial.moveCursor(QTextCursor.MoveOperation.End)
            self.serial.insertPlainText(text)
        auxiliary = ''.join(chr(e.value) for e in packet['events'] if e.kind == 2 and e.source == 1)
        if auxiliary:
            from PySide6.QtGui import QTextCursor
            self.serial_aux.moveCursor(QTextCursor.MoveOperation.End)
            self.serial_aux.insertPlainText(auxiliary)
        self.waveform.feed(state, packet["events"], packet["reset"])
        self.plotter.display(packet)
        self.bus_inspector.display(packet)
        self.files_panel.display(packet)
        self.update_live_memory(packet.get('memory_watch'))
        status = "RUNNING" if self.running else "PAUSED" if state.stop in (Stop.BUDGET, Stop.DEADLINE) else state.stop.name
        self.status.setToolTip(f"{status}   ·   {state.time_ns / 1e6:,.2f} ms virtual   ·   "
                            f"{state.instructions:,} instructions   ·   "
                            f"{state.clock_hz / 1e6:g} MHz ticks   ·   {self.playback_speed:g}× playback   ·   "
                            f"{state.dropped_events} trace drops" +
                            (f"   ·   {packet['remaining_instructions']:,} instructions remaining"
                             if packet["remaining_instructions"] is not None else "") +
                            (f"   ·   GPIO contention 0x{state.gpio_conflict:08x}" if state.gpio_conflict else ""))
        self.status.setText(f'{status.title()} · {state.time_ns / 1e6:,.2f} ms · '
                            f'{state.instructions:,} instructions · {self.playback_speed:g}× playback' if state.available else
                            f'{profile.display_name} · circuit/source editing · execution requires Phase 2')
        self.inspect_port(self.endpoint_choice.currentText())
        self.update_actions()
        self.dashboard.display(packet)

    def change_serial_port(self, index):
        for widget in (self.serial, self.serial_input, self.serial_send_button):
            widget.setVisible(index == 0)
        self.serial_aux.setVisible(index == 1)

    @Slot(str)
    def error(self, message):
        self.logs.appendPlainText(message)
        self.panels.reveal('build')
        self.status.setText("ERROR · " + message)
        first = message.splitlines()[0] if message else 'Operation failed'
        self.fault_banner.setText(first[:240] + ' · Details in Info → Build & logs.')
        self.fault_banner.show()
        self.recovery.show()
        match = re.search(r'(?:editor\.c|firmware\.c):(\d+)(?::\d+)?:', message)
        if match and getattr(self, 'build_text', None) == self.editor.toPlainText():
            self.output_action.setChecked(True)
            self.panels.reveal('editor')
            self.editor.go_to_line(int(match.group(1)))

    def _read_symbols(self, path):
        self.symbols = None
        QTimer.singleShot(0, self.dashboard.redraw)
        if not self.project.target.execution_supported:
            return
        if not path and (self.project.sdk_project or not self.project.builtin):
            return
        if self.project.builtin != 'micropython':
            try:
                self.symbols = Symbols(path.read_bytes() if path else demo.image(self.project.builtin))
            except Exception as error:
                self.logs.appendPlainText(f"Debug metadata unavailable: {error}")


    def export_recording(self):
        name, _ = QFileDialog.getSaveFileName(self, "Export input recording", "inputs.json", "JSON (*.json)")
        if name:
            self.send("recording", path=Path(name))


def _configure_wslg_display():
    """Find WSLg when systemd's runtime directory lacks its Wayland socket."""
    if (sys.platform != "linux" or not os.environ.get("WSL_DISTRO_NAME")
            or os.environ.get("QT_QPA_PLATFORM")):
        return
    display = os.environ.get("WAYLAND_DISPLAY")
    if not display or Path(display).is_absolute():
        return
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime and (Path(runtime) / display).is_socket():
        return
    socket = Path("/mnt/wslg/runtime-dir") / display
    if socket.is_socket():
        # An absolute Wayland path avoids changing XDG_RUNTIME_DIR for other APIs.
        os.environ["WAYLAND_DISPLAY"] = str(socket)


def launch(project_path=None, screenshot=None):
    if QApplication.instance() is None:
        _configure_wslg_display()
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("RP2040 Lab")
    app.setDesktopFileName('picoworkbench')
    app.setWindowIcon(QIcon(str(Path(__file__).parents[1]/'assets/picoworkbench.svg')))
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    preferences = None
    settings = None
    if screenshot:
        from tempfile import TemporaryDirectory
        from PySide6.QtCore import QSettings
        preferences = TemporaryDirectory(prefix='rp2040-screenshot-')
        settings = QSettings(str(Path(preferences.name) / 'settings.ini'), QSettings.Format.IniFormat)
    window = Window(project_path, settings=settings)
    window.show()
    if screenshot:
        QTimer.singleShot(200, lambda: window.send("run"))

        def capture():
            window.panels.reveal('logic')
            app.processEvents()
            screenshot.parent.mkdir(parents=True, exist_ok=True)
            window.grab().save(str(screenshot))
            window._closing = True  # Automated capture owns no interactive edits to save.
            window.close()

        QTimer.singleShot(1800, capture)
    result = app.exec()
    if preferences:
        preferences.cleanup()
    return result
