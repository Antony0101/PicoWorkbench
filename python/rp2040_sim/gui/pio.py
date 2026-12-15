"""Read-only PIO inspection from copied snapshots; never pop a device FIFO."""
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QComboBox, QTableWidget,
    QTableWidgetItem, QHeaderView, QPlainTextEdit,
)
from .help import help_button, set_help


def instruction_text(word, pinctrl=0, execctrl=0, version=0):
    major, arg, data = word >> 13, (word >> 5) & 7, word & 31
    names = ("PINS", "X", "Y", "NULL", "reserved", "STATUS", "ISR", "OSR")
    if major == 0:
        condition = ("", "!X ", "X-- ", "!Y ", "Y-- ", "X!=Y ", "PIN ", "!OSRE ")[arg]
        text = f"JMP {condition}{data}"
    elif major == 1:
        source = ("GPIO", "PIN", "IRQ", "JMPPIN" if version else "reserved")[arg & 3]
        index = data & 7 if (arg & 3) == 2 else data
        text = f"WAIT {arg >> 2} {source} {index}" + (" REL" if (arg & 3) == 2 and data & 16 else "")
        if version and (arg & 3) == 2:
            text = f"WAIT {arg >> 2} IRQ {index}" + ('', ' PREV', ' REL', ' NEXT')[data >> 3]
    elif major in (2, 3):
        destination = names[arg] if major == 2 else ("PINS", "X", "Y", "NULL", "PINDIRS", "PC", "ISR", "EXEC")[arg]
        text = f"{'IN' if major == 2 else 'OUT'} {destination}, {data or 32}"
    elif major == 4:
        text = ("PULL" if arg & 4 else "PUSH") + ((" IFEMPTY" if arg & 4 else " IFFULL") if arg & 2 else "")
        text += " BLOCK" if arg & 1 else " NOBLOCK"
        if version and data & 16:
            index = str(data & 3) if data & 8 else 'Y'
            text = f'MOV OSR, RXFIFO[{index}]' if arg & 4 else f'MOV RXFIFO[{index}], ISR'
    elif major == 5:
        destination = ("PINS", "X", "Y", "reserved", "EXEC", "PC", "ISR", "OSR")[arg]
        text = f"MOV {destination}, {('', '~', '::', '?')[data >> 3]}{names[data & 7]}"
    elif major == 6:
        text = f"IRQ {('CLEAR' if arg & 2 else 'WAIT' if arg & 1 else 'SET')} {data & 7}" + (" REL" if data & 16 else "")
        if version: text = f"IRQ {('CLEAR' if arg & 2 else 'WAIT' if arg & 1 else 'SET')} {data & 7}" + ('', ' PREV', ' REL', ' NEXT')[data >> 3]
    else:
        text = f"SET {( 'PINS', 'X', 'Y', 'reserved', 'PINDIRS', 'reserved', 'reserved', 'reserved')[arg]}, {data}"
    sides = pinctrl >> 29
    if sides:
        side = (word >> (13 - sides)) & ((1 << sides) - 1)
        optional = bool(execctrl & (1 << 30))
        if not optional or side & (1 << (sides - 1)):
            text += f" SIDE {side & ((1 << (sides - optional)) - 1)}"
    delay = (word >> 8) & ((1 << (5 - sides)) - 1)
    return text + (f" [{delay}]" if delay else "")


