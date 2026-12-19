"""Scrollable Runner workspace. Layout edits have no simulation side effects."""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QSize
from PySide6.QtWidgets import (
    QScrollArea, QWidget, QVBoxLayout, QLabel, QDialog, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QInputDialog, QMessageBox, QFileDialog,
    QDialogButtonBox, QFormLayout, QSpinBox, QCheckBox, QTableWidget,
)
from .dashboard_layout import CATALOG, SHARED, TAB_TOOLS, preset, validate, widget_spec
from .dashboard_card import Card
from .debug_views import Inspector
from .pio import PioInspector
from .dma import DmaInspector
from .cores import CoresInspector
from .waveform import Waveform
from .runtime import BusInspector
from .menus import install_table_menu


class Dashboard(QScrollArea):
    def __init__(self, owner, live):
        super().__init__()
        self.owner = owner
        self.live = live
        self.setObjectName('dashboard')
        self.setAccessibleName('Runner dashboard')
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.surface = QWidget()
        self.surface.setObjectName('dashboardSurface')
        self.setWidget(self.surface)
        self.parking = QWidget(self)
        self.parking.hide()
        self.cards = []
        self.maximized = None
        self.columns, self.column_width = 1, 400
        self.locked = self.loading = False
        self.packet = None
        self.epoch = 0
        self.source_cache = {}
        self.subscription = ()
        self.spacing = 12
        self.pending_scroll = None
        self.project_key = ''
        self.layouts = {}
        self.name = 'General debugging'
        self.empty = QPushButton('+  Add your first widget', self.surface)
        self.empty.clicked.connect(self.library)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.sync_watches)
        self.check_refresh = QTimer(self)
        self.check_refresh.setInterval(750)
        self.check_refresh.timeout.connect(self.refresh_checks)
        self.verticalScrollBar().valueChanged.connect(self.redraw)

    def setup(self):
        w = self.owner
        for body in (self.live, w.tabs, w.inspector_panel):
            body.setParent(self.parking)
        self.apply_appearance()
        try:
            saved = json.loads(w.settings.value('dashboard/layouts', '{}'))
            if isinstance(saved, dict):
                self.layouts = {name:validate(value) for name,value in saved.items()}
        except (TypeError, ValueError, RecursionError):
            self.layouts = {}
        self.restore_project()

    def key(self):
        p = self.owner.project
        location = str(p.path.resolve()) if p.path else p.board + '/' + (p.builtin or p.name)
        return 'dashboard/projects/' + sha256(location.encode()).hexdigest()

    def restore_project(self):
        self.project_key = self.key()
        self.source_cache.clear()
        project = self.owner.project
        self.default = {'micropython':'MicroPython', 'multicore':'Multicore', 'dma_pio':'DMA & PIO',
                        'pio_blink':'DMA & PIO'}.get(project.builtin, 'General debugging')
        if any(c.sd for c in project.components):
            self.default = 'SD storage'
        elif self.owner.checks.names():
            self.default = 'Verification'
        try:
            data = validate(json.loads(self.owner.settings.value(self.project_key, '')))
        except (ValueError, TypeError, RecursionError):
            data = preset(self.default)
        self.load(data)

    def snapshot(self):
        return deepcopy(dict(version=1, name=self.name, widgets=[card.snapshot() for card in self.cards],
                             locked=self.locked, scroll=self.pending_scroll if self.pending_scroll is not None else self.verticalScrollBar().value()))

    def save(self):
        if self.project_key:
            self.owner.settings.setValue(self.project_key, json.dumps(self.snapshot()))

    def load(self, data):
        data = validate(data)
        self.loading = True
        self.locked = False
        self.maximized = None
        for card in self.cards[:]:
            self.remove(card)
        self.name = data['name']
        for spec in data['widgets']:
            card = self.create(spec)
            if spec['floating']:
                card.detach()
        self.lock(data['locked'])
        self.loading = False
        self.reflow()
        self.owner.layout_button.setToolTip('Layout · ' + self.name)
        self.pending_scroll = data['scroll']
        if self.isVisible():
            QTimer.singleShot(0, self.restore_scroll)

    def restore_scroll(self):
        if getattr(self, 'pending_scroll', None) is not None and self.isVisible():
            self.verticalScrollBar().setValue(self.pending_scroll)
            self.pending_scroll = None

    def sd_completed(self, result):
        for card in self.cards:
            if card.kind == 'sdcard' and card.body.ticket == result['ticket']:
                card.body.completed(result)
                break

    def refresh_checks(self, *, saved=False):
        for card in self.cards:
            if card.kind == 'verification':
                card.body.refresh(saved=saved)

    def verification_completed(self, result):
        for card in self.cards:
            if card.kind == 'verification' and card.body.ticket == result['ticket']:
                card.body.completed(result)
                break

    def find(self, kind):
        return next((c for c in self.cards if c.kind == kind), None)

    def create(self, spec):
        kind, opt = spec['kind'], spec['options']
        w = self.owner
        if kind in TAB_TOOLS:
            manager = w.panels
            key = TAB_TOOLS[kind]
            panel = manager.panels[key]
            if panel.host:
                manager.dock(key, reveal=False)
            panel.home.remove(panel)
            body = panel.widget
            if kind == 'serial':
                w.serial_uart.setCurrentIndex(min(1, opt.get('uart', 0)))
        elif kind == 'circuit':
            body = self.live
        elif kind == 'tools':
            body = w.inspector_panel
            w.inspector_action.setChecked(True)
        elif kind == 'output':
            body = w.tabs
            w.output_action.setChecked(True)
        elif kind == 'verification':
            from .verification_panel import VerificationPanel
            body = VerificationPanel(self, opt)
            self.check_refresh.start()
        elif kind == 'sdcard':
            from .sd_panel import SDPanel
            body = SDPanel(w, opt)
        elif kind == 'logic':
            body = Waveform()
            if 'pins' in opt:
                body.channels.setText(opt['pins'])
                body.select_channels()
        elif kind == 'bus':
            body = BusInspector(w.send)
            body.filter.setText(opt.get('filter', ''))
            body.display(dict(bus=w.bus_inspector.records))
        elif kind in ('dma_detail', 'pio', 'cores'):
            body = {'dma_detail':DmaInspector, 'pio':PioInspector, 'cores':CoresInspector}[kind]()
            for grid in body.findChildren(QTableWidget):
                install_table_menu(grid)
        else:
            body = Inspector(self, kind, opt)
        card = Card(self, spec, body)
        if kind == 'serial':
            w.change_serial_port(w.serial_uart.currentIndex())
        if kind == 'circuit':
            QTimer.singleShot(0, w.runner_view.fit_canvas)
        self.cards.append(card)
        return card

    def add(self, kind, copy=None, *, reveal=True):
        self.maximized = None
        card = self.find(kind) if kind in SHARED else None
        if not card:
            if len(self.cards) >= 128:
                self.owner.statusBar().showMessage('Layout full. Remove a widget first.', 4000)
                return
            card = self.create(widget_spec(kind, copy))
        card.spec['collapsed'] = False
        self.reflow()
        if reveal:
            self.focus_card(card)
        return card

    def focus_card(self, card):
        if card.host:
            card.host.showNormal()
            card.host.raise_()
            card.host.activateWindow()
        else:
            self.pending_scroll = None
            self.verticalScrollBar().setValue(card.y() - self.spacing)

    def remove(self, card):
        if card.host:
            card.dock()
        if self.maximized is card:
            self.maximized = None
        self.cards.remove(card)
        if card.kind == 'verification' and not self.find('verification'):
            self.check_refresh.stop()
        if card.kind in SHARED:
            body = card.frame.takeWidget()
            if card.kind in TAB_TOOLS:
                panel = self.owner.panels.panels[TAB_TOOLS[card.kind]]
                panel.home.insert(panel)
            else:
                body.setParent(self.parking)
            if card.kind in ('tools', 'output'):
                (self.owner.inspector_action if card.kind == 'tools' else self.owner.output_action).setChecked(False)
        card.hide()
        card.deleteLater()
        self.reflow()

    def move_card(self, card, index):
        if not self.locked:
            self.cards.remove(card)
            self.cards.insert(max(0, index), card)
            self.reflow()

    def maximize(self, card):
        self.maximized = None if self.maximized is card else card
        card.spec['collapsed'] = False
        self.reflow()
        self.focus_card(card)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow()

    def showEvent(self, event):
        super().showEvent(event)
        self.reflow()
        QTimer.singleShot(0, self.restore_scroll)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.subscribe()

    def reflow(self):
        if self.loading:
            return
        gap = self.spacing
        width = max(1, self.viewport().width())
        height = self.viewport().height()
        self.columns = min(3, max(1, (width-gap)//(max(365, self.fontMetrics().height()*21)+gap)))
        self.column_width = max(1, (width-gap)//self.columns)
        cards = [c for c in self.cards if not c.host and self.maximized in (None, c)]
        self.empty.setVisible(not cards and not self.locked)
        self.empty.setGeometry(max(0, (width-236)//2), max(0, height//2-22), 236, 44)
        self.empty.setText('+  Add widget' if self.cards else '+  Add your first widget')
        bottoms = [gap]*self.columns
        for card in self.cards:
            visible = card in cards
            card.setVisible(visible or bool(card.host))
            collapsed = card.spec['collapsed'] and not card.host
            card.frame.setVisible(not collapsed)
            card.grip.setVisible(not (self.locked or collapsed or card.host or self.maximized or len(cards)==1))
            card.handle.setVisible(not self.locked and not card.host)
            card.detach_button.setVisible(not self.locked and not card.host)
            card.collapse_button.setVisible(not card.host)
            card.collapse_button.update()
            if not visible:
                continue
            span = self.columns if len(cards) == 1 else min(card.spec['span'], self.columns)
            y, start = min((max(bottoms[i:i+span]), i) for i in range(self.columns-span+1))
            h = 37 if collapsed else max(180, height-2*gap) if len(cards)==1 else card.spec['height']
            card.setGeometry(gap+start*self.column_width, y, max(1, self.column_width*span-gap), h)
            bottoms[start:start+span] = [y+h+gap]*span
        self.surface.resize(width, max(height, max(bottoms)))
        self.redraw()
        self.subscribe()

    def subscribe(self):
        if not self.loading:
            self.timer.start(60)

    def sync_watches(self):
        if self.owner._closing or not hasattr(self.owner, 'worker'):
            return
        specs = {card.body.spec() for card in self.cards if isinstance(card.body, Inspector) and card.body.isVisible()}
        specs.discard(None)
        regions = tuple(sorted(specs))
        if regions != self.subscription:
            self.subscription = regions
            self.owner.send('debug_watches', regions=regions)

    def display(self, packet):
        self.packet = packet
        if packet['reset']:
            self.epoch += 1
            self.source_cache.clear()
        for card in self.cards:
            if card.kind == 'verification':
                card.body.display(packet)
            elif card.kind == 'logic':
                card.body.feed(packet['state'], packet['events'], packet['reset'])
            elif card.kind == 'bus':
                card.body.display(packet)
        self.redraw()

    def redraw(self, *_):
        packet = self.packet
        if self.loading or packet is None or self.owner._closing:
            return
        for card in self.cards:
            body = card.body
            if not body.isVisible():
                continue
            if packet['running'] and not card.host and not card.geometry().intersects(self.viewport().rect().translated(0, self.verticalScrollBar().value())):
                continue
            opt = card.spec['options']
            first = not getattr(card, 'initialized', False)
            if isinstance(body, Inspector):
                body.display(packet)
            elif card.kind == 'sdcard':
                body.display(packet)
            elif card.kind == 'pio':
                body.display(packet['pio'], packet['state'].clock_hz)
                if first and packet['target'] == self.owner.project.target:
                    body.block.setCurrentIndex(min(body.block.count()-1, opt.get('block', 0)))
                    body.machine.setCurrentIndex(min(3, opt.get('machine', 0)))
            elif card.kind == 'cores':
                body.display(packet['cores'])
                if first:
                    body.selected.setCurrentIndex(min(1, opt.get('core', 0)))
            elif card.kind == 'dma_detail':
                body.display(packet['dma'])
                if first:
                    body.channels.setCurrentCell(min(body.channels.rowCount()-1, opt.get('channel', 0)), 0)
            card.initialized = packet['target'] == self.owner.project.target

    def source_at(self, packet, pc, launched):
        w = self.owner
        text = packet.get('loaded_source') or ''
        changed = '  ·  editor differs' if text and text != w.editor.toPlainText() else ''
        if w.project.builtin == 'micropython':
            line, status = packet.get('python_location', (0, ''))
            if not line:
                status = 'Tracing ready · F7 to upload' if packet.get('python_tracing') else 'Python · enable tracing in Run'
            return text, line, status + (f'  ·  line {line}' if line else '') + changed
        loc = w.symbols.location(pc) if w.symbols and launched and packet['state'].loaded else None
        if not packet['state'].loaded:
            return w.editor.toPlainText(), 0, 'Preview · build to start debugging'
        if not loc or not loc.line:
            return text, 0, 'No source mapping here' + changed if launched else 'Waiting for core launch'
        path = Path(loc.file)
        manifest = packet.get('manifest')
        if manifest and manifest.verified:
            # Never open arbitrary paths supplied by DWARF.
            if loc.file not in self.source_cache:
                source = ''
                try:
                    if loc.file in manifest.inputs and path.stat().st_size <= 1_000_000:
                        candidate = path.read_text(encoding='utf-8')
                        if manifest.matches(path, candidate):
                            source = candidate
                except (OSError, UnicodeError, ValueError):
                    pass
                self.source_cache[loc.file] = source
            text = self.source_cache[loc.file]
            changed = '' if getattr(w, 'sdk_inputs_current', False) else '  ·  rebuild pending'
        elif path.name not in ('editor.c', Path(w.source_path).name if w.source_path else w.project.builtin+'.c'):
            text = ''
        if not text:
            return '', 0, f'{path.name}:{loc.line}  ·  source unavailable'
        return text, loc.line, f'{path.name}:{loc.line}' + changed

    def library(self):
        dialog = QDialog(self.owner)
        dialog.setWindowTitle('Add widget')
        dialog.resize(390, 530)
        box = QVBoxLayout(dialog)
        search = QLineEdit()
        search.setPlaceholderText('Search registers, memory, GPIO…')
        box.addWidget(search)
        options = QListWidget()
        for kind, (title, _, _, hint) in CATALOG.items():
            existing = sum(c.kind == kind for c in self.cards)
            suffix = ('    ·    Show' if kind in SHARED else f'    ·    {existing} added') if existing else ''
            item = QListWidgetItem(title + suffix)
            item.setData(Qt.ItemDataRole.UserRole, kind)
            item.setToolTip(hint)
            item.setSizeHint(QSize(300, 32))
            options.addItem(item)
        box.addWidget(options)
        explanation = QLabel()
        explanation.setWordWrap(True)
        box.addWidget(explanation)
        add = QPushButton('Add widget')
        add.setObjectName('primaryButton')
        box.addWidget(add)
        def filter_items(query):
            first = -1
            for i in range(options.count()):
                item = options.item(i)
                visible = query.strip().lower() in item.text().lower()
                item.setHidden(not visible)
                if visible and first == -1:
                    first = i
            options.setCurrentRow(first)
            add.setEnabled(first >= 0)
        def selected(item):
            if item:
                kind = item.data(Qt.ItemDataRole.UserRole)
                explanation.setText(CATALOG[kind][3])
                add.setText('Show widget' if kind in SHARED and self.find(kind) else 'Add widget')
        options.currentItemChanged.connect(selected)
        search.textChanged.connect(filter_items)
        add.clicked.connect(dialog.accept)
        options.itemActivated.connect(dialog.accept)
        filter_items('')
        if dialog.exec() and options.currentItem():
            self.add(options.currentItem().data(Qt.ItemDataRole.UserRole))
        dialog.deleteLater()

    def layout_menu(self):
        menu = self.owner.layout_button.menu()
        menu.clear()
        menu.addSection('Layouts · ' + self.name)
        for name in preset(None):
            menu.addAction(name, lambda name=name: self.load(preset(name)))
        if self.layouts:
            menu.addSection('My layouts')
            for name in sorted(self.layouts):
                menu.addAction(name, lambda name=name: self.load(self.layouts[name]))
        menu.addSeparator()
        lock = menu.addAction('Lock layout')
        lock.setCheckable(True)
        lock.setChecked(self.locked)
        lock.toggled.connect(self.lock)
        menu.addAction('Save layout as…', self.save_as)
        menu.addAction('Delete saved layout…', self.delete_layout).setEnabled(bool(self.layouts))
        menu.addAction('Import layout…', lambda: self.transfer(False))
        menu.addAction('Export layout…', lambda: self.transfer(True))
        menu.addAction('Reset layout', lambda: self.load(preset(self.default)))
        menu.addAction('Appearance…', self.appearance)

    def lock(self, enabled):
        self.locked = enabled
        self.owner.add_widget_button.setEnabled(not enabled)
        self.reflow()

    def save_as(self):
        name, ok = QInputDialog.getText(self, 'Save layout', 'Layout name')
        name = name.strip()[:70]
        if not ok or not name:
            return
        if name in self.layouts and QMessageBox.question(self, 'Replace layout?', name) != QMessageBox.StandardButton.Yes:
            return
        self.name = name
        self.owner.layout_button.setToolTip('Layout · ' + name)
        self.layouts[name] = self.snapshot()
        self.owner.settings.setValue('dashboard/layouts', json.dumps(self.layouts))

    def delete_layout(self):
        name, ok = QInputDialog.getItem(self, 'Delete saved layout', 'Layout to delete', sorted(self.layouts), editable=False)
        if ok:
            del self.layouts[name]
            self.owner.settings.setValue('dashboard/layouts', json.dumps(self.layouts))

    def transfer(self, export):
        choose = QFileDialog.getSaveFileName if export else QFileDialog.getOpenFileName
        filename, _ = choose(self, 'Export layout' if export else 'Import layout', 'layout.json' if export else '', 'Layout (*.json)')
        if not filename:
            return
        try:
            path = Path(filename)
            if export:
                path.write_text(json.dumps(self.snapshot(), indent=2)+'\n', encoding='utf-8')
            else:
                if path.stat().st_size > 512*1024:
                    raise ValueError('Layout exceeds 512 KiB')
                self.load(json.loads(path.read_text(encoding='utf-8')))
        except (OSError, ValueError, TypeError, RecursionError) as error:
            QMessageBox.warning(self, 'Layout error', str(error))

    def appearance(self):
        dialog = QDialog(self.owner)
        dialog.setWindowTitle('Appearance')
        form = QFormLayout(dialog)
        interface, data = QSpinBox(), QSpinBox()
        interface.setRange(10, 20)
        interface.setValue(self.font_px)
        interface.setSuffix(' px')
        data.setRange(8, 24)
        data.setValue(self.data_pt)
        data.setSuffix(' pt')
        compact = QCheckBox('Compact spacing')
        compact.setChecked(self.spacing == 6)
        form.addRow('Interface', interface)
        form.addRow('Debugger text', data)
        form.addRow(compact)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec():
            self.apply_appearance(interface.value(), data.value(), compact.isChecked())
        dialog.deleteLater()

    def apply_appearance(self, px=None, pt=None, compact=None):
        settings = self.owner.settings
        self.font_px = max(10, min(20, px if px is not None else settings.value('dashboard/font', 13, int)))
        self.data_pt = max(8, min(24, pt if pt is not None else settings.value('dashboard/data', 10, int)))
        self.spacing = 6 if (compact if compact is not None else settings.value('dashboard/compact', False, bool)) else 12
        settings.setValue('dashboard/font', self.font_px)
        settings.setValue('dashboard/data', self.data_pt)
        settings.setValue('dashboard/compact', self.spacing == 6)
        from .app import STYLE
        style = STYLE.replace('font-size: 12px;', f'font-size: {self.font_px}px;')
        if self.spacing == 6:
            style = style.replace('padding: 7px 12px', 'padding: 4px 8px')
        self.owner.setStyleSheet(style + DASHBOARD_STYLE.replace('DATA_SIZE', f'{self.data_pt}pt'))
        self.owner.fit_runner_controls()
        for card in self.cards:
            if isinstance(card.body, Inspector):
                card.body.update_metrics()
            elif card.kind == 'verification':
                card.body.view.resize_columns()
        self.reflow()


DASHBOARD_STYLE = """
QWidget#appHeader, QWidget#appHeader QMenuBar, QWidget#appHeader QLabel { background: #191e27; }
QToolBar { background: #191e27; border: none; padding: 5px; }
QToolBar QToolButton, QPushButton { background: #283342; border-color: #3b495c; }
QToolBar QToolButton:hover, QPushButton:hover { background: #364758; }
QToolBar QToolButton:disabled { color: #778697; background: #202833; }
QWidget#dashboardSurface, QScrollArea#dashboard { background: #101319; border: none; }
QFrame#debugCard { border: 1px solid #333d4c; border-radius: 8px; background: #191e27; }
QFrame#debugCard QWidget { background-color: #191e27; }
QFrame#debugCard QWidget#cardHeader, QWidget#cardHeader QLabel { background-color: #222b38; }
QWidget#cardHeader { border-top-left-radius: 7px; border-top-right-radius: 7px; }
QLabel#cardTitle { color: #e5edf7; font-weight: 600; padding-left: 3px; }
QLabel#note { color: #9cacc0; padding: 1px; }
QToolButton#cardButton { padding: 0; background: transparent; border: none; }
QToolButton#cardButton:hover, QToolButton#cardButton:focus { background: #354658; }
QFrame#debugCard QLineEdit, QFrame#debugCard QComboBox { background: #12171f; border-color: #344051; padding: 4px 6px; }
QFrame#debugCard QTableView, QFrame#debugCard QPlainTextEdit {
    background: #151b24; alternate-background-color: #19212c; selection-background-color: #304b60; border-radius: 4px;
}
QFrame#debugCard QHeaderView::section { background: #232c39; color: #a7b8cd; }
QFrame#debugCard QWidget[debugText="true"] { font-family: monospace; font-size: DATA_SIZE; }
QFrame#debugCard QToolButton#contextHelpButton { background: transparent; }
QToolButton#runnerPrimary:enabled { background: #67dfbb; color: #102821; border-color: #67dfbb; font-weight: 600; }
QPushButton#primaryButton { background: #183c38; color: #80e8cb; border-color: #326756; font-weight: 600; }
QPushButton#primaryButton:hover { background: #215048; }
QPushButton#primaryButton:disabled { background: #34404a; color: #85909b; border-color: #34404a; }
"""
