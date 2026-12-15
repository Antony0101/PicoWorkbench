"""Copied-state inspection of CPU banks and shared SIO synchronization."""
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QComboBox, QTableWidget, QTableWidgetItem,
    QHeaderView, QPlainTextEdit, QHBoxLayout,
)
from .help import help_button, set_help


class CoresInspector(QWidget):
    def __init__(self):
        super().__init__()
        self.snapshot = None
        layout = QVBoxLayout(self)
        self.summary = QLabel('Waiting for core state…')
        self.summary.setWordWrap(True)
        header = QHBoxLayout()
        header.addWidget(self.summary, 1)
        header.addWidget(help_button(self, 'Two-core inspector',
            'Supported Pico targets have two CPU cores sharing SRAM and peripherals. Each core has its own registers, stack selection, interrupt controller, vector table, and SysTick state. '
            'Select Core 0 or Core 1 below to inspect its register bank.\n\n'
            'Boot wait means a core has not been launched. Ready means it can execute; WFI waits for an interrupt and WFE waits for an event. '
            'Returned means a core-1 entry function returned and is parked. Launch shows progress through the modeled six-word core-1 startup handshake.\n\n'
            'The selected core changes the display only. F10 executes one instruction on the next runnable core indicated above; it does not force the selected core to step. '
            'When both cores are runnable, the simulator alternates instructions deterministically. Run, Pause, and Reset apply to the chip as a whole.\n\n'
            'PC is the program counter, SP the current stack pointer, and LR the link/return register. The lower details include interrupt state, FIFO words and held spinlocks. '
            'Reading this inspector does not pop FIFO words or claim locks. Metadata-only targets show Unavailable for CPU and IRQ state; '
            'their core count and IRQ-bank count do not imply that either core can execute. '
            'Pico 2 exposes both M33 cores, both IRQ banks, floating-point registers, shared FIFOs and spinlocks, and eight doorbells per core. '
            'BASEPRI and FAULTMASK control exception masking; MSPLIM and PSPLIM set the lower stack bounds. '
            'Secure MPU protection uses eight regions on each Pico 2 core. Enabled regions show inclusive memory limits, privileged/user access permissions and execute-never (XN). '
            'Secure Thread mode can be privileged or unprivileged; exception handlers always run privileged. User code can request a privileged service with SVC. '
            'CFSR and MMFAR describe MPU faults; BFAR records precise bus faults, including denied user accesses to system registers. '
            'Each security domain has its own MPU and stack/mask bank. SAU regions mark Non-secure memory or Secure gateways; unlisted memory stays Secure. '
            'SG, BXNS and BLXNS connect the domains. SFSR/SFAR describe SecureFaults; ITNS assigns external interrupts to the Non-secure domain. '
            'ACCESSCTRL filters CPU, DMA and debugger masters separately; Non-secure SIO has separate mailboxes and locks. '
            'FP context uses eager stacking; lazy stacking is unavailable.'))
        layout.addLayout(header)
        self.cores = QTableWidget(2, 4)
        self.cores.setHorizontalHeaderLabels(['Core', 'State', 'Instructions', 'PC'])
        set_help(self.cores, 'Core execution state',
            'Click a core row to show its register bank. Instructions counts executed instructions for that core; PC is its current program-counter value in hexadecimal. '
            'Boot wait has not launched, Ready can execute, WFI waits for an interrupt, WFE waits for an event, and Returned is a parked core-1 entry function. '
            'Choosing a row does not choose which core runs next.')
        self.cores.verticalHeader().hide()
        self.cores.verticalHeader().setDefaultSectionSize(24)
        self.cores.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.cores.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.cores.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.cores.setFixedHeight(84)
        for row in range(2):
            for col in range(4):
                self.cores.setItem(row, col, QTableWidgetItem(''))
        layout.addWidget(self.cores)
        self.selected = QComboBox()
        self.selected.addItems(['Core 0', 'Core 1'])
        set_help(self.selected, 'Core to inspect',
            'Select the CPU register bank shown below, or click a core’s row above. This is an inspection choice only. '
            'It does not change scheduling or decide which core F10 steps; F10 uses the next runnable core.')
        self.selected.currentIndexChanged.connect(self.refresh)
        self.cores.cellClicked.connect(lambda row, _: self.selected.setCurrentIndex(row))
        layout.addWidget(self.selected)
        self.registers = QTableWidget(8, 4)
        self.registers.setHorizontalHeaderLabels(['Reg', 'Value', 'Reg', 'Value'])
        set_help(self.registers, 'CPU register values',
            'Values are shown in hexadecimal for the selected core. R0–R12 are general-purpose registers. SP is the active stack pointer, '
            'LR holds a link/return value, and PC is the current program counter. Pause before comparing values or step to observe individual instruction effects.')
        self.registers.verticalHeader().hide()
        self.registers.verticalHeader().setDefaultSectionSize(24)
        self.registers.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.registers.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.registers.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.registers.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.registers.setFixedHeight(224)
        names = [f'R{i}' for i in range(13)] + ['SP', 'LR', 'PC']
        for row in range(8):
            for half in range(2):
                self.registers.setItem(row, half * 2, QTableWidgetItem(names[row + 8 * half]))
                self.registers.setItem(row, half * 2 + 1, QTableWidgetItem('00000000'))
        layout.addWidget(self.registers)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        set_help(self.details, 'Core interrupts and synchronization',
            'xPSR contains execution flags and exception state; PRIMASK controls interrupt masking. MSP and PSP are the main and process stack pointers, '
            'and CONTROL selects thread-mode privilege/stack behavior. VTOR is the vector-table base address.\n\n'
            'NVIC enable, Pending, and IRQ are hexadecimal interrupt bit masks. SysTick shows its control, reload, and current count. '
            'FIFO RX lists queued incoming words for the selected core. Spinlocks shows the shared held-lock bit mask and the recorded owning core. '
            'These are snapshots: reading them does not acknowledge interrupts, remove FIFO words, or acquire spinlocks.')
        layout.addWidget(self.details)

    def display(self, state):
        self.snapshot = state
        count = len(state.core)
        self.cores.setRowCount(count)
        for row in range(count):
            for column in range(self.cores.columnCount()):
                if self.cores.item(row, column) is None:
                    self.cores.setItem(row, column, QTableWidgetItem(''))
        if self.selected.count() != count:
            selected = self.selected.currentIndex()
            self.selected.blockSignals(True)
            self.selected.clear()
            self.selected.addItems([f'Core {index}' for index in range(count)])
            self.selected.setCurrentIndex(max(0, min(selected, count - 1)))
            self.selected.blockSignals(False)
        self.refresh()

    def refresh(self, *_):
        if self.snapshot is None:
            return
        state = self.snapshot
        available = getattr(state, 'available', True)
        if not available:
            self.summary.setText(f'{len(state.core)} Arm cores · runtime state unavailable\n'
                                 'Project metadata only; neither core is executing.')
            for row in range(len(state.core)):
                for column in range(self.cores.columnCount()):
                    self.cores.item(row, column).setText(str(row) if column == 0 else 'Unavailable')
            for row in range(self.registers.rowCount()):
                for column in (1, 3):
                    self.registers.item(row, column).setText('Unavailable')
            core = state.core[self.selected.currentIndex()]
            banks = '\n'.join(f'IRQ bank {index}: Unavailable' for index in range(len(core.irq_banks)))
            self.details.setPlainText(f'Core {self.selected.currentIndex()} · Unavailable\n'
                                     f'{len(core.irq_banks)} IRQ banks\n{banks}\n\n'
                                     'Registers, interrupts, FIFOs and spinlocks are not implemented for this target.')
            return
        launch = 'Launch complete' if state.boot_stage == 6 else f'Launch {state.boot_stage}/6'
        self.summary.setText(f'{launch} · Next core {state.next_core}\n'
                             'Step advances one instruction on the next runnable core.')
        m33 = bool(getattr(state.core[0], 'fp_registers', ()))
        if m33:
            self.summary.setText(f'RP2350 Arm · {launch} · Next core {state.next_core}')
        for row, c in enumerate(state.core):
            status = 'Reset' if row == 1 and state.proc1_off else 'Boot wait' if not c.launched else (
                'Ready', 'WFI', 'WFE', 'Returned')[c.sleeping]
            if not c.available: status = 'Unavailable'
            for col, value in enumerate((row, status, c.instructions if c.available else 'Unavailable', f'{c.registers[15]:08x}' if c.available else 'Unavailable')):
                self.cores.item(row, col).setText(str(value))
        c = state.core[self.selected.currentIndex()]
        if not c.available:
            for row in range(8):
                for column in (1,3): self.registers.item(row,column).setText('Unavailable')
            self.details.setPlainText('The selected core state is unavailable.')
            return
        for row in range(8):
            for half in range(2):
                self.registers.item(row, 2 * half + 1).setText(f'{c.registers[row + 8 * half]:08x}')
        held = ', '.join(f'{lock}: core {owner - 1}' for lock, owner in enumerate(state.spinlock_owner) if owner)
        fifo = ' '.join(f'{word:08x}' for word in c.rx) or 'empty'
        synchronization = (
            f'FIFO status={c.fifo_status:x} · RX: {fifo}\n'
            f'Spinlocks {state.spinlocks:08x}: {held or "none held"}')
        banks = '\n'.join(f'IRQ bank {index}: enable={enabled:08x} pending={pending:08x} '
                          f'active={active:08x} levels={levels:08x}'
                          for index, (enabled, pending, active, levels) in enumerate(c.irq_banks))
        self.details.setPlainText(
            f'xPSR={c.xpsr:08x}  PRIMASK={c.primask}  CONTROL={c.control:x}\n'
            f'MSP={c.msp:08x}  PSP={c.psp:08x}\nVTOR={c.vtor:08x}  SCR={c.scr:02x}\n'
            f'NVIC enable={c.nvic_enable:08x}\nPending={c.nvic_pending:08x}  IRQ={c.irq_levels:08x}\n'
            f'SysTick CTRL={c.systick_ctrl:x} LOAD={c.systick_load} VALUE={c.systick_value}\n'
            + synchronization + ('\n' + banks if banks else ''))
        if getattr(c,'fp_registers',()):
            handler = bool(c.xpsr & 0x1ff)
            security=getattr(c,'security',None)
            domain='Non-secure' if security is not None and security.available and not security.secure else 'Secure'
            self.details.appendPlainText(
                f"Mode: {'Handler' if handler else 'Thread'} · "
                f"{'privileged' if handler or not c.control & 1 else 'unprivileged'} · {domain}")
            bells = getattr(state, 'doorbells', (0,0))
            self.details.appendPlainText(f'Doorbells: core 0={bells[0]:02x} core 1={bells[1]:02x}')
            self.details.appendPlainText(f'BASEPRI={c.basepri:02x} FAULTMASK={c.faultmask}\n'
                f'MSPLIM={c.msplim:08x} PSPLIM={c.psplim:08x}\nFPSCR={c.fpscr:08x}\n' +
                ' '.join(f'S{i}={v:08x}' for i,v in enumerate(c.fp_registers)))
        faults = getattr(c, 'faults', None)
        security=getattr(c,'security',None)
        if security is not None and security.available:
            domain='Secure' if security.secure else 'Non-secure'
            self.details.appendPlainText(f'Domain: {domain} · SAU CTRL={security.sau_ctrl:x} RNR={security.sau_rnr}\n'
                f'SFSR={security.sfsr:08x} SFAR={security.sfar:08x} NSACR={security.nsacr:08x}\nITNS={security.itns:013x}')
            for index,(base,limit) in enumerate(security.sau_regions):
                if limit&1:
                    self.details.appendPlainText(f'SAU {index}: {base:08x}–{limit|31:08x} '+('gateway' if limit&2 else 'Non-secure'))
            for bank,name in zip(security.banks,('Non-secure','Secure')):
                self.details.appendPlainText(f'{name}: MSP={bank.msp:08x} PSP={bank.psp:08x} '
                    f'CONTROL={bank.control:x} PRIMASK={bank.primask} BASEPRI={bank.basepri:02x} FAULTMASK={bank.faultmask}\n'
                    f'VTOR={bank.vtor:08x} CPACR={bank.cpacr:08x} MPU={bank.mpu.ctrl:x} '
                    f'CFSR={bank.faults.cfsr:08x} BFAR={bank.faults.bfar:08x}')
        if faults is not None and faults.available:
            self.details.appendPlainText(f'Faults: CFSR={faults.cfsr:08x} HFSR={faults.hfsr:08x} '
                                        f'MMFAR={faults.mmfar:08x} BFAR={faults.bfar:08x}')

        mpu = getattr(c, 'mpu', None)
        if mpu is not None and mpu.available:
            self.details.appendPlainText(
                f"MPU: {'enabled' if mpu.enabled else 'disabled'} · {len(mpu.regions)} regions · "
                f"CTRL={mpu.ctrl:x} RNR={mpu.rnr}\n"
                f"CFSR={mpu.cfsr:08x} MMFAR={mpu.mmfar:08x} HFSR={mpu.hfsr:08x} SHCSR={mpu.shcsr:08x}\n"
                f"MAIR0={mpu.mair[0]:08x} MAIR1={mpu.mair[1]:08x}")
            for index, region in enumerate(mpu.regions):
                self.details.appendPlainText(
                    f"Region {index}: {region.base:08x}–{region.limit:08x} "
                    f"{'enabled' if region.enabled else 'disabled'} "
                    f"{'RO' if region.read_only else 'RW'} "
                    f"{'XN' if region.execute_never else 'executable'} "
                    f"user={'denied' if not region.rbar & 2 else 'RO' if region.read_only else 'RW'} "
                    f"AP={(region.rbar >> 1) & 3} SH={(region.rbar >> 3) & 3} ATTR={(region.rlar >> 1) & 7}")
