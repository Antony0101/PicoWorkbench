"""Document editing and asynchronous application commands for the desktop."""
from copy import deepcopy
from pathlib import Path
import re

from PySide6.QtCore import QThread, QTimer, Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QApplication, QFileDialog, QMessageBox,
                              QListWidgetItem, QLineEdit, QPlainTextEdit)

from .. import demo
from ..project import Component, Project
from .document import CircuitHistory, fingerprint
from .help import ask_text
from .help_content import CONTROLS


class Workflow:
    def start_stepping(self):
        self.select_workspace('Runner')
        if self.execution_mode == 'step':
            self.send('reset')
        else:
            self.execution_mode_combo.setCurrentIndex(1)

    def change_execution_mode(self, index):
        if not hasattr(self, 'worker') or self.busy or self.build_thread is not None or self.files_busy:
            return
        mode = self.execution_mode_combo.itemData(index)
        if mode == self.execution_mode:
            return
        self._after_load_run = False
        def changed(ok):
            if ok:
                self.select_workspace('Runner')
                self.statusBar().showMessage('Step mode: paused at the beginning. F10 advances one instruction.'
                    if mode == 'step' else 'Normal mode: F5 resumes execution.', 7000)
            else:
                self.execution_mode_combo.blockSignals(True)
                self.execution_mode_combo.setCurrentIndex(self.execution_mode_combo.findData(self.execution_mode))
                self.execution_mode_combo.blockSignals(False)
        self.request('execution_mode', changed, mode=mode)

    def text_undo_target(self):
        focus = QApplication.focusWidget()
        if hasattr(self, 'panels') and not self.panels.owns_widget(focus):
            return None
        return focus if isinstance(focus, (QLineEdit, QPlainTextEdit)) and not focus.isReadOnly() else None

    def circuit_undo_target(self):
        focus = QApplication.focusWidget()
        return self.scene.editable and focus is not None and (focus is self.view or self.view.isAncestorOf(focus) or
                                      focus is self.properties_panel or self.properties_panel.isAncestorOf(focus))

    @property
    def circuit_pending(self):
        return fingerprint(self.project, circuit=True) != self.applied

    @property
    def document_dirty(self):
        return (bool(self.checks.pending) or fingerprint(self.project, self.editor.toPlainText()) != self.saved_document or
                any(c.sd and c.sd.media.temporary and c.sd.media.changed for c in self.project.components))

    @property
    def startup_pending(self):
        return self.project.build_mode != self.project.startup

    def change_build_mode(self, index):
        if self._loading_document:
            return
        mode = self.startup_combo.itemData(index)
        if mode not in self.project.target.startup_modes:
            self.error('This target currently supports direct-load C only.')
            self.update_actions()
            return
        if self.project.sdk_project and mode == 'direct':
            self.error('Imported Pico SDK projects use SDK shortcut or ROM startup.')
            self.update_actions()
            return
        if (mode not in ('direct', 'rom', 'sdk') or self.running or self.busy or
                getattr(self, 'files_busy', False) or self.build_thread is not None or
                self.project.builtin == 'micropython'):
            self.update_actions()
            return
        if mode == 'rom':
            from ..images import bootrom
            try:
                bootrom(self.project.resolve(self.project.bootrom) if self.project.bootrom else None,target=self.project.target)
            except (OSError, ValueError, RuntimeError) as error:
                self.error(str(error))
                self.update_actions()
                return
        self.project.build_startup = None if mode == self.project.startup else mode
        self.document_changed()
        description = ('Freestanding C requires vectors and reset_handler.' if mode == 'direct' else
                       'Pico SDK C requires main(); ROM boot executes the pinned ROM for the selected chip.' if mode == 'rom' else
                       'Pico SDK C requires main(); SDK shortcut skips ROM and boot2.')
        self.logs.appendPlainText(description + ' Press F7 to build and load. Source text is preserved.')

    def document_changed(self):
        if self._loading_document:
            return
        if hasattr(self, 'source_sync'):
            self.source_sync.refresh()
        dirty = self.document_dirty
        self.setWindowTitle(f'{self.project.name}{" *" if dirty else ""} — PicoWorkbench')
        self.brand.setText('PICO 2 LAB' if self.project.board == 'pico2' else 'RP2040 LAB')
        self.panels.update_titles()
        self.project_label.setText(self.project.name + (' *' if dirty else ''))
        self.project_label.setToolTip(str(self.project.path or 'Project has not been saved'))
        overview = (f'{self.project.name}\n\n'
                    f'Project folder: {self.project.path.parent if self.project.path else "Not saved yet"}\n'
                    f'Board: {self.project.target.display_name} / {self.project.target.chip.upper()}\n'
                    f'Arm profile: {self.project.target.arm_profile}\n'
                    f'Memory: {self.project.target.ram_size // 1024} KiB SRAM, {self.project.target.flash_size // (1024 * 1024)} MiB flash\n'
                    f'Source: {self.project.resolve(self.project.source) if self.project.source else "Editor buffer"}\n'
                    f'Firmware: {self.project.resolve(self.project.firmware) if self.project.firmware else self.project.builtin}\n'
                    f'Startup: {self.project.startup}\n'
                    f'Components: {len(self.project.components)}\nConnections: {len(self.project.wires)}\n'
                    f'Functional CPU clock: {self.project.clock_hz:,} Hz')
        if self.project.sdk_project:
            overview += f'\nPico SDK project: {self.project.resolve(self.project.sdk_project.root)}'
        if self.project.builtin == 'micropython':
            metadata=demo.provenance(board=self.project.board)
            overview += f'\nMicroPython {metadata["version"]} · UART REPL\nRuntime UF2 SHA256: {metadata["uf2_sha256"]}'
            if self.project.board == 'pico2':
                overview += '\nA2 ROM · Arm Secure · USB/threads disabled\n3 MiB persistent filesystem; Export flash to preserve device files'
        self.project_details.setPlainText(overview)
        self.clock_spin.setMaximum(self.project.target.max_clock_hz)
        python = self.project.builtin == 'micropython'
        language = 'python' if python else 'c'
        device = getattr(self, 'device_source_path', None)
        origin = 'Pico:' + device if device else self.source_path
        saved = self.device_source_saved if device else self.source_saved
        self.editor_pane.update_document(origin, language, saved != self.editor.toPlainText())
        self.assistance.set_context(language, self.project.build_mode, self.source_path)
        self.build_action.setText('Run Python' if python else 'Build + Load')
        if self.loaded_source != self.editor.toPlainText():
            self.editor.set_execution(0)
        self.refresh_breakpoints()
        self.update_actions()
        if hasattr(self, '_runtime_packet'):
            self.dashboard.redraw()
            self.files_panel.display({**self._runtime_packet, 'reset': False})

    def update_actions(self):
        self.update_sdk_enabled()
        pending = self.circuit_pending
        mode_pending = self.startup_pending
        supported = self.project.target.execution_supported
        loaded = bool(supported and self.state and self.state.loaded)
        files_busy = getattr(self, 'files_busy', False)
        idle = not self.running and not self.busy and not files_busy
        self.trace_action.setText('Load project Python firmware…' if getattr(self, '_runtime_packet', {}).get('python_tracing')
                                  else 'Load Python tracing firmware…')
        self.trace_action.setEnabled(idle and supported and self.project.builtin == 'micropython'
                                     and self.build_thread is None and not pending and self.project.startup == 'rom')
        stepping = self.execution_mode == 'step'
        self.editor.setReadOnly(self.busy)
        if stepping and self.step_action in self.simulation_toolbar.actions():
            self.simulation_toolbar.removeAction(self.step_action)
        elif not stepping and self.step_action not in self.simulation_toolbar.actions():
            self.simulation_toolbar.insertAction(self.reset_action, self.step_action)
        self.run_action.setText(('Apply + Step' if pending else 'Step') if stepping else ('Apply + Run' if pending else '▶ Run'))
        mode_enabled = supported and not self.busy and not files_busy and self.build_thread is None and not mode_pending
        self.execution_mode_combo.setEnabled(mode_enabled)
        self.normal_mode_action.setEnabled(mode_enabled)
        self.step_mode_action.setEnabled(mode_enabled)
        self.run_action.setEnabled(idle and loaded and not mode_pending)
        self.reset_action.setEnabled(loaded and not self.busy and not files_busy and not mode_pending)
        self.pause_action.setEnabled(self.running and not files_busy)
        self.step_action.setEnabled(idle and loaded and not pending and not mode_pending)
        self.apply_action.setEnabled(idle and loaded and pending)
        self.run_n_button.setEnabled(idle and loaded and not pending and not mode_pending and not stepping)
        self.clock_button.setEnabled(idle and loaded and not pending and not mode_pending)
        self.clock_spin.setEnabled(idle and not pending and supported)
        self.instruction_spin.setEnabled(idle and not pending and supported)
        designing = self.current_workspace == 'Circuit'
        self.add_part_button.setEnabled(idle and designing)
        self.part_kind.setEnabled(idle and designing)
        self.scene.running = not idle
        self.scene.set_editable(designing)
        if designing and self.scene.pending is None:
            self.connection_status.setText('Simulation running · press F6 to pause before editing' if self.running else
                'Connections changed · Apply circuit + Reset before execution' if pending else
                'Logical GPIOs · click two ports to connect them')
        self.apply_action.setToolTip('Apply staged wiring/settings and restart execution. CPU/RAM and breakpoints reset; ROM flash files are retained.')
        self.build_action.setEnabled(supported and not self.busy and not files_busy and self.build_thread is None and
                                     not (stepping and self.project.builtin == 'micropython'))
        self.startup_combo.blockSignals(True)
        self.startup_combo.setCurrentIndex(self.startup_combo.findData(self.project.build_mode))
        self.startup_combo.blockSignals(False)
        self.startup_combo.setEnabled(supported and idle and self.build_thread is None and self.project.builtin != 'micropython')
        model = self.startup_combo.model()
        for i in range(self.startup_combo.count()):
            model.item(i).setEnabled(self.startup_combo.itemData(i) in self.project.target.startup_modes)
        self.serial_input.setEnabled(supported)
        self.serial_send_button.setEnabled(supported and not self.busy)
        for slider, _, _ in self.adc_sliders:
            slider.setEnabled(supported)
        if hasattr(self, 'memory_address'):
            self.memory_address.setEnabled(supported)
        self.startup_combo.setToolTip('Startup for the next F7 build. Changing it preserves source and the loaded program until a build succeeds. MicroPython uses ROM boot.')
        target = self.text_undo_target()
        editing = target is not None
        document = target.document() if isinstance(target, QPlainTextEdit) else target
        circuit = self.circuit_undo_target()
        self.undo_action.setEnabled(not self.busy and (document.isUndoAvailable() if editing else circuit and not self.running and self.history.index > 0))
        self.redo_action.setEnabled(not self.busy and (document.isRedoAvailable() if editing else circuit and not self.running and self.history.index < len(self.history.entries)))
        self.undo_action.setText('Undo typing' if editing else 'Undo circuit')
        self.redo_action.setText('Redo typing' if editing else 'Redo circuit')
        if not editing and self.history.index:
            self.undo_action.setText('Undo ' + self.history.entries[self.history.index - 1][0])
        if not editing and self.history.index < len(self.history.entries):
            self.redo_action.setText('Redo ' + self.history.entries[self.history.index][0])
        if hasattr(self, 'connect_button'):
            for widget in (self.connect_button, self.disconnect_button):
                widget.setEnabled(idle and designing)
            self.update_property_enabled()
        if self.busy:
            phase = 'Applying / loading'
        elif self.build_thread is not None:
            phase = 'Building'
        elif getattr(self, 'python_status', '') in ('boot', 'enter', 'upload'):
            phase = 'Uploading Python'
        elif self.running:
            phase = 'Running'
        elif getattr(self, 'python_status', '') == 'finished':
            phase = 'Finished'
        elif getattr(self, 'python_status', '') == 'error':
            phase = 'Python error'
        elif self.state and self.state.stop.name == 'FAULT':
            phase = 'Fault'
        else:
            phase = 'Step mode · paused' if stepping else 'Paused'
        if mode_pending:
            title = self.startup_combo.currentText()
            difference = f'{title} selected · F7 to build and load'
        elif pending:
            difference = 'Circuit pending · Apply restarts execution'
        elif self.editor.toPlainText() != self.loaded_source:
            difference = 'Edited — upload required' if self.project.builtin == 'micropython' else 'Edited — rebuild required'
        else:
            difference = 'Source matches last upload' if self.project.builtin == 'micropython' else 'Source matches loaded program'
        if self.loaded_source is None and not pending and not mode_pending:
            difference = 'Python source not uploaded' if self.project.builtin == 'micropython' else 'Source not associated with loaded firmware'
        name = Path(self.loaded_name).name
        self.identity_label.setText(f'{phase} · {name} · {difference}')
        self.identity_label.setToolTip(self.loaded_name + '\n' + difference)
        if self.project.sdk_project:
            manifest = getattr(self, 'loaded_manifest', None)
            matches = manifest and getattr(self, 'sdk_inputs_current', False) and self.source_path and manifest.matches(self.source_path, self.editor.toPlainText())
            self.identity_label.setText(f'{phase} · {name} · ' + ('Source matches loaded build' if matches else 'Build required for current source'))
        if not supported:
            self.identity_label.setText(f'{self.project.target.display_name} · project editing · execution requires Phase 2')

    def request(self, name, callback, **fields):
        self.request_number += 1
        number = self.request_number
        self.callbacks[number] = callback
        if name in ('project', 'load', 'clock', 'inspect_flash', 'execution_mode'):
            self.busy = True
            self.busy_request = number
        self.dispatch.emit({'name': name, 'request': number, **fields})
        self.update_actions()

    @Slot(object)
    def command_completed(self, result):
        if result['request'] == getattr(self, 'busy_request', None):
            self.busy = False
        callback = self.callbacks.pop(result['request'], None)
        if callback:
            callback(result['ok'])
        if result['ok'] and self._after_load_run and not self.busy:
            self._after_load_run = False
            self.send('run')
        elif not result['ok']:
            self._after_load_run = False
        self.document_changed()

    def send(self, name, **fields):
        if name == 'run' and self.busy:
            self._after_load_run = True
            return
        if name in ('run', 'step', 'run_instructions', 'reset') and self.startup_pending:
            self.error('Startup changed. Press F7 to build and load matching firmware, or restore the loaded startup mode.')
            return
        if name == 'run':
            if self.circuit_pending:
                self.apply_circuit(run=True)
                return
        if name == 'clock':
            def changed(ok):
                if ok:
                    self.project.clock_hz = fields['hz']
                    self.clear_breakpoints()
            self.request(name, changed, discard_flash=self.discard_flash, **fields)
            self.discard_flash = False
            return
        if name in ('step', 'run_instructions') and self.circuit_pending:
            self.error('Apply the pending circuit before stepping or running an instruction limit.')
            return
        self.dispatch.emit({'name': name, **fields})

    def apply_circuit(self, checked=False, *, run=False):
        if self.running or self.busy:
            return
        def applied(ok):
            if ok:
                self.clear_breakpoints()
                self.fault_banner.hide()
                if run:
                    self.send('run')
        self.request('project', applied, project=deepcopy(self.project), preserve=True,
                     discard_flash=self.discard_flash)
        self.discard_flash = False

    def edit_circuit(self, change, title):
        if not self.scene.editable or self.running or self.busy:
            return
        try:
            if self.history.commit(self.project, change, title):
                self.refresh_circuit()
        except (ValueError, KeyError, StopIteration) as error:
            self.error(str(error))

    def refresh_circuit(self):
        selected = {item.data(0) for item in self.scene.selectedItems() if item.data(0) in self.scene.parts}
        self.scene.set_project(self.project)
        self.connection_status.setText('Logical GPIOs · Apply pending circuit changes before execution')
        self.scene.running = self.running
        self.refresh_properties()
        for key in selected:
            if key in self.scene.parts:
                self.scene.parts[key].setSelected(True)
        for key, part in self.scene.parts.items():
            if key in getattr(self, '_display_frames', {}):
                part.display_frame = self._display_frames[key]
                part.update()
        self.document_changed()

    def undo(self):
        if self.busy:
            return
        target = self.text_undo_target()
        if target is not None:
            target.undo()
        elif self.circuit_undo_target() and not self.running and not self.busy:
            self.history.undo(self.project)
            self.refresh_circuit()

    def redo(self):
        if self.busy:
            return
        target = self.text_undo_target()
        if target is not None:
            target.redo()
        elif self.circuit_undo_target() and not self.running and not self.busy:
            self.history.redo(self.project)
            self.refresh_circuit()

    def add_part(self, checked=False, *, kind=None, x=None, y=None):
        kind = kind or self.part_kind.currentData()
        def add(project):
            ids = {component.id for component in project.components}
            index = 1
            while f'{kind}{index}' in ids:
                index += 1
            project.components.append(Component(f'{kind}{index}', kind, 650 if x is None else x,
                                                110 + 110 * (len(ids) % 5) if y is None else y))
        self.edit_circuit(add, 'add component')
        if kind == 'sdcard' and self.project.components and self.project.components[-1].sd:
            self.select_component(self.project.components[-1].id)

    def add_wire(self, a, b):
        if a == b or any(set((a, b)) == set(wire) for wire in self.project.wires):
            return
        self.edit_circuit(lambda project: project.wires.append((a, b)), 'connect wire')

    def disconnect_port(self, endpoint):
        self.edit_circuit(lambda project: setattr(project, 'wires', [wire for wire in project.wires if endpoint not in wire]),
                          'disconnect port')

    def move_part(self, key, x, y):
        positions = {key: (part.pos().x(), part.pos().y()) for key, part in self.scene.parts.items()}
        positions[key] = (x, y)
        def move(project):
            for component in project.components:
                component.x, component.y = positions[component.id]
        self.edit_circuit(move, 'move component')

    def nudge_selected(self, dx, dy):
        keys = {item.data(0) for item in self.scene.selectedItems()}
        if not keys:
            keys = {self.component_choice.currentText()}
        def move(project):
            for component in project.components:
                if component.id in keys:
                    component.x += dx
                    component.y += dy
        self.edit_circuit(move, 'move component')
        for key in keys:
            if key in self.scene.parts:
                self.scene.parts[key].setSelected(True)

    def duplicate_selected(self):
        keys = {item.data(0) for item in self.scene.selectedItems()}
        def duplicate(project):
            replacements = {}
            ids = {component.id for component in project.components}
            for component in list(project.components):
                if component.id not in keys:
                    continue
                new = deepcopy(component)
                if new.sd:
                    from ..sd_storage import SDConfig
                    new.sd = SDConfig(new.sd.size_mib, inserted=new.sd.inserted, write_protected=new.sd.write_protected)
                number = 1
                while f'{component.kind}{number}' in ids:
                    number += 1
                new.id = f'{component.kind}{number}'
                ids.add(new.id)
                replacements[component.id] = new.id
                new.x += 32
                new.y += 32
                project.components.append(new)
            for a, b in list(project.wires):
                ka, pa = a.split(':')
                kb, pb = b.split(':')
                if ka in replacements and kb in replacements:
                    project.wires.append((replacements[ka] + ':' + pa, replacements[kb] + ':' + pb))
        self.edit_circuit(duplicate, 'duplicate components')

    def delete_selected(self):
        selected = {item.data(0) for item in self.scene.selectedItems()}
        deleted = {key for key in selected if key in self.scene.parts}
        wires = {int(key.split(':')[1]) for key in selected if isinstance(key, str) and key.startswith('wire:')}
        for c in self.project.components:
            if c.id in deleted and c.sd and c.sd.media.changed and c.sd.media.temporary:
                self.logs.appendPlainText(f'Removed SD image retained at {c.sd.media.path}')
        def remove(project):
            project.components = [component for component in project.components if component.id not in deleted]
            project.wires = [wire for index, wire in enumerate(project.wires) if index not in wires and
                             not any(endpoint.split(':')[0] in deleted for endpoint in wire)]
        self.edit_circuit(remove, 'delete selection')

    def edit_part(self, key):
        if not self.scene.editable or self.running or self.busy:
            return
        component = next((component for component in self.project.components if component.id == key), None)
        if component is None:
            return
        sensor = component.kind in ('i2c_sensor', 'ssd1306')
        value, accepted = ask_text(self, 'I²C sensor' if sensor else 'Component label',
            'Device address (hex or decimal)' if sensor else 'Label',
            text=f'0x{component.address:02x}' if sensor else component.label,
            help_title='I²C device address' if sensor else 'Component label',
            help_text=CONTROLS['i2c' if sensor else 'label'][1])
        if accepted:
            try:
                value = int(value, 0) if sensor else value[:256]
                def change(project):
                    item = next(item for item in project.components if item.id == key)
                    setattr(item, 'address' if sensor else 'label', value)
                self.edit_circuit(change, 'edit component')
            except ValueError:
                self.error('I²C address must be between 0x08 and 0x77')

    def confirm_unsaved(self):
        if not self.document_dirty:
            return True
        cards = [str(c.sd.media.path) for c in self.project.components
                 if c.sd and c.sd.media.temporary and c.sd.media.changed]
        message = 'The source buffer and circuit have unsaved project changes.'
        if cards:
            message = 'Save to keep modified SD cards with this project. Temporary files can be lost on reboot.\n' + '\n'.join(cards)
        if self.checks.pending:
            message = 'Save the project to keep your verification suites and expected data.' + ('\n' + message if cards else '')
        choice = QMessageBox.warning(self, 'Save project changes?', message,
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        return self.save_project() if choice == QMessageBox.StandardButton.Save else choice == QMessageBox.StandardButton.Discard

    def confirm_flash(self, continuation):
        # Pause and inspect in queue order; do not trust a stale running snapshot.
        self.dispatch.emit({'name':'pause'})
        def inspected(ok):
            if not ok:
                return
            if not self.flash_dirty:
                continuation()
                return
            choice = QMessageBox.warning(self, 'Runtime flash has changed',
                'Files/programmed flash are separate from project JSON. Save exports the full flash image; Discard allows replacement.',
                QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if choice == QMessageBox.StandardButton.Discard:
                self.discard_flash = True
                continuation()
            elif choice == QMessageBox.StandardButton.Save:
                self.export_flash(lambda saved: continuation() if saved else None)
        self.request('inspect_flash', inspected)

    def replace_document(self, project, text=None, *, mark_dirty=False):
        if self.busy or self.build_thread is not None or not self.confirm_unsaved():
            return
        text = text if text is not None else project.source_text if project.source_text is not None else demo.source(project.builtin, target=project.target) if project.builtin else ''
        def replace():
            def loaded(ok):
                if not ok:
                    return
                self.dashboard.save()
                self._loading_document = True
                self.project = project
                self.checks.bind(project)
                if hasattr(self, 'sdk_generation'):
                    self.invalidate_sdk()
                self.source_path = project.resolve(project.source).resolve() if project.source else None
                self.device_source_path = self.device_source_saved = None
                self.editor.setPlainText(text)
                try:
                    self.source_saved = self.source_path.read_text() if self.source_path else text
                except (OSError, UnicodeError):
                    self.source_saved = None
                if self.source_path and self.source_path.is_file():
                    from ..sdk_projects import digest
                    self.sdk_disk_hash = digest(self.source_path)
                    if self.source_saved != text:
                        self.sdk_disk_hash = None
                self.history = CircuitHistory()
                self.saved_document = None if mark_dirty else fingerprint(project, text)
                self._loading_document = False
                self.clear_breakpoints()
                self.clock_spin.setMaximum(project.target.max_clock_hz)
                self.clock_spin.setValue(project.clock_hz)
                self._read_symbols(project.resolve(project.firmware) if project.firmware else None)
                self.dashboard.restore_project()
                self.refresh_circuit()
                self.refresh_sdk_controls()
                self.document_changed()
                self.fault_banner.hide()
                self.recovery.hide()
                if project.builtin == 'micropython':
                    self.panels.reveal('editor')
                elif project.builtin in ('pio_blink', 'dma_pio', 'multicore'):
                    self.inspector.setCurrentWidget({'pio_blink': self.pio_inspector, 'dma_pio': self.dma_inspector,
                                                     'multicore': self.cores_inspector}[project.builtin])
                    self.select_workspace('Runner')
            self.request('project', loaded, project=deepcopy(project), source=text,
                         discard_flash=self.discard_flash)
            self.discard_flash = False
        self.confirm_flash(replace)

    def new_project(self): self.replace_document(Project.demo())

    def new_board_project(self):
        from .targets import choose_target
        target = choose_target(self, 'New project')
        if target:
            self.replace_document(Project.for_board(target.board))

    def change_board(self):
        if self.busy or self.build_thread is not None or getattr(self, 'files_busy', False):
            return
        from .targets import choose_target
        from ..targets import starter_source
        target = choose_target(self, 'Project board', self.project.board)
        if target is None or target == self.project.target:
            return
        candidate = deepcopy(self.project)
        candidate.board, candidate.arm_profile = target.board, target.arm_profile
        candidate.firmware = candidate.linker = candidate.bootrom = ''
        candidate.sdk_project = None
        candidate.startup, candidate.build_startup = 'direct', None
        candidate.builtin = '' if target.native_id == 1 else 'blink'
        text = self.editor.toPlainText()
        # Retain authored source; replace untouched bundled starters with a
        # matching starter so their MMIO addresses never silently cross chips.
        if self.project.builtin == 'micropython':
            candidate.builtin = 'micropython'
            candidate.startup = 'rom'
            if text == demo.source('micropython', target=self.project.target):
                text = demo.source('micropython', target=target)
        elif self.project.builtin and text == demo.source(self.project.builtin, target=self.project.target):
            text = starter_source(target)
        candidate.source_text = text
        self.replace_document(candidate, text, mark_dirty=True)
    def new_workbench(self): self.replace_document(Project.workbench())
    def new_pio_blink(self): self.replace_document(Project.pio_blink())
    def new_dma_pio(self): self.replace_document(Project.dma_pio())
    def new_multicore(self): self.replace_document(Project.multicore())
    def new_sdk(self, name='sdk_blink'): self.replace_document(Project.sdk_blink() if name == 'sdk_blink' else Project.sdk_uart())

    def rom_project(self, project):
        project.bootrom = str(self.project.resolve(self.project.bootrom)) if self.project.bootrom and project.target == self.project.target else ''
        self.replace_document(project)

    def new_rom(self, flash_test=False): self.rom_project(Project.rom_flash() if flash_test else Project.rom_blink())
    def new_micropython(self, board='pico'): self.rom_project(Project.micropython(board))

    def new_dashboard(self, python=False):
        project = Project.dashboard(python)
        self.rom_project(project) if python else self.replace_document(project)

    def select_bootrom(self):
        revision='RP2350 A2' if self.project.target.native_id==1 else 'RP2040 B2'
        name, _ = QFileDialog.getOpenFileName(self, f'Select official {revision} boot ROM', '', 'ROM binary (*.bin)')
        if name:
            from ..images import bootrom
            try:
                bootrom(Path(name),target=self.project.target)
                self.project.bootrom = str(Path(name).resolve())
                self.document_changed()
            except (OSError, ValueError) as error:
                self.error(str(error))

    def open_project(self):
        name, _ = QFileDialog.getOpenFileName(self, 'Open project', '', 'Circuit projects (*.json)')
        if name:
            self.open_project_path(Path(name))

    def open_project_folder(self):
        name = QFileDialog.getExistingDirectory(self, 'Open project folder')
        if name:
            self.open_project_path(Path(name))

    def open_project_path(self, path):
        try:
            project = Project.open_location(path)
            if project.folder_project and project.source:
                text = project.resolve(project.source).read_text()
            else:
                text = project.source_text if project.source_text is not None else project.resolve(project.source).read_text() if project.source and project.resolve(project.source).is_file() else '' if project.sdk_project else demo.source(project.builtin, target=project.target)
            self.replace_document(project, text, mark_dirty=not project.path.exists())
        except (OSError, ValueError) as error:
            self.error(str(error))

    def save_project(self, *, save_as=False):
        if self.build_thread is not None:
            self.error('Finish the build before saving project files.')
            return False
        if self.project.folder_project and self.project.path and not save_as:
            folder = self.project.path.parent
        else:
            initial = (self.project.path.parent if self.project.path else
                       self.project.resolve(self.project.sdk_project.root) if self.project.sdk_project else Path.cwd())
            name = QFileDialog.getExistingDirectory(self, 'Save all project files in folder', str(initial))
            if not name:
                return False
            folder = Path(name).resolve()
            destination = folder / 'circuit.json'
            if destination.exists() and destination != self.project.path:
                answer = QMessageBox.question(self, 'Replace saved project?',
                    'This folder already contains a circuit.json. Replace its saved project files?',
                    QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel)
                if answer != QMessageBox.StandardButton.Save:
                    return False
        try:
            from ..project_files import save_folder
            from ..sdk_projects import digest
            old_root = self.project.resolve(self.project.sdk_project.root).resolve() if self.project.sdk_project else None
            # Protect disk edits when updating the active source in place.
            if old_root is not None:
                in_place = old_root == folder
            else:
                in_place = bool(self.project.folder_project and self.project.path and self.project.path.parent == folder or
                                self.source_path and self.source_path == folder / self.source_path.name)
            if in_place and self.source_path and self.source_path.is_file():
                changed = (digest(self.source_path) != self.sdk_disk_hash if self.project.sdk_project else
                           self.source_path.read_text() != self.source_saved)
                if changed:
                    raise ValueError('The source changed on disk. Reopen it or use Save project as… to keep a copy.')
            applied = not self.circuit_pending
            text = self.editor.toPlainText()
            project = save_folder(self.project, folder, text, checks=self.checks)
            self.project = project
            self.dashboard.project_key = self.dashboard.key()
            self.dashboard.refresh_checks(saved=True)
            self.scene.project = project
            self.source_path = project.resolve(project.source).resolve() if project.source else None
            self.source_saved = text
            self.device_source_path = self.device_source_saved = None
            self.sdk_disk_hash = digest(self.source_path) if self.source_path else None
            if old_root is not None and old_root != folder:
                self.invalidate_sdk()
            self.refresh_sdk_controls()
            if applied:
                self.applied = fingerprint(project, circuit=True)
            self.saved_document = fingerprint(project, text)
            self.document_changed()
            self.statusBar().showMessage(f'Saved project files in {folder}', 5000)
            return True
        except (OSError, ValueError) as error:
            self.error(str(error))
            return False

    def save_project_as(self):
        return self.save_project(save_as=True)

    def reload_source(self):
        return self.source_sync.reload()

    def open_source(self):
        filters = 'Project source (*.c *.h *.S *.hpp);;All files (*)' if self.project.sdk_project else 'Source (*.c *.py)'
        name, _ = QFileDialog.getOpenFileName(self, 'Open source', '', filters)
        if name:
            try:
                if self.project.sdk_project:
                    if self.is_sdk_source(Path(name)):
                        self.open_sdk_source(Path(name))
                    else:
                        self.assistance.navigate(Path(name).resolve().as_uri(), {'start': {'line': 0, 'character': 0}})
                    return
                text = Path(name).read_text()
                if not self.confirm_unsaved():
                    return
                if name.endswith('.py') != (self.project.builtin == 'micropython'):
                    self.error('Choose a MicroPython project for .py source, or a C project for .c source, through Examples.')
                    return
                self.source_path = Path(name).resolve()
                self.device_source_path = self.device_source_saved = None
                self.project.source = str(self.source_path)
                self.source_saved = text
                self.editor.setPlainText(text)
                self.panels.reveal('editor')
            except (OSError, UnicodeError) as error:
                self.error(str(error))

    def save_source(self):
        python = self.project.builtin == 'micropython'
        name, _ = QFileDialog.getSaveFileName(self, 'Save source', str(self.source_path or ('main.py' if python else 'firmware.c')), 'Python (*.py)' if python else 'C (*.c)')
        if not name:
            return False
        try:
            path = Path(name).resolve()
            if self.project.sdk_project:
                if self.build_thread is not None:
                    self.error('Finish the build before writing source files.')
                    return False
                if path == self.source_path:
                    return self.save_sdk_source()
                from ..sdk_projects import atomic_write
                atomic_write(path, self.editor.toPlainText().encode('utf-8'))
                return True
            temporary = path.with_suffix(path.suffix + '.tmp')
            if path == self.source_path:
                self.source_sync.check()
            if (path == self.source_path and path.is_file() and
                    path.read_text() not in (self.source_saved, self.editor.toPlainText())):
                self.error('The source changed on disk. Reload it or save your edits to another file.')
                return False
            temporary.write_text(self.editor.toPlainText())
            temporary.replace(path)
            self.source_path = path
            self.device_source_path = self.device_source_saved = None
            self.project.source = str(path)
            self.source_saved = self.editor.toPlainText()
            self.document_changed()
            return True
        except (OSError, UnicodeError) as error:
            self.error(str(error))
            return False

    def open_firmware(self):
        if not self.project.target.execution_supported:
            self.error('Firmware loading for Pico 2 is unavailable until Phase 2.')
            return
        filters = 'Direct-load ARM ELF (*.elf *.axf)'
        filters += ';;Pico SDK ELF — startup shortcut (*.elf *.axf)'
        filters += f';;{self.project.target.chip.upper()} ROM boot (*.uf2 *.bin *.elf)'
        default = filters.split(';;')[{'direct': 0, 'sdk': 1, 'rom': 2}[self.project.build_mode]]
        name, selected = QFileDialog.getOpenFileName(self, 'Load firmware', '', filters, default)
        if not name or self.busy:
            return
        startup = 'rom' if 'ROM boot' in selected else 'sdk' if selected.startswith('Pico SDK') else 'direct'
        if self.project.sdk_project and startup == 'direct':
            self.error('Detach the SDK project before loading direct-startup firmware.')
            return
        def load():
            def loaded(ok):
                if ok:
                    self.project.firmware = str(Path(name).resolve())
                    self.project.startup = startup
                    self.project.build_startup = None
                    self.clear_breakpoints()
                    self._read_symbols(Path(name))
            self.request('load', loaded, path=Path(name), startup=startup, discard_flash=self.discard_flash)
            self.discard_flash = False
        self.confirm_flash(load)

    def build_source(self):
        if self.execution_mode == 'step' and self.project.builtin == 'micropython':
            self.error('Select Normal mode to upload Python. Step mode advances firmware machine instructions.')
            return
        if not self.project.target.execution_supported:
            self.error('Pico 2 builds and execution are unavailable until Phase 2.')
            return
        if self.busy or self.build_thread is not None:
            return
        if not self.source_sync.before_build():
            return
        if self.circuit_pending:
            self.error('Apply the pending circuit before building or uploading source.')
            return
        if self.project.sdk_project:
            self.build_sdk_project()
            return
        if self.project.builtin == 'micropython':
            source = self.editor.toPlainText()
            self.request('python', lambda ok: None, source=source)
            serial = self.dashboard.find('serial')
            if self.panels.panels['serial'].host or (serial and serial.host):
                self.panels.reveal('serial')
            else:
                self.select_workspace('Runner')
            return
        from .app import BuildTask
        try:
            root = (self.project.path.parent if self.project.path else Path.cwd()) / 'build' / self.project.target.board / self.project.target.arm_profile / self.project.build_mode
            root.mkdir(parents=True, exist_ok=True)
            linker = self.project.resolve(self.project.linker) if self.project.linker else root / 'direct.ld'
            if not self.project.linker:
                from ..targets import starter_linker
                linker.write_text(starter_linker(self.project.target))
            self.build_text = self.editor.toPlainText()
            self.build_target_identity = self.project.target.identity
            self.build_task = BuildTask(self.build_text, root / 'editor.c', root / 'editor.elf', linker, self.project.build_mode, self.tool_options(), target=self.project.target)
            self.build_thread = QThread(self)
            self.build_task.moveToThread(self.build_thread)
            self.build_thread.started.connect(self.build_task.run)
            self.build_task.done.connect(self.built)
            self.build_task.failed.connect(self.build_failed)
            self.build_task.finished.connect(self.build_thread.quit, Qt.ConnectionType.DirectConnection)
            self.build_thread.finished.connect(self.build_task.deleteLater)
            self.build_thread.finished.connect(self.build_finished)
            self.cancel_action.setEnabled(True)
            self.build_thread.start()
            self.statusBar().showMessage('Building firmware… Open Info for build output.', 5000)
            self.update_actions()
        except OSError as error:
            self.error(str(error))

    @Slot(object)
    def built(self, result):
        if getattr(self, 'build_target_identity', self.project.target.identity) != self.project.target.identity:
            self.logs.appendPlainText('Ignored build result for the previous board.')
            return
        path, log, startup = result
        self.logs.appendPlainText(log + f'Built {path}')
        source = self.build_text
        self.assistance.compiled(log, source, [self.source_path])
        def loaded(ok):
            if ok:
                self.project.firmware = str(path.resolve())
                self.project.startup = startup
                self.project.build_startup = None
                self._read_symbols(path)
                self.clear_breakpoints()
        def load():
            self.request('load', loaded, path=path, startup=startup, source=source, target=self.project.target.identity, discard_flash=self.discard_flash)
            self.discard_flash = False
        self.confirm_flash(load)

    @Slot()
    def build_finished(self):
        if self.statusBar().currentMessage().startswith('Building firmware'):
            self.statusBar().clearMessage()
        self.build_thread.wait()
        self.build_thread.deleteLater()
        self.build_thread = self.build_task = None
        self.cancel_action.setEnabled(False)
        self.update_actions()

    def cancel_build(self):
        if self.build_task:
            self.build_task.cancel()

    def export_flash(self, callback=None):
        if not self.project.target.execution_supported:
            self.error('Runtime flash export is unavailable for this target.')
            if callable(callback):
                callback(False)
            return
        name, _ = QFileDialog.getSaveFileName(self, 'Export flash image', 'flash.bin', 'Flash binary (*.bin)')
        if name:
            self.request('save_flash', callback if callable(callback) else lambda ok: None, path=Path(name))
        elif callable(callback):
            callback(False)

    def load_trace_profile(self):
        if not self.trace_action.isEnabled():
            return
        enabled = not self._runtime_packet.get('python_tracing')
        label = 'line-tracing' if enabled else 'project'
        if QMessageBox.question(self, 'Reload MicroPython firmware?',
                f'Load the {label} UART firmware and reset the simulated board? '
                'Line tracing adds interpreter overhead. This choice applies to this session only.',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel) != QMessageBox.StandardButton.Yes:
            return
        def reload():
            def loaded(ok):
                if ok:
                    self.clear_breakpoints()
                    self.select_workspace('Runner')
                    if not self.dashboard.find('source'):
                        self.dashboard.add('source')
            self.request('project', loaded, project=deepcopy(self.project), trace_python=enabled,
                         discard_flash=self.discard_flash)
            self.discard_flash = False
        self.confirm_flash(reload)

    def send_serial(self):
        self.send('uart', data=(self.serial_input.text() + '\n').encode())
        self.serial_input.clear()

    def memory_address_changed(self):
        self.memory_address_timer.start()
        self.memory_live_label.setText('Updating selected address…')
        self.memory_text.clear()

    def memory_range(self):
        address = int(self.memory_address.text(), 0)
        if not 0 <= address <= 0xffffffff:
            raise ValueError('Enter a 32-bit hexadecimal or decimal address')
        target = self.project.target
        end = target.flash_end if target.flash_base <= address < target.flash_end else target.ram_end if target.ram_base <= address < target.ram_end else min(address + 4, 1 << 32)
        return address, min(128, end - address)

    def refresh_memory_watch(self):
        if self._closing or self.busy:
            return
        region = None
        key = None
        if self.memory_panel.isVisible() and self.project.target.execution_supported:
            if self.memory_address_timer.isActive():
                return
            try:
                region = self.memory_range()
                key = (self.project.target.identity, *region)
            except ValueError as error:
                self.memory_live_label.setText('Enter a valid memory address')
                self.memory_text.setPlainText(str(error))
        if key != self._memory_watch_key:
            self._memory_watch_key = key
            if key is not None:
                self.memory_live_label.setText('Updating live memory…')
                self.memory_text.clear()
            self.send('memory_watch', region=region)

    def update_live_memory(self, memory):
        if memory is None or not self.memory_panel.isVisible():
            return
        try:
            region = self.memory_range()
        except ValueError:
            return
        if region != (memory['address'], memory['length']):
            return
        if memory['error']:
            self.memory_live_label.setText('Memory unavailable at this address')
            if self.memory_text.toPlainText() != memory['error']:
                self.memory_text.setPlainText(memory['error'])
        else:
            self.memory_live_label.setText(f'Live · {memory["length"]} bytes · updates after each step')
            self.show_memory((memory['address'], memory['data']))

    def read_memory(self):
        if not self.project.target.execution_supported:
            self.error('Runtime memory inspection is unavailable for this target.')
            return
        try:
            address, length = self.memory_range()
            self.send('memory', address=address, length=length)
        except ValueError:
            self.error('Enter a hexadecimal or decimal memory address')

    @Slot(object)
    def show_memory(self, result):
        address, data = result
        text = '\n'.join(f'{address + i:08x}  ' + ' '.join(f'{b:02x}' for b in data[i:i + 16]) for i in range(0, len(data), 16))
        if self.memory_text.toPlainText() != text:
            cursor = self.memory_text.textCursor()
            position, anchor = cursor.position(), cursor.anchor()
            scroll = self.memory_text.verticalScrollBar().value()
            self.memory_text.setPlainText(text)
            limit = self.memory_text.document().characterCount() - 1
            cursor = self.memory_text.textCursor()
            cursor.setPosition(min(anchor, limit))
            from PySide6.QtGui import QTextCursor
            cursor.setPosition(min(position, limit), QTextCursor.MoveMode.KeepAnchor)
            self.memory_text.setTextCursor(cursor)
            self.memory_text.verticalScrollBar().setValue(scroll)

    def clear_breakpoints(self):
        self.breakpoints.clear()
        self.refresh_breakpoints()

    def refresh_breakpoints(self):
        self.break_list.setText(', '.join(f'0x{address:08x}' for address in sorted(self.breakpoints)) or 'No breakpoints')
        self.breakpoint_items.clear()
        self.editor.break_lines = set()
        for address in sorted(self.breakpoints):
            location = self.symbols.location(address) if self.symbols else None
            label = f'0x{address:08x}' + (f' · {location.file}:{location.line}' if location else '')
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, address)
            self.breakpoint_items.addItem(item)
            if location and self.source_matches(location.file):
                self.editor.break_lines.add(location.line)
        self.editor.gutter.update()

    def source_matches(self, filename):
        if self.project.sdk_project:
            manifest = getattr(self, 'loaded_manifest', None)
            if not manifest or not self.source_path or Path(filename).resolve() != Path(self.source_path).resolve():
                return False
            return manifest.matches(filename, self.editor.toPlainText()) and getattr(self, 'sdk_inputs_current', False)
        if self.project.builtin == 'micropython' or self.loaded_source != self.editor.toPlainText():
            return False
        expected = Path(self.source_path).name if self.source_path else self.project.builtin + '.c'
        return Path(filename).name in (expected, 'editor.c')

    def source_breakpoint(self, line):
        if not self.symbols or self.project.builtin == 'micropython':
            self.error('Source breakpoints need mapped C debug information. Use CPU address/function breakpoints for firmware; Python line breakpoints are unavailable.')
            return
        matches = [location.address for location in self.symbols.lines if location.line == line and self.source_matches(location.file)]
        if not matches:
            self.error('No executable C instruction maps to that line in the loaded source.')
            return
        self.toggle_address(min(matches))

    def toggle_address(self, address):
        if not 0 <= address <= 0xffffffff or address & 1:
            self.error('Enter an even instruction address or a known ELF function name')
            return
        enabled = address not in self.breakpoints
        self.send('breakpoint', address=address, enabled=enabled)
        if enabled:
            self.breakpoints.add(address)
        else:
            self.breakpoints.remove(address)
        self.refresh_breakpoints()

    def toggle_breakpoint(self):
        text = self.break_address.text().strip()
        try:
            self.toggle_address(self.symbols.names[text] if self.symbols and text in self.symbols.names else int(text, 0))
        except ValueError:
            self.error('Enter an even instruction address or a known ELF function name')

    def closeEvent(self, event):
        if self._closing:
            self.cancel_build()
            setup = getattr(self, 'sdk_setup_dialog', None)
            setup_thread = getattr(setup, 'thread', None)
            if setup_thread is not None and setup_thread.isRunning():
                if hasattr(setup.task, 'cancel'):
                    setup.task.cancel()
                event.ignore()
                QTimer.singleShot(100, self.close)
                return
            if self.build_thread is not None and self.build_thread.isRunning():
                event.ignore()
                QTimer.singleShot(100, self.close)
                return
            self.save_preferences()
            self.assistance.dispose()
            self.dispatch.emit({'name':'shutdown'})
            if not self.thread.wait(5000) or self.build_thread is not None and not self.build_thread.wait(5000):
                event.ignore()
                return
            self.panels.shutdown()
            event.accept()
            return
        event.ignore()
        if getattr(self, 'files_busy', False):
            self.error('Cancel or finish the file operation before closing.')
            return
        if self.busy or not self.confirm_unsaved():
            return
        def close():
            self._closing = True
            self.close()
        self.confirm_flash(close)
