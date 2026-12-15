"""DMA inspector consumes immutable copies supplied by the engine worker."""
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QTableWidget, QTableWidgetItem, QHeaderView,
    QPlainTextEdit, QHBoxLayout,
)
from .help import help_button, set_help


def request_name(number, rp2350=False):
    if number < (24 if rp2350 else 16):
        return f"PIO{number // 8} {'RX' if number & 4 else 'TX'}{number & 3}"
    if number == (48 if rp2350 else 36):
        return "ADC"
    if rp2350:
        if 24 <= number < 28: return f"SPI{(number-24)//2} {'RX' if number&1 else 'TX'}"
        if 28 <= number < 32: return f"UART{(number-28)//2} {'RX' if number&1 else 'TX'}"
        if 32 <= number < 44: return f"PWM wrap {number-32}"
        if 44 <= number < 48: return f"I2C{(number-44)//2} {'RX' if number&1 else 'TX'}"
    if 59 <= number <= 62:
        return f"Timer {number - 59}"
    if number == 63:
        return "Permanent"
    return f"DREQ {number}"


class DmaInspector(QWidget):
    def __init__(self):
        super().__init__()
        self.snapshot = None
        layout = QVBoxLayout(self)
        self.summary = QLabel("Waiting for DMA state…")
        self.summary.setWordWrap(True)
        header = QHBoxLayout()
        header.addWidget(self.summary, 1)
        header.addWidget(help_button(self, 'DMA inspector',
            'DMA transfers data between memory and supported peripherals without the CPU issuing each read/write. This view lists the selected target’s channels. '
            'Select a channel row to see its addresses and control settings.\n\n'
            'Remaining is the number of transfers still pending, not necessarily bytes: the transfer width can be a byte, halfword (2 bytes), or word (4 bytes). '
            'Reload is the count copied into a new transfer when triggered. Pacing identifies the request source that makes a transfer ready, such as a PIO FIFO, ADC, timer, or permanent request.\n\n'
            'Running means a channel is active; Waiting means it is awaiting its pacing condition; Paused means BUSY remains set but its enable bit is clear. '
            'Bus error indicates a failed address or transfer. Raw IRQ and the target’s IRQ outputs are hexadecimal interrupt bit masks.\n\n'
            'This inspector does not start, stop, or acknowledge DMA. It reads copied state without changing firmware. The transfer timing is functional, not cycle accurate. '
            'Metadata-only targets list their channels and IRQ outputs with Unavailable values; these are not idle runtime states.'))
        layout.addLayout(header)
        self.channels = QTableWidget(12, 5)
        self.channels.setHorizontalHeaderLabels(["Ch", "State", "Remaining", "Reload", "Pacing"])
        set_help(self.channels, 'DMA channel status',
            'Select a channel row for the detailed address and control view below. Remaining and Reload are transfer counts, not byte counts; '
            'the channel’s byte, halfword, or word width determines the number of bytes per transfer. '
            'Pacing is the data request source. Selecting a row does not start or stop a channel.')
        for column, text in enumerate(('DMA channel number', 'Current modeled transfer state',
                'Transfers still pending; multiply by transfer width for bytes', 'Count used when the channel is triggered',
                'Data request source that allows each transfer')):
            self.channels.horizontalHeaderItem(column).setToolTip(text)
        self.channels.verticalHeader().hide()
        self.channels.verticalHeader().setDefaultSectionSize(24)
        self.channels.setFixedHeight(320)
        self.channels.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.channels.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.channels.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.channels.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        for row in range(12):
            for col in range(5):
                self.channels.setItem(row, col, QTableWidgetItem(""))
        layout.addWidget(self.channels)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        set_help(self.details, 'Selected DMA channel',
            'READ_ADDR and WRITE_ADDR are the current source and destination addresses. Increment/fixed shows whether each address advances after a transfer. '
            'CTRL is the raw hexadecimal control register.\n\n'
            'A ring wraps the selected read or write address within the listed power-of-two byte range. Chain starts another channel on completion; '
            'chaining to the same channel disables chaining. Byte swap reverses bytes in each transfer. Quiet IRQ changes completion interrupt behavior. '
            'For a DMA timer fraction N/D, requests accrue at N/D of the functional clock rate; a zero numerator disables that timer’s requests. '
            'These values are read-only.')
        layout.addWidget(self.details)
        self.channels.currentCellChanged.connect(self.refresh_details)
        self.channels.setCurrentCell(0, 0)

    def display(self, state):
        self.snapshot = state
        self.channels.setRowCount(len(state.channels))
        for row in range(len(state.channels)):
            for column in range(self.channels.columnCount()):
                if self.channels.item(row, column) is None:
                    self.channels.setItem(row, column, QTableWidgetItem(''))
        if not getattr(state, 'available', True):
            irqs = ' · '.join(f'IRQ{index}: Unavailable' for index in range(len(state.ints)))
            self.summary.setText(f'{len(state.channels)} channels · runtime state unavailable\n{irqs}')
            for row in range(len(state.channels)):
                for column in range(self.channels.columnCount()):
                    self.channels.item(row, column).setText(str(row) if column == 0 else 'Unavailable')
            self.refresh_details()
            return
        self.summary.setText(f"Raw IRQ 0x{state.intr:03x}\n" +
                             ' · '.join(f'IRQ{index} 0x{value:03x}' for index, value in enumerate(state.ints)))
        for row, channel in enumerate(state.channels):
            if channel.ctrl & (3 << 29):
                status = "Bus error"
            elif channel.busy:
                status = "Paused" if not channel.ctrl & 1 else "Waiting" if channel.waiting else "Running"
            else:
                status = "Idle"
            rp2350 = getattr(state, 'rp2350', False)
            values = (row, status, channel.remaining, channel.reload,
                      request_name((channel.ctrl >> (17 if rp2350 else 15)) & 63, rp2350))
            for col, value in enumerate(values):
                self.channels.item(row, col).setText(str(value))
        self.refresh_details()

    def refresh_details(self, *_):
        if self.snapshot is None:
            return
        row = max(0, min(self.channels.currentRow(), len(self.snapshot.channels) - 1))
        if not getattr(self.snapshot, 'available', True):
            self.details.setPlainText(f'Channel {row} · Unavailable\n'
                f'{len(self.snapshot.channels)} channels · {len(self.snapshot.ints)} IRQ outputs\n\n'
                'DMA registers, transfer state and pacing are not implemented for this target.')
            return
        c = self.snapshot.channels[row]
        rp2350 = getattr(self.snapshot, 'rp2350', False)
        shift = 2 if rp2350 else 0
        width = ("byte", "halfword", "word", "reserved")[(c.ctrl >> 2) & 3]
        ring = (c.ctrl >> (6+shift)) & 15
        wrap = f"{1 << ring} bytes on {'write' if c.ctrl & (1 << (10+shift)) else 'read'}" if ring else "off"
        chain = (c.ctrl >> (11+shift)) & 15
        def direction(write):
            inc = c.ctrl & (1 << (6 if rp2350 else 5)) if write else c.ctrl & 16
            rev = rp2350 and c.ctrl & (1 << (7 if write else 5))
            return ('decrement' if inc else 'skip alternate') if rev else ('increment' if inc else 'fixed')
        timers = '\n'.join(f"Timer {i}: {value >> 16}/{value & 65535}" for i, value in enumerate(self.snapshot.timers))
        self.details.setPlainText(
            f"Channel {row} · {width}\n"
            f"READ_ADDR  {c.read_addr:08x}  {direction(False)}\n"
            f"WRITE_ADDR {c.write_addr:08x}  {direction(True)}\n"
            f"CTRL       {c.ctrl:08x}\nRing: {wrap}\n"
            f"Chain: {'disabled' if chain == row else f'channel {chain}'}\n"
            f"Byte swap: {bool(c.ctrl & (1 << (22+shift)))} · Quiet IRQ: {bool(c.ctrl & (1 << (21+shift)))}\n\n{timers}")
