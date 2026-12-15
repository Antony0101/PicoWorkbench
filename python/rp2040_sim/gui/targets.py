"""Board selection for new projects and explicit simulation replacement."""
from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QLabel, QVBoxLayout

from ..targets import TARGETS
from .help import add_help, install_context_help


def choose_target(parent, title, board='pico'):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel('Board'))
    choice = QComboBox()
    choice.setAccessibleName('Project board')
    for target in TARGETS:
        choice.addItem(target.display_name, target)
    choice.setCurrentIndex(next(i for i, target in enumerate(TARGETS) if target.board == board))
    layout.addWidget(choice)
    summary = QLabel()
    summary.setWordWrap(True)
    summary.setMinimumWidth(420)
    layout.addWidget(summary)
    def refresh(*_):
        target = choice.currentData()
        summary.setText(f'{target.chip.upper()} · {target.cpu} · {target.core_count} cores\n'
                        f'{target.ram_size // 1024} KiB SRAM · {target.flash_size // (1024 * 1024)} MiB flash\n'
                        f'{target.gpio_count} GPIOs · {target.pwm_slices} PWM slices · '
                        f'{target.pio_blocks} PIO blocks · {target.dma_channels} DMA channels\n\n' +
                        ('Firmware execution supported.' if target.execution_supported else
                         'Circuit and source editing are available.'))
    choice.currentIndexChanged.connect(refresh)
    refresh()
    help_text = ('Choose the board whose memory, processor and peripherals your project uses. '
                 'Pico uses RP2040; Pico 2 uses the Arm Cortex-M33 profile of RP2350A. RISC-V is not available.\n\n'
                 'Changing a board replaces the simulation after the normal save and modified-flash checks. '
                 'The circuit and editor text are retained, while firmware and build associations are cleared. '
                 'Existing source may need porting to the new board.\n\n'
                 'Pico 2 supports both Arm Secure cores in direct-load C and a configured SDK 2.2.0 startup shortcut with GPIO, UART, timers, I²C, SPI, PWM, ADC, PIO and DMA. FIFO/doorbell interrupts, spinlocks and core-1 launch/reset are supported. Watchdog ELF restart and POWMAN time/alarm handling are available. '
                 'The SDK profile uses upstream GPIO coprocessor and VFP/DCP math defaults. '
                 'SAU, Secure/Non-secure calls and access control are available. Ordinary Arm Secure flash images can boot through the locally prepared A2 ROM. '
                 'The separate Pico 2 MicroPython UART profile supports script upload, interrupt and persistent device files through the A2 ROM. USB and Python threads are disabled. '
                 'Authenticated boot and OTP provisioning remain unavailable.')
    add_help(layout, 'Project board', help_text, parent=dialog)
    install_context_help(dialog, 'Project board', help_text)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    return choice.currentData() if dialog.exec() == QDialog.DialogCode.Accepted else None