class PioInspector(QWidget):
    def __init__(self):
        super().__init__()
        self.snapshots = ()
        self.clock_hz = 1_000_000
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.block = QComboBox()
        self.block.addItems(["PIO0", "PIO1"])
        set_help(self.block, 'PIO block',
            'Select a PIO block exposed by the selected target. Each supported block has four state machines and a shared 32-word instruction memory. '
            'Changing this selection only changes the inspector; it does not enable a block, change firmware, or advance execution.')
        self.machine = QComboBox()
        self.machine.addItems(["SM0", "SM1", "SM2", "SM3"])
        set_help(self.machine, 'PIO state machine',
            'Choose which state machine supplies the register, FIFO, and instruction views below. You can also click its row in the state-machine table. '
            'PC is its current instruction index in the selected PIO block, not a CPU memory address.')
        controls.addWidget(self.block)
        controls.addWidget(self.machine)
        controls.addWidget(help_button(self, 'PIO inspector',
            'PIO is the programmable I/O system. Its small state machines can generate or sample digital signals independently of the CPU. '
            'Choose a block and state machine to inspect their current state.\n\n'
            'The table shows each machine’s PC, enabled/stalled state, TX/RX FIFO levels, and remaining delay. WAIT, TX stall, RX stall, and IRQ wait '
            'identify conditions that must be satisfied before it continues. A sleeping CPU does not necessarily mean PIO has stopped.\n\n'
            'X and Y are scratch registers; ISR and OSR hold shifted input/output data. TX carries words from firmware/DMA to PIO; RX carries words back. '
            'The clock divider sets the modeled machine rate relative to the functional CPU clock. The program table shows stored instruction words and decoded instructions.\n\n'
            'This inspector is read-only. Viewing FIFO contents does not consume words, clear flags, or alter execution. Timing is approximate rather than cycle accurate. '
            'An unimplemented peripheral shows Unavailable instead of register values or decoded instructions. Pico 2 has three PIO v1 blocks; GPIOBASE selects its logical pin window. The A profile has physical GP0–29.'))
        layout.addLayout(controls)
        self.summary = QLabel("Waiting for PIO state…")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.machines = QTableWidget(4, 6)
        self.machines.setHorizontalHeaderLabels(["SM", "PC", "State", "TX", "RX", "Delay"])
        set_help(self.machines, 'PIO state-machine status',
            'Click a row to inspect that machine below. PC is the current PIO instruction index; TX and RX are FIFO word counts. '
            'State reports disabled/running or a WAIT, TX, RX, or IRQ stall. Delay is the remaining modeled instruction delay. '
            'A stall can be normal when a machine waits for firmware, DMA, a pin level, or another instruction’s IRQ signal.')
        for column, text in enumerate(('State-machine number', 'Current PIO instruction index',
                'Enabled, disabled, or waiting for an input/FIFO/IRQ condition',
                'Words waiting in the TX FIFO', 'Words waiting in the RX FIFO', 'Remaining modeled delay')):
            self.machines.horizontalHeaderItem(column).setToolTip(text)
        self.machines.verticalHeader().hide()
        self.machines.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.machines.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.machines.verticalHeader().setDefaultSectionSize(24)
        self.machines.setFixedHeight(132)
        for row in range(4):
            for col in range(6):
                self.machines.setItem(row, col, QTableWidgetItem(""))
        self.machines.cellClicked.connect(lambda row, _: self.machine.setCurrentIndex(row))
        layout.addWidget(self.machines)
        self.registers = QPlainTextEdit()
        self.registers.setReadOnly(True)
        set_help(self.registers, 'PIO registers and FIFOs',
            'X/Y are scratch values; ISR/OSR are shift registers, with input/output bit counts shown alongside. '
            'Clock ÷ reports the configured divider and modeled rate in hertz. injected=1 means an injected instruction is pending. '
            'EXECCTRL, SHIFTCTRL, and PINCTRL are raw hexadecimal configuration registers. TX/RX list queued FIFO words in read order. '
            'Inspecting these values does not remove FIFO data.')
        self.registers.setMaximumHeight(190)
        layout.addWidget(self.registers)
        self.program = QTableWidget(32, 3)
        self.program.setHorizontalHeaderLabels(["PC", "Code", "Instruction"])
        set_help(self.program, 'PIO instruction memory',
            'The selected block has 32 shared instruction slots. PC is the slot index, Code is the 16-bit hexadecimal instruction word, '
            'and Instruction is its decoded operation. SIDE specifies side-set output and a value in square brackets is an instruction delay. '
            'The highlighted row follows the selected state machine’s current PC. This table does not edit the program.')
        self.program.verticalHeader().hide()
        self.program.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.program.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.program.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.program.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        for row in range(32):
            for col in range(3):
                self.program.setItem(row, col, QTableWidgetItem(""))
        layout.addWidget(self.program)
        self.block.currentIndexChanged.connect(self.refresh)
        self.machine.currentIndexChanged.connect(self.refresh)

    def display(self, snapshots, clock_hz):
        self.snapshots, self.clock_hz = snapshots, clock_hz
        if self.block.count() != len(snapshots):
            selected = self.block.currentIndex()
            self.block.blockSignals(True)
            self.block.clear()
            self.block.addItems([f'PIO{index}' for index in range(len(snapshots))])
            self.block.setCurrentIndex(max(0, min(selected, len(snapshots) - 1)))
            self.block.blockSignals(False)
        self.refresh()

    def refresh(self, *_):
        if not self.snapshots:
            return
        state = self.snapshots[self.block.currentIndex()]
        count = len(state.sm)
        if self.machine.count() != count:
            selected = self.machine.currentIndex()
            self.machine.blockSignals(True)
            self.machine.clear()
            self.machine.addItems([f'SM{index}' for index in range(count)])
            self.machine.setCurrentIndex(max(0, min(selected, count - 1)))
            self.machine.blockSignals(False)
        self.machines.setRowCount(count)
        for row in range(count):
            for column in range(self.machines.columnCount()):
                if self.machines.item(row, column) is None:
                    self.machines.setItem(row, column, QTableWidgetItem(''))
        if not getattr(state, 'available', True):
            self.summary.setText(f'PIO{self.block.currentIndex()} · {count} state machines\n'
                                 'Peripheral unavailable in this target model')
            for row in range(count):
                for column in range(self.machines.columnCount()):
                    self.machines.item(row, column).setText(str(row) if column == 0 else 'Unavailable')
            self.registers.setPlainText('Runtime state unavailable.\nPIO registers and FIFO values are not implemented for this target.')
            for row in range(self.program.rowCount()):
                for column in range(self.program.columnCount()):
                    self.program.item(row, column).setText(str(row) if column == 0 else 'Unavailable')
            self.program.clearSelection()
            return
        sm = state.sm[self.machine.currentIndex()]
        self.summary.setText(f"IRQ flags 0x{state.irq:02x} · FDEBUG 0x{state.fdebug:08x}\n"
                             f"OUT 0x{state.out:08x} · OE 0x{state.oe:08x}" +
                             (f" · GPIOBASE {getattr(state, 'gpio_base', 0)}" if getattr(state, 'pio_version', 0) else ''))
        stalls = ("", "WAIT", "TX stall", "RX stall", "IRQ wait")
        for row, machine in enumerate(state.sm):
            status = stalls[machine.stalled] or ("Run" if machine.enabled else "Disabled")
            for col, text in enumerate((row, machine.pc, status, len(machine.tx), len(machine.rx), machine.delay)):
                self.machines.item(row, col).setText(str(text))
        div = (sm.clkdiv >> 8) / 256 or 65536
        fifo = lambda words: " ".join(f"{word:08x}" for word in words) or "empty"
        self.registers.setPlainText(
            f"X={sm.x:08x}  Y={sm.y:08x}\nISR={sm.isr:08x} ({sm.in_count} bits in)\n"
            f"OSR={sm.osr:08x} ({sm.out_count} bits out)\n"
            f"Clock ÷{div:g}: {self.clock_hz / div:g} Hz · injected={int(sm.exec_pending)}\n"
            f"EXECCTRL={sm.execctrl:08x}\nSHIFTCTRL={sm.shiftctrl:08x}  PINCTRL={sm.pinctrl:08x}\n"
            f"TX: {fifo(sm.tx)}\nRX: {fifo(sm.rx)}")
        for row, instruction in enumerate(state.instructions):
            for col, text in enumerate((str(row), f"{instruction:04x}", instruction_text(instruction, sm.pinctrl, sm.execctrl, getattr(state, 'pio_version', 0)))):
                self.program.item(row, col).setText(text)
        self.program.setCurrentCell(sm.pc, 0)
