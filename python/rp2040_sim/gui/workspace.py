"""Presentation settings, properties and accessible alternatives to canvas gestures."""
from pathlib import Path

from PySide6.QtCore import QSettings, QTimer, Qt
from PySide6.QtGui import QFont, QColor, QPen
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPlainTextEdit, QPushButton,
    QSpinBox, QVBoxLayout, QWidget, QScrollArea)

from ..project import PINS, Project
from .canvas import PART_NAMES
from .help import add_help, help_label, install_context_help, set_help
from .help_content import COMPONENTS, CONTROLS, WORKSPACES


class Workspace:
    def setup_workspace(self):
        self.settings = getattr(self, 'settings', None) or QSettings('RP2040Lab', 'Desktop-v2')
        from .assistance import CodeAssistance
        self.assistance = CodeAssistance(self.editor, self.editor_pane, self.settings, self)
        from .panels import PanelManager
        self.panels = PanelManager(self, self.panels_menu)
        self.panels.register_defaults()
        self.inspector_action.toggled.connect(self.panels.refresh)
        self.output_action.toggled.connect(self.panels.refresh)
        self.editor.textChanged.connect(self.document_changed)
        self.editor.undoAvailable.connect(lambda available: self.update_actions())
        self.editor.redoAvailable.connect(lambda available: self.update_actions())
        QApplication.instance().focusChanged.connect(self.editor_focus_changed)
        self.editor.breakpoint_requested.connect(self.source_breakpoint)
        self.scene.selectionChanged.connect(self.selection_changed)
        self.scene.port_selected.connect(self.inspect_port)
        self.view.duplicate_requested.connect(self.duplicate_selected)
        self.view.nudge_requested.connect(self.nudge_selected)
        self.scene.pending_changed.connect(self.connection_status.setText)
        self.scene.pending_changed.connect(lambda: self.cancel_wire_button.setVisible(self.scene.pending is not None))
        self.workspace_tabs.currentChanged.connect(
            lambda index: self.set_workspace(self.workspace_tabs.tabText(index)))
        self.inspector.tabBar().hide()
        self.inspector.setAccessibleName('Chip and circuit inspector')
        self.view.setAccessibleName('Logical GPIO circuit canvas')
        self.view.setAccessibleDescription('Use the Properties inspector for keyboard selection, wiring and component settings.')
        self.editor.setAccessibleDescription('F9 toggles a mapped C breakpoint. Source changes require Build and Load, or Run Python.')
        self.dashboard.setup()
        self.restore_preferences()
        self.refresh_properties()

    def make_properties(self):
        panel = QWidget()
        panel.setMinimumWidth(290)
        outer = QVBoxLayout(panel)
        self.properties_header = QHBoxLayout()
        title = QLabel('COMPONENT DETAILS')
        title.setObjectName('sectionTitle')
        self.properties_header.addWidget(title, 1)
        add_help(self.properties_header, 'Component details',
                 'Select an existing component to inspect its ports and connections. Select pico for a summary of the board’s logical GPIO ports.\n\n'
                 'Update component commits the label and, for I²C devices, bus address. Label changes affect the drawing only; '
                 'wiring or device address changes need Apply circuit + Reset.\n\n' + CONTROLS['ports'][1], parent=self)
        outer.addLayout(self.properties_header)
        self.circuit_summary = QLabel()
        self.circuit_summary.setWordWrap(True)
        outer.addWidget(self.circuit_summary)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet('QScrollArea { border: 0; }')
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 4, 4, 4)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        self.component_choice = QComboBox()
        self.component_choice.setAccessibleName('Selected component')
        self.component_choice.currentTextChanged.connect(self.select_component)
        set_help(self.component_choice, 'Selected component',
                 'Choose an existing component to inspect or edit it. The canvas highlights that component and the summary lists its ports and connections. '
                 'Select pico to read about the board. Use the component type selector and + Add to create a new component.')
        layout.addWidget(self.component_choice)
        self.component_summary = QLabel('Select a component to inspect its ports and connections.')
        self.component_summary.setWordWrap(True)
        layout.addWidget(self.component_summary)
        self.property_form = form = QFormLayout()
        self.property_label = QLineEdit()
        self.property_address = QSpinBox()
        self.property_address.setRange(8, 119)
        self.property_address.setDisplayIntegerBase(16)
        self.property_address.setPrefix('0x')
        form.addRow(help_label('Label', CONTROLS['label'][1], self), self.property_label)
        form.addRow(help_label('I²C address', CONTROLS['i2c'][1], self), self.property_address)
        set_help(self.property_label, *CONTROLS['label'])
        set_help(self.property_address, *CONTROLS['i2c'])
        layout.addLayout(form)
        from ..sd_storage import SIZES
        self.sd_size = QComboBox()
        for size in SIZES:
            self.sd_size.addItem(f'{size} MiB · ' + ('SDSC' if size < 4096 else 'SDHC'), size)
        self.sd_initial = QCheckBox('Insert on open')
        self.sd_protect = QCheckBox('Write protect on open')
        self.sd_fields = (self.sd_size, self.sd_initial, self.sd_protect)
        for field in self.sd_fields:
            set_help(field, *COMPONENTS['sdcard'])
        form.addRow('Card size', self.sd_size)
        form.addRow(self.sd_initial)
        form.addRow(self.sd_protect)
        self.open_card = QPushButton('Inspect SD card in Runner')
        self.open_card.clicked.connect(self.show_sd_card)
        set_help(self.open_card, *COMPONENTS['sdcard'])
        layout.addWidget(self.open_card)
        self.properties_apply = QPushButton('Update component')
        self.properties_apply.clicked.connect(self.apply_properties)
        set_help(self.properties_apply, 'Update component',
                 'Pause to change the label, I²C address or SD settings. Choose capacity before the first save or write. '
                 'Use Apply circuit + Reset to activate hardware changes, then Ctrl+S to save the project.')
        layout.addWidget(self.properties_apply)
        self.endpoint_choice = QComboBox()
        self.endpoint_choice.setAccessibleName('Port to inspect or connect')
        self.endpoint_choice.currentTextChanged.connect(self.inspect_port)
        layout.addWidget(help_label('Ports and connections', CONTROLS['ports'][1], self))
        set_help(self.endpoint_choice, *CONTROLS['ports'])
        layout.addWidget(self.endpoint_choice)
        row = QHBoxLayout()
        self.connect_button = QPushButton('Connect ports')
        self.connect_button.clicked.connect(lambda: self.scene.port_clicked(self.endpoint_choice.currentText()))
        self.disconnect_button = QPushButton('Disconnect')
        self.disconnect_button.clicked.connect(lambda: self.disconnect_port(self.endpoint_choice.currentText()))
        set_help(self.connect_button, *CONTROLS['ports'])
        set_help(self.disconnect_button, 'Disconnect selected port',
                 'Remove wires attached to the selected port while editing in Circuit. The component itself stays on the canvas. '
                 'Use Ctrl+Z with circuit focus to undo, then Apply circuit + Reset when the wiring is ready.')
        row.addWidget(self.connect_button)
        row.addWidget(self.disconnect_button)
        layout.addLayout(row)
        self.cancel_wire_button = cancel = QPushButton('Cancel wire · Esc')
        cancel.clicked.connect(self.scene.cancel_connection)
        set_help(cancel, 'Cancel unfinished wire',
                 'Abandon the first endpoint of an unfinished connection. No completed wires are removed. Escape does the same thing on the circuit canvas.')
        cancel.hide()
        layout.addWidget(cancel)
        self.net_details = QPlainTextEdit()
        self.net_details.setReadOnly(True)
        self.net_details.setPlaceholderText('Select a port to inspect its connected net and logic state.')
        self.net_details.setAccessibleName('Selected net endpoints and logic state')
        self.net_details.setMinimumHeight(110)
        set_help(self.net_details, *CONTROLS['ports'])
        layout.addWidget(self.net_details)
        move = QHBoxLayout()
        self.component_edit_buttons = []
        for title, x, y in [('←', -16, 0), ('↑', 0, -16), ('↓', 0, 16), ('→', 16, 0)]:
            button = QPushButton(title)
            button.setFixedWidth(48)
            button.setAccessibleName('Move component ' + {'←':'left','↑':'up','↓':'down','→':'right'}[title])
            set_help(button, 'Move selected component',
                     'Move selected circuit components by 16 drawing units in this direction. If no canvas component is selected, use the component chosen above. '
                     'Movement changes the layout only, not wiring, GPIO numbers or chip execution. Editing requires Circuit and a paused simulation.')
            button.clicked.connect(lambda checked=False, x=x, y=y: self.nudge_selected(x, y))
            move.addWidget(button)
            self.component_edit_buttons.append(button)
        move.addStretch()
        layout.addLayout(move)
        for title, callback in [('Duplicate component', self.duplicate_selected), ('Delete selected', self.delete_selected)]:
            button = QPushButton(title)
            button.clicked.connect(callback)
            set_help(button, title,
                     'Copy selected components and the wires between them, offset on the canvas. The copies get unique IDs. '
                     'Connections to unselected components are not duplicated. Apply the changed circuit before execution.' if title.startswith('Duplicate') else
                     'Remove the selected components or wires. Removing a component also removes wires attached to its ports. '
                     'With circuit focus, Ctrl+Z undoes the edit. Apply circuit + Reset activates the changed circuit.')
            layout.addWidget(button)
            self.component_edit_buttons.append(button)
        return panel

    def refresh_properties(self):
        target = self.project.target
        availability = '' if target.execution_supported else '\nProject editing only · execution is not implemented'
        self.circuit_summary.setText(f'{target.display_name} · {len(self.project.components)} components · {len(self.project.wires)} connections{availability}')
        key = self.component_choice.currentText()
        endpoint = self.endpoint_choice.currentText()
        self.component_choice.blockSignals(True)
        self.component_choice.clear()
        self.component_choice.addItems(['Select component…', 'pico'] + [c.id for c in self.project.components])
        self.component_choice.setCurrentIndex(max(0, self.component_choice.findText(key)))
        self.component_choice.blockSignals(False)
        self.endpoint_choice.blockSignals(True)
        self.endpoint_choice.clear()
        self.endpoint_choice.addItems(['Select port…'] + sorted(self.project.endpoints()))
        self.endpoint_choice.setCurrentIndex(max(0, self.endpoint_choice.findText(endpoint)))
        self.endpoint_choice.blockSignals(False)
        self.select_component(self.component_choice.currentText(), select=False)

    def selection_changed(self):
        selected = self.scene.selectedItems()
        key = next((item.data(0) for item in selected if item.data(0) in self.scene.parts), None)
        if key:
            self.component_choice.blockSignals(True)
            self.component_choice.setCurrentText(key)
            self.component_choice.blockSignals(False)
            self.select_component(key, select=False)

    def select_component(self, key, select=True):
        component = next((c for c in self.project.components if c.id == key), None)
        self.property_label.setText(component.label if component else '')
        if component and component.sd:
            self.sd_size.setCurrentIndex(self.sd_size.findData(component.sd.size_mib))
            self.sd_initial.setChecked(component.sd.inserted)
            self.sd_protect.setChecked(component.sd.write_protected)
        self.update_property_enabled()
        if component:
            connections = [f'{a} ↔ {b}' for a, b in self.project.wires
                           if any(endpoint.startswith(key + ':') for endpoint in (a, b))]
            extra = ''
            if component.sd:
                extra = (component.sd.image or 'Temporary card · Ctrl+S to save') + '\nImport or format in Runner after ejection.\n'
            self.component_summary.setText(
                extra + f'{PART_NAMES.get(component.kind, component.kind)} · {key}\n'
                f'Ports: {", ".join(PINS[component.kind])}\n\n' +
                ('\n'.join(connections) if connections else 'No connections yet'))
        elif key == 'pico':
            target = self.project.target
            availability = '' if target.execution_supported else '\nRuntime state unavailable; project metadata only.'
            self.component_summary.setText(
                f'{target.chip.upper()} · {target.core_count} × {target.cpu}\n'
                f'{target.gpio_count} logical GPIO ports · GP0–GP{target.gpio_count - 1}\n'
                f'{target.ram_size // 1024} KiB SRAM · {target.flash_size // (1024 * 1024)} MiB board flash\n'
                'Select a port below to inspect or connect it.' + availability)
        else:
            self.component_summary.setText('Select a component to inspect its ports and connections.')
        if component:
            self.property_address.setRange(0x3c, 0x3d) if component.kind == 'ssd1306' else self.property_address.setRange(8, 119)
            self.property_address.setValue(component.address)
        if component and select:
            self.scene.clearSelection()
            self.scene.parts[key].setSelected(True)
            self.endpoint_choice.setCurrentText(key + ':' + PINS[component.kind][0])
            self.view.ensureVisible(self.scene.parts[key])

    def update_property_enabled(self):
        component = next((c for c in self.project.components if c.id == self.component_choice.currentText()), None)
        editable = self.scene.editable and not self.running and not self.busy
        sd = component.sd if component else None
        for field in self.sd_fields:
            field.setVisible(bool(sd))
            field.setEnabled(editable)
        self.property_form.labelForField(self.sd_size).setVisible(bool(sd))
        self.sd_size.setEnabled(editable and bool(sd and not sd.image and not sd.media.changed))
        self.open_card.setVisible(bool(sd))
        self.open_card.setEnabled(not self.busy and not self.circuit_pending)
        self.property_label.setEnabled(bool(component) and editable)
        sensor = bool(component and component.kind in ('i2c_sensor', 'ssd1306'))
        self.property_address.setEnabled(sensor and editable)
        for field, visible in ((self.property_label, bool(component)), (self.property_address, sensor)):
            field.setVisible(visible)
            self.property_form.labelForField(field).setVisible(visible)
        self.properties_apply.setEnabled(bool(component) and editable)
        self.properties_apply.setVisible(bool(component))
        for button in self.component_edit_buttons:
            button.setEnabled(bool(component) and editable)

    def show_sd_card(self):
        key = self.component_choice.currentText()
        self.select_workspace('Runner')
        widget = self.dashboard.find('sdcard') or self.dashboard.add('sdcard')
        if widget:
            widget.body.select(key)
            self.dashboard.focus_card(widget)

    def apply_properties(self):
        key = self.component_choice.currentText()
        label, address = self.property_label.text(), self.property_address.value()
        def change(project):
            for component in project.components:
                if component.id == key:
                    component.label = label[:256]
                    if component.sd:
                        from ..sd_storage import SDConfig
                        if self.sd_size.currentData() != component.sd.size_mib:
                            if component.sd.image or component.sd.media.changed:
                                raise ValueError('Choose the capacity before saving or writing the card')
                            component.sd = SDConfig(self.sd_size.currentData())
                        component.sd.inserted = self.sd_initial.isChecked()
                        component.sd.write_protected = self.sd_protect.isChecked()
                    if component.kind in ('i2c_sensor', 'ssd1306'):
                        component.address = address
        self.edit_circuit(change, 'Edit component')

    def inspect_port(self, endpoint):
        if not endpoint or endpoint not in self.project.endpoints():
            return
        self.endpoint_choice.blockSignals(True)
        self.endpoint_choice.setCurrentText(endpoint)
        self.endpoint_choice.blockSignals(False)
        group = next(group for group in self.project.groups() if endpoint in group)
        self.scene.highlighted = group
        pins = [int(e.split('GP')[1]) for e in group if e.startswith('pico:GP')]
        if self.state is not None and not getattr(self.state, 'available', True):
            states = ', '.join(f'GP{pin}: Unavailable' for pin in sorted(pins))
            if pins:
                states += '\nRuntime state is not implemented for this target.'
        else:
            states = ', '.join(f'GP{pin}: {self.state.pin(pin).name}' for pin in sorted(pins)) if self.state else 'Not loaded'
        text = (states or 'No GPIO connection') + '\n\n' + '\n'.join(sorted(group))
        if text != self.net_details.toPlainText():
            self.net_details.setPlainText(text)
        for a, b, wire in self.scene.wire_items:
            wire.setPen(QPen(QColor('#fcdd8a' if a in group else wire.data(1) or '#4c8d87'),
                             3 if a in group or wire.isSelected() else 2))
        self.scene.update()

    @property
    def current_workspace(self):
        return self.workspace_tabs.tabText(self.workspace_tabs.currentIndex())

    def select_workspace(self, name):
        name = 'Runner' if name == 'Debug' else name
        for index in range(self.workspace_tabs.count()):
            if self.workspace_tabs.tabText(index) == name:
                self.workspace_tabs.setCurrentIndex(index)
                if name == 'Code' and self.panels.panels['editor'].host is None:
                    self.editor.setFocus()
                return

    def set_workspace(self, name):
        tabs_focused = self.workspace_tabs.hasFocus()
        self.workspace_stack.setCurrentIndex(('Circuit', 'Code', 'Runner', 'Info').index(name))
        self.update_workspace_help(name)
        self.scene.set_editable(name == 'Circuit')
        self.runner_view.setInteractive(name != 'Circuit')
        self.top_splitter.setVisible(name == 'Runner')
        if name == 'Code':
            if not tabs_focused and self.panels.panels['editor'].host is None:
                self.editor.setFocus()
        self.panels.refresh()
        if hasattr(self, 'sdk_controls'):
            self.update_actions()
        self.update_property_enabled()
        if name in ('Circuit', 'Runner'):
            QTimer.singleShot(0, self.view.fit_canvas if name == 'Circuit' else self.runner_view.fit_canvas)

    def run_in_runner(self):
        self.select_workspace('Runner')
        self.send('run')

    def show_runner_panel(self, group):
        if self.current_workspace != 'Runner':
            self.select_workspace('Runner')
            (self.output_action if group == 'output' else self.inspector_action).setChecked(True)
        action = self.output_action if group == 'output' else self.inspector_action
        kind = 'output' if group == 'output' else 'tools'
        if action.isChecked():
            self.dashboard.add(kind)
        elif self.dashboard.find(kind):
            self.dashboard.remove(self.dashboard.find(kind))
        self.panels.refresh()

    def show_guide(self):
        self.select_workspace('Info')
        self.guide.show()

    def restore_preferences(self):
        try:
            if self.settings.value('version', 0, int) in (1, 2):
                preset = self.settings.value('workspace', 'Circuit')
                preset = 'Runner' if preset == 'Debug' else preset
                if preset in ('Circuit', 'Code', 'Runner', 'Info'):
                    self.select_workspace(preset)
                    self.set_workspace(preset)
                geometry = self.settings.value('geometry')
                if geometry is not None:
                    self.restoreGeometry(geometry)
                for key, splitter in [('circuit_splitter', self.circuit_splitter)]:
                    state = self.settings.value(key)
                    if state is not None:
                        splitter.restoreState(state)
                self.inspector_action.setChecked(self.settings.value('inspector', True, bool))
                self.output_action.setChecked(self.settings.value('output', True, bool))
                self.advanced_action.setChecked(self.settings.value('advanced', False, bool))
                self.guide.setVisible(self.settings.value('guide', True, bool))
            else:
                if self.project.builtin == 'micropython':
                    self.select_workspace('Code')
                else:
                    self.set_workspace('Circuit')
            size = max(9, min(24, self.settings.value('font_size', 11, int)))
            self.set_editor_font(size)
            width = self.settings.value('editor/indent_width', 4, int)
            self.editor_pane.indentation.setCurrentIndex(max(0, self.editor_pane.indentation.findData(width if width in (2,4,8) else 4)))
            self.editor_pane.pairs.setChecked(self.settings.value('editor/auto_pairs', True, bool))
            self.plotter.uart.setCurrentIndex(max(0, min(1, self.settings.value('runtime/plot_uart', 0, int))))
            self.plotter.canvas.window_ns = max(1000, min(3_600_000_000_000, self.settings.value('runtime/plot_window_ns', 5_000_000_000, int)))
            self.bus_inspector.filter.setText(self.settings.value('runtime/bus_filter', ''))
        except (TypeError, ValueError, OverflowError):
            self.reset_layout()
        from .panels import fit_on_screen
        fit_on_screen(self)
        self.panels.restore(self.settings)
        QTimer.singleShot(0, self.view.fit_canvas)

    def save_preferences(self):
        for key, value in {'version':2, 'geometry':self.saveGeometry(),
            'circuit_splitter':self.circuit_splitter.saveState(),
            'inspector':self.inspector_action.isChecked(), 'output':self.output_action.isChecked(),
            'advanced':self.advanced_action.isChecked(), 'guide':not self.guide.isHidden(),
            'font_size':self.editor.font().pointSize(),
            'editor/indent_width':self.editor.indent_width,
            'editor/auto_pairs':self.editor.auto_pairs,
            'runtime/plot_uart':self.plotter.uart.currentIndex(),
            'runtime/plot_window_ns':self.plotter.canvas.window_ns,
            'runtime/bus_filter':self.bus_inspector.filter.text()}.items():
            self.settings.setValue(key, value)
        self.settings.setValue('workspace', self.current_workspace)
        self.dashboard.save()
        self.panels.save(self.settings)
        self.settings.sync()

    def reset_layout(self):
        self.panels.dock_all()
        from .dashboard_layout import preset
        self.dashboard.load(preset(self.dashboard.default))
        self.inspector_action.setChecked(True)
        self.output_action.setChecked(True)
        self.advanced_action.setChecked(False)
        self.select_workspace('Circuit')
        self.set_workspace('Circuit')
        self.view.fit_canvas()

    def set_editor_font(self, size):
        size = max(9, min(24, size))
        for editor in (self.editor, self.serial, self.logs, self.memory_text):
            editor.setFont(QFont('monospace', size))
            editor.setStyleSheet(f'font-family: monospace; font-size: {size}pt;')
        self.editor.update_margins()

    def choose_example(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('Start a project')
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel('Choose an example, then use Run or Build / Run Python.'))
        choices = QListWidget()
        examples = [('C blink + button', self.new_project),
                    ('Pico 2 Arm direct-load C', lambda: self.replace_document(Project.for_board('pico2'))),
                    ('Pico 2 SDK blink · build required', lambda: self.replace_document(Project.pico2_sdk())),
                    ('Pico 2 SDK UART · build required', lambda: self.replace_document(Project.pico2_sdk(uart=True))),
                    ('MicroPython · UART REPL', self.new_micropython),
                    ('Pico 2 MicroPython · Arm UART REPL', lambda: self.new_micropython('pico2')),
                    ('C OLED + plotter dashboard', lambda: self.new_dashboard()),
                    ('MicroPython OLED + plotter dashboard', lambda: self.new_dashboard(True)),
                    ('Peripheral workbench', self.new_workbench), ('PIO blink', self.new_pio_blink),
                    ('DMA to PIO', self.new_dma_pio), ('Two cores', self.new_multicore),
                    ('Pico SDK C blink', self.new_sdk), ('Real ROM boot blink', self.new_rom)]
        choices.addItems([title for title, _ in examples])
        choices.setCurrentRow(0)
        choices.setAccessibleName('Example projects')
        example_help = ('Choose a starter circuit and source program. C blink, buses, PIO, DMA and two-core demos include compiled firmware, so they can run without a compiler.\n\n'
                        'Pico 2 Arm creates a direct-load C project. Press F7 to build with ARM GCC, then F5 to run its GPIO25/timer/UART starter. '
                        'Pico 2 SDK examples use the SDK 2.2.0 shortcut with upstream GPIO and VFP/DCP math defaults. SDK setup and ARM GCC are required. '
                        'Both Arm cores, PIO, DMA, common peripherals, SAU/MPU protection and ordinary A2 flash boot are available. '
                        'Pico 2 MicroPython includes a separate Arm UART firmware with GPIO, ADC, time and persistent files; prepare the A2 ROM first. USB and Python threads are disabled.\n\n'
                        'Pico ROM projects need B2; Pico 2 ROM projects need A2. Editing C requires ARM GCC; SDK C builds also need the SDK tools.\n\n'
                        'Opening a starter replaces the current project after the normal save and modified-flash checks. '
                        'Open starts the selected example; Cancel keeps your current work. Ctrl+S saves the new project in a folder.')
        set_help(choices, 'Starter examples', example_help)
        add_help(layout, 'Starter examples', example_help, parent=dialog)
        install_context_help(dialog, 'Starter examples', example_help)
        layout.addWidget(choices)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Open | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        choices.itemDoubleClicked.connect(lambda _: dialog.accept())
        choices.itemActivated.connect(lambda _: dialog.accept())
        layout.addWidget(buttons)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            examples[choices.currentRow()][1]()

    def update_component_help(self, *_):
        title, text = COMPONENTS[self.part_kind.currentData()]
        set_help(self.component_help_button, title, text)

    def update_workspace_help(self, name):
        title, text = WORKSPACES[name]
        set_help(self.view_help_button, title, text)
        set_help(self, title, text)

    def setup_action_help(self):
        topics = {
            'Save all project files': CONTROLS['save'],
            'Save project as…': ('Save project in another folder', CONTROLS['save'][1]),
            'Open project…': ('Open a saved project',
                'Choose a circuit.json or older standalone project JSON. The app restores its circuit, settings and source. '
                'For a project folder, File → Open project folder selects the directory instead. Unsaved changes are offered Save, Discard or Cancel.'),
            'Open project folder…': ('Open a project folder',
                'Select the folder containing circuit.json. The app reads the project’s separate source file, including edits made in another editor. '
                'Opening a folder restores the saved firmware; use F7 to build edited source. This is separate from importing a Pico SDK CMake source tree.'),
            'Open Pico SDK project…': ('Open a Pico SDK source tree',
                'Choose a CMake source directory containing CMakeLists.txt. Attaching it preserves the circuit and current firmware. '
                'Configure discovers executable targets; then select a target/source and use F7 to build. Setup requires the supported SDK and compiler tools.'),
            'Open source…': ('Open source in the editor',
                'Load a C or Python host file into the editor after resolving unsaved changes. Use a MicroPython project for .py files and a C project for C sources. '
                'Opening source alone does not compile or replace the loaded firmware. Use F7 when ready.'),
            'Save source': ('Save the current source file',
                'Write the editor text to a host source file. In an imported SDK project this writes the active project file with an external-change check. '
                'For a single-file project you can choose the destination filename. Ctrl+S saves the whole project folder. '
                'Files in the simulated Pico require Save to Pico or flash export separately.'),
            'Save source as…': ('Save source as another host file',
                'Choose a .c or .py file for the editor text. In an imported SDK project this exports a copy and preserves the original file binding. '
                'This does not compile the source, save the whole circuit, or write a file into the simulated Pico. Ctrl+S saves the project folder.'),
            'Load firmware ELF / UF2…': ('Load compiled firmware',
                'Select an already built firmware image. Choose the file-dialog startup filter to match it: direct-load ELF, SDK ELF shortcut, or ROM boot with a compatible UF2, flash binary or ELF. '
                'ROM boot requires the prepared B2 (Pico) or A2 (Pico 2) ROM. Loading replaces the running image after modified-flash checks; the source buffer is preserved.'),
            'Select boot ROM…': ('Select the target boot ROM',
                'Choose the official RP2040 B2 or RP2350 A2 ROM binary matching the selected board. The app checks its hash; arbitrary ROM versions are rejected. '
                'Bundled direct-load C examples do not require this ROM. Help → ROM and compiler setup describes preparation.'),
            'Export flash image…': ('Export runtime flash',
                'Save the simulated chip’s flash bytes as a host binary. This preserves MicroPython filesystem changes and firmware flash programming. '
                'Project/source saving is separate and does not capture those runtime files. The export is a flash image, not a snapshot of CPU registers or RAM.'),
            'Export input recording…': ('Export recorded inputs',
                'Save a JSON recording of external simulation inputs with virtual timestamps, for later deterministic replay through the CLI. '
                'It records inputs rather than the source program, circuit or a CPU/RAM snapshot. Save those project files separately.'),
            'Advanced execution controls': ('Show advanced execution controls',
                'Show functional clock and Run N instruction controls in Runner. Showing these fields does not reset the chip. '
                'Clock Apply + Reset commits a clock change and restarts execution; Run N executes a bounded instruction count.'),
            'Reset layout': ('Reset panel layout',
                'Dock floating panels back, restore a usable Circuit view, and hide advanced execution fields. '
                'Source, circuit contents, UART output and chip execution state are preserved. This is different from resetting the chip.'),
        }
        for action in self.session_actions:
            topic = topics.get(action.text())
            if topic:
                set_help(action, *topic)
        for action, title, summary in (
            (self.run_action, 'Run or resume firmware', 'Start or resume the loaded program on the simulated chip. F5 opens Runner.'),
            (self.pause_action, 'Pause execution', 'Pause both cores with F6 and inspect their current registers and memory without restarting.'),
            (self.step_action, 'Step one machine instruction', 'F10 advances one instruction on the next runnable core, rather than one C source line.'),
            (self.reset_action, 'Reset the loaded program', 'Restart the loaded program from its startup state. The editor and circuit design remain available.')):
            set_help(action, title, summary + '\n\n' + CONTROLS['execution'][1])
        set_help(self.inspector_choice, 'Runtime inspector',
                 'Choose CPU0, Memory, I/O, PIO, DMA or Cores. These tools inspect the same running chip; changing tools does not reset execution. '
                 'The nearby ? explains the selected inspector. Pause with F6 for a stable state or use F10 to advance one instruction.')
        set_help(self.project_details, *WORKSPACES['Info'])
        set_help(self.logs, 'Build output and application logs',
                 'Read compiler, SDK configuration and application diagnostics here. A failed build keeps the previously loaded program. '
                 'Problems in Code can navigate matching compiler diagnostics to source. Runtime UART text and Python exceptions are shown in Runner → Serial. '
                 'Clearing this text changes the display only; it does not clear the chip or fix an error.')
        for key, widget in (('Circuit', self.circuit_splitter), ('Code', self.code_page),
                            ('Runner', self.runner_page), ('Info', self.info_page)):
            set_help(widget, *WORKSPACES[key])

    def show_setup(self):
        from PySide6.QtWidgets import QMessageBox
        QMessageBox.information(self, 'ROM and compiler setup',
            'Bundled Pico C demos run without a compiler. ROM startup requires a local ROM matching the board.\n\n'
            'Pico / RP2040 B2:\n.venv/bin/python tools/prepare_bootrom.py\n\n'
            'Pico 2 / RP2350 A2:\n.venv/bin/python tools/prepare_rp2350_bootrom.py\n\n'
            'Select an existing ROM through File → Select boot ROM. C editor builds need ARM GCC; SDK projects also need the pinned SDK.\n\n'
            'See docs/boot.md, docs/rp2350-phase7.md and docs/sdk-startup.md. Setup never downloads automatically.')
