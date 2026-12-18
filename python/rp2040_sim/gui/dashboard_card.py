"""Movable and detachable dashboard widget frames."""
from PySide6.QtCore import Qt, QByteArray, QEvent, QPoint
from PySide6.QtGui import QPainter, QPen, QColor
from PySide6.QtWidgets import (
    QWidget, QMainWindow, QFrame, QToolButton, QHBoxLayout, QVBoxLayout,
    QLabel, QMenu, QInputDialog, QScrollArea, QSizePolicy, QApplication, QComboBox, QAbstractScrollArea,
)
from .dashboard_layout import CATALOG, SHARED
from .help import help_button, set_help
from .panels import fit_on_screen


class Handle(QToolButton):
    """DPI-independent icons with accessible labels and real button targets."""
    def __init__(self, card, icon, name):
        super().__init__(card)
        self.card, self.icon_name = card, icon
        self.setObjectName('cardButton')
        self.setAccessibleName(name)
        self.setToolTip(name)
        self.setFixedSize(25, 25)
        self.origin = None
        if icon == 'move':
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        if icon == 'size':
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
            self.setFixedSize(16, 16)

    def paintEvent(self, event):
        super().paintEvent(event)
        with QPainter(self) as p:
            self.draw_icon(p)

    def draw_icon(self, p):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.scale(self.width()/24, self.height()/24)
        p.setPen(QPen(QColor('#77e4bf' if self.underMouse() else '#91a2b7'), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        key = self.icon_name
        if key == 'detach':
            p.drawLine(6,18,18,6)
            p.drawLine(8,6,18,6)
            p.drawLine(18,6,18,16)
        elif key == 'size':
            for i in (5, 11, 17):
                p.drawLine(i,19,19,i)
        elif key == 'collapse':
            p.drawLine(6,12,18,12)
            if self.card.spec['collapsed']:
                p.drawLine(12,6,12,18)
        else:
            for x in ([9,15] if key == 'move' else [12]):
                for y in (6,12,18):
                    p.drawEllipse(QPoint(x, y), 1, 1)

    def mousePressEvent(self, event):
        if (self.icon_name in ('move', 'size') and event.button() == Qt.MouseButton.LeftButton
                and not self.card.board.locked and not self.card.host):
            self.origin = event.globalPosition().toPoint()
            self.initial = self.card.size()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.origin is None:
            return super().mouseMoveEvent(event)
        board = self.card.board
        pos = event.globalPosition().toPoint()
        delta = pos - self.origin
        if self.icon_name == 'size':
            self.card.spec.update(height=min(1800, max(175, self.initial.height()+delta.y())),
                                  span=min(board.columns, max(1, round((self.initial.width()+delta.x())/board.column_width))))
            board.reflow()
        elif delta.manhattanLength() >= QApplication.startDragDistance():
            y = board.viewport().mapFromGlobal(pos).y()
            bar = board.verticalScrollBar()
            if y < 30 or y > board.viewport().height()-30:
                bar.setValue(bar.value() + (-25 if y < 30 else 25))
            for other in board.cards:
                if other is not self.card and not other.host and other.geometry().contains(board.surface.mapFromGlobal(pos)):
                    board.move_card(self.card, board.cards.index(other))
                    break

    def mouseReleaseEvent(self, event):
        self.origin = None
        super().mouseReleaseEvent(event)


class Detached(QMainWindow):
    def __init__(self, card):
        super().__init__(card.board.owner, Qt.WindowType.Window)
        self.card = card
        self.setWindowTitle(card.spec['title'] + ' — PicoWorkbench')
        self.setCentralWidget(card)
        self.resize(max(card.width(), 440), max(card.height(), 340))
        if card.spec['geometry']:
            self.restoreGeometry(QByteArray.fromBase64(card.spec['geometry'].encode()))
        for action in card.board.owner.session_actions:
            if not action.shortcut().isEmpty():
                self.addAction(action)
        fit_on_screen(self)

    def closeEvent(self, event):
        event.ignore()
        self.card.dock()


class Card(QFrame):
    def __init__(self, board, spec, body):
        super().__init__(board.surface)
        self.board, self.spec, self.body = board, spec, body
        self.kind = spec['kind']
        self.host = None
        self.setObjectName('debugCard')
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setAccessibleName(spec['title'])
        layout = QVBoxLayout(self)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        header = QWidget()
        header.setObjectName('cardHeader')
        row = QHBoxLayout(header)
        row.setContentsMargins(4, 4, 7, 4)
        row.setSpacing(3)
        self.handle = Handle(self, 'move', 'Drag to move or click for layout actions')
        self.handle.clicked.connect(self.menu)
        row.addWidget(self.handle)
        self.title = QLabel(spec['title'])
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setObjectName('cardTitle')
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title.setToolTip(spec['title'])
        row.addWidget(self.title, 1)
        details = CATALOG[self.kind][3]
        set_help(self, spec['title'], details)
        row.addWidget(help_button(self, spec['title'], details))
        self.detach_button = Handle(self, 'detach', 'Open in separate window')
        self.detach_button.clicked.connect(self.detach)
        row.addWidget(self.detach_button)
        self.collapse_button = Handle(self, 'collapse', 'Collapse or expand')
        self.collapse_button.clicked.connect(self.collapse)
        row.addWidget(self.collapse_button)
        self.more = Handle(self, 'more', 'Widget settings and layout')
        self.more.clicked.connect(self.menu)
        row.addWidget(self.more)
        layout.addWidget(header)
        self.frame = QScrollArea()
        self.frame.setFrameShape(QFrame.Shape.NoFrame)
        self.frame.setWidgetResizable(True)
        self.frame.setWidget(body)
        body.show()
        layout.addWidget(self.frame, 1)
        self.grip = Handle(self, 'size', 'Drag to resize')
        self.grip.raise_()
        for control in body.findChildren(QComboBox):
            control.installEventFilter(self)
        for scroll in body.findChildren(QAbstractScrollArea):
            if scroll.inherits('QTableView') or scroll.inherits('QPlainTextEdit'):
                scroll.viewport().installEventFilter(self)
        self.show()

    def eventFilter(self, target, event):
        # An incidental wheel gesture must neither change a core nor get stuck
        # inside an unfocused table. Click inside to scroll its own contents.
        if event.type() == QEvent.Type.Wheel and not self.host and not event.modifiers():
            control = target if isinstance(target, QComboBox) else target.parentWidget()
            bar = self.board.verticalScrollBar()
            if isinstance(target, QComboBox) and not target.view().isVisible():
                if not bar.maximum():
                    event.ignore()
                    return True
            elif not bar.maximum() or control.hasFocus():
                return False
            QApplication.sendEvent(bar, event)
            return True
        return False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.grip.move(self.width()-17, self.height()-17)

    def menu(self):
        menu = QMenu(self)
        board = self.board
        def rename():
            name, ok = QInputDialog.getText(self, 'Rename widget', 'Name', text=self.spec['title'])
            if ok and name.strip():
                self.spec['title'] = name.strip()[:80]
                self.title.setText(self.spec['title'])
                self.title.setToolTip(self.spec['title'])
                self.setAccessibleName(self.spec['title'])
                if self.host:
                    self.host.setWindowTitle(self.spec['title'] + ' — PicoWorkbench')
        menu.addAction('Rename…', rename)
        if self.host:
            menu.addAction('Dock back', self.dock)
        else:
            menu.addAction('Restore size' if board.maximized is self else 'Maximize', lambda: board.maximize(self))
        if not board.locked:
            if self.kind not in SHARED:
                menu.addAction('Duplicate', lambda: board.add(self.kind, self.snapshot()))
            if not self.host:
                menu.addAction('Move earlier', lambda: board.move_card(self, board.cards.index(self)-1))
                menu.addAction('Move later', lambda: board.move_card(self, board.cards.index(self)+1))
                widths = menu.addMenu('Width')
                for span in (1, 2, 3):
                    widths.addAction(f'{span} column' + ('s' if span > 1 else ''), lambda n=span: self.resize_card('span', n))
                menu.addAction('Set height…', self.ask_height)
            menu.addSeparator()
            menu.addAction('Remove widget', lambda: board.remove(self))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.more.mapToGlobal(QPoint(0, self.more.height())))

    def resize_card(self, key, value):
        self.spec[key] = value
        self.board.reflow()

    def ask_height(self):
        value, ok = QInputDialog.getInt(self, 'Widget height', 'Pixels', self.spec['height'], 175, 1800, 20)
        if ok:
            self.resize_card('height', value)

    def collapse(self):
        self.spec['collapsed'] = not self.spec['collapsed']
        self.board.reflow()

    def detach(self):
        if self.host or self.board.locked:
            return
        self.board.maximized = None
        self.spec.update(floating=True, collapsed=False)
        self.host = Detached(self)
        self.host.show()
        self.show()
        self.board.reflow()

    def dock(self):
        if not self.host:
            return
        self.snapshot()
        host, self.host = self.host, None
        host.takeCentralWidget()
        self.setParent(self.board.surface)
        self.spec['floating'] = False
        host.hide()
        host.deleteLater()
        self.board.reflow()

    def snapshot(self):
        if self.host:
            self.spec['geometry'] = bytes(self.host.saveGeometry().toBase64()).decode()
        # A collapsed inspector may still be waiting for its first target packet.
        if self.kind in ('pio', 'cores', 'dma_detail') and not getattr(self, 'initialized', False):
            return self.spec
        options = self.spec['options']
        body = self.body
        if self.kind == 'pio':
            options.update(block=body.block.currentIndex(), machine=body.machine.currentIndex())
        elif self.kind == 'cores':
            options.update(core=body.selected.currentIndex())
        elif self.kind == 'dma_detail':
            options.update(channel=body.channels.currentRow())
        elif self.kind == 'bus':
            options.update(filter=body.filter.text())
        elif self.kind == 'logic':
            options.update(pins=body.channels.text())
        elif self.kind == 'serial':
            options.update(uart=self.board.owner.serial_uart.currentIndex())
        return self.spec
