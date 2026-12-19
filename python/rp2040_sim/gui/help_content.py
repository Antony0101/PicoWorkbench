"""Help for the main workspaces and shared simulator controls."""

WORKSPACES = {
    'Circuit': ('Designing a circuit',
        'Create the board connections and virtual components here. Select a component to see its label, ports and connections in Component details.\n\n'
        'Add a component from the selector. Click one port and then another to connect them, or use the port selector and Connect ports. Escape cancels an unfinished wire. '
        'GP25 means logical GPIO25 on the chip; the drawing does not use physical Pico header pin numbers.\n\n'
        'Pause with F6 before editing. Changes to wiring wait until Apply circuit + Reset, or Apply + Run in Runner. Applying restarts CPU/RAM execution and clears breakpoints. '
        'Moving a component or changing its label only changes the drawing.\n\n'
        'This is a digital circuit simulation. LEDs, buttons and supported bus devices respond to the firmware; it does not calculate electrical current or analog circuit voltages. '
        'Ctrl+S saves the project folder. Ctrl+Alt+2 opens Code; Ctrl+Alt+3 opens Runner.'),
    'Code': ('Editing and building code',
        'Edit the current C or MicroPython source in this view. Editing does not change the program already running in the simulator.\n\n'
        'For C, F7 builds and loads the editor source. You need ARM GCC for edited C; SDK sources also need the Pico SDK tools. '
        'Bundled C examples can run without a compiler. Imported CMake projects build their saved source files and selected target.\n\n'
        'For MicroPython, F7 uploads and runs the source through the simulated UART REPL. Pico requires the B2 ROM; Pico 2 requires the A2 ROM and its separate Arm UART firmware. USB and Python threads are disabled in the Pico 2 profile. '
        'Use Runner → Serial for printed output and Python errors.\n\n'
        'Startup chooses the contract required by the C source. Direct-load code supplies vectors and reset_handler(); SDK/ROM code normally supplies main(). '
        'Changing Startup does not rewrite your program.\n\n'
        'Build output opens Info → Build & logs. Problems lists compiler messages and optional live code analysis. '
        'Ctrl+S saves project files; Ctrl+Shift+S saves source as another host file. F5 opens Runner and starts the loaded firmware.'),
    'Runner': ('Running and inspecting firmware',
        'Run, pause, reset and step the loaded program while viewing the circuit and chip state. Wiring and component positions are locked here, including while paused. '
        'Buttons on the circuit remain interactive; return to Circuit to change the design.\n\n'
        'F5 runs in Normal mode or advances one instruction in Step mode. F6 pauses both simulated cores and preserves their current state. F10 executes one machine instruction on the next runnable core. '
        'Step is not a C source-line step; sleeping cores can require virtual time to advance before an instruction runs.\n\n'
        'Use Add widget to choose registers, memory, source, assembly or peripherals. Repeat to compare cores or addresses. Drag the dotted handle to reorder, or use the widget menu to move, duplicate, resize or remove. Choose Layout to start empty, switch presets, save or lock your dashboard. '
        'Ctrl+J toggles Output tools.\n\n'
        'Playback speed changes how fast virtual time is presented relative to wall time. The simulator uses approximate functional timing, not hardware-accurate instruction cycles. '
        'Opening help or switching views does not reset the chip.'),
    'Info': ('Project information, build output and logs',
        'Project overview shows the active project folder, source, firmware, startup mode, component count and functional clock. '
        'Use it to check which files and program the app is working with.\n\n'
        'Build & logs contains compiler/configuration output and application diagnostics. If a build fails, the previously loaded working firmware remains available. '
        'Compiler Problems can take you back to the affected source line.\n\n'
        'Runtime UART text, plots and captured signals live in Runner, separately from build output. Support describes the implemented hardware and simulation limits.\n\n'
        'Ctrl+Alt+1–4 switches between Circuit, Code, Runner and Info. A panel’s ↗ button opens that tool in a separate window sharing the same chip; closing it docks the tool back.'),
}

COMPONENTS = {
    'led': ('LED', 'An LED shows the digital state of its signal port. Connect signal to a GPIO output, for example pico:GP25. '
            'Your firmware selects the GPIO function, enables its output and writes HIGH/LOW.\n\n'
            'This is a logic indicator: the simulator does not calculate LED current or resistor values. '
            'Use a Probe or Logic analyzer to inspect changes over time.'),
    'button': ('Button', 'A button supplies an interactive digital input through its signal port. Connect it to a GPIO input, then press and hold the button on the circuit in Runner. '
               'Release it to end the press.\n\n'
               'The pin’s pull configuration and firmware determine the observed input state. The bundled blink example uses GP14 for its speed-control button. '
               'A button remains clickable in Runner even though wiring and component positions are locked.'),
    'probe': ('Probe', 'A Probe observes the digital state of its signal port without driving it. Connect it to a GPIO or an existing net. '
              'Use it to label a signal you want to watch.\n\n'
              'For timestamps, transitions and measurements, use Runner → Logic analyzer and enter that GPIO number. '
              'HIGH, LOW, FLOATING and CONFLICT describe simulated digital logic states.'),
    'pullup': ('Pull-up', 'A pull-up supplies a weak HIGH state on its signal port. Connect it to a digital net that otherwise floats. '
               'An actively driven signal takes precedence over a weak pull.\n\n'
               'This models digital pull behavior, not an electrical resistance or current. GPIO pad pulls can also be configured by the firmware.'),
    'pulldown': ('Pull-down', 'A pull-down supplies a weak LOW state on its signal port. Connect it to a digital net that otherwise floats. '
                 'An actively driven signal takes precedence over a weak pull.\n\n'
                 'This models digital pull behavior, not an electrical resistance or current. GPIO pad pulls can also be configured by the firmware.'),
    'i2c_sensor': ('I²C register sensor', 'A virtual I²C sensor exposes registers that firmware can read through the modeled I²C controller. '
                   'Connect sda and scl to the GPIOs configured by your firmware; the bundled workbench uses GP4 and GP5 for I²C0.\n\n'
                   'The default 7-bit device address is 0x48. Change it in Component details and use the same address in firmware. '
                   'Runner → Bus inspector shows requests, replies and missing-device acknowledgments.'),
    'sdcard': ('SD Card (SPI)', 'Connect MOSI to GP19, MISO to GP16, SCK to GP18 and CS to GP17 for SPI0. Use a separate active-low SIO output for each card.\n\n'
               'Choose capacity in Component details. Apply the circuit, then open Runner → Add widget → SD Card. Eject to format or import an image, then insert it before running firmware. '
               'Use raw sectors without formatting. Ctrl+S stores an independent image in the project storage folder.'),
    'spi_loopback': ('SPI loopback', 'A virtual SPI device returns the bytes transmitted to it. Wire mosi, miso, sck and cs to the controller pins used by your firmware. '
                     'The bundled workbench uses GP19, GP16, GP18 and GP17 respectively.\n\n'
                     'Use it to test SPI transfer code, then examine the exchanged bytes in Runner → Bus inspector. '
                     'Transfers are modeled at transaction level, not as electrical or clock-edge waveforms.'),
    'ssd1306': ('SSD1306 OLED', 'A virtual 128×64-pixel monochrome OLED using the supported I²C SSD1306 profile. '
                'Connect sda and scl to the controller pins in your firmware; the dashboards use GP4 and GP5 for I²C0.\n\n'
                'The default address is 0x3C; 0x3D is also supported. Set the same address in firmware and Component details. '
                'The display updates when firmware sends supported commands and pixel data. This component uses I²C rather than SPI.'),
}

CONTROLS = {
    'execution': ('Run, pause, step and reset',
        'These controls operate on the firmware currently loaded into the simulated chip.\n\n'
        'Normal mode runs continuously with F5. Selecting Step mode resets the program and pauses before its first instruction. '
        'In Step mode, F5 or F10 executes one machine instruction and pauses again. Reset starts stepping again from the beginning. '
        'Switching to Normal keeps the current position paused until Run. ROM programs start stepping inside ROM. '
        'This is machine-instruction stepping, including for MicroPython firmware; Python uploads and file transfers use Normal mode.\n\n'
        'Run (F5 in Normal mode): start or resume both cores. If wiring is pending, Apply + Run applies it and restarts execution first. '
        'Changing source text alone does not rebuild it; use F7 before running edited C.\n\n'
        'Pause (F6): halt both cores while keeping registers, RAM and circuit state available for inspection.\n\n'
        'Step instruction (F10): execute one machine instruction on the next runnable core. With sleeping cores, virtual time may advance to the next wake event. '
        'This does not step an entire C statement.\n\n'
        'Reset (Ctrl+R): restart the loaded program from its startup state. The circuit design and editor text remain available. '
        'Runtime flash is a separate persistent artifact; reset is not a replacement for saving or exporting it.'),
    'startup': ('Firmware startup mode',
        'Startup describes how firmware is built and started; choose the mode that matches the source. Selecting a different mode keeps the current program until a build succeeds.\n\n'
        'Direct load: freestanding C with a vector table and reset_handler(). The simulator starts at the supplied reset entry; no boot ROM is executed. '
        'Use this for the bundled low-level register examples.\n\n'
        'SDK shortcut: C using Pico SDK startup and usually main(). It skips the physical ROM/boot2 boot path and uses the supported SDK startup profile. '
        'Edited SDK sources need the local SDK/toolchain.\n\n'
        'ROM boot: execute the prepared official ROM for the selected chip. Pico uses B2 and boot2; Pico 2 uses A2 and a validated ordinary Arm Secure PICOBIN image. '
        'This needs the matching local ROM and a compatible flash/UF2/ELF image. Signed, encrypted, partitioned and standalone Non-secure RP2350 images are unavailable. '
        'The MicroPython profile uses ROM boot.\n\n'
        'Changing modes does not convert reset_handler() into main(), add vectors, or install missing tools. See Help → ROM and compiler setup or Pico SDK setup.'),
    'build': ('Build and load / Run Python',
        'F7 applies changes to the program, rather than simply saving the editor text.\n\n'
        'For C, Build + Load compiles the source and loads the new firmware only after a successful build. Failed or cancelled builds preserve the previously loaded program. '
        'For an attached SDK project, select a target and save source files when prompted.\n\n'
        'For MicroPython, Run Python uploads and executes the source through the UART raw REPL. Look in Runner → Serial for output or exceptions.\n\n'
        'Pending circuit changes must be applied first. C builds keep the editor available; typing during a build belongs to the next build. '
        'Info → Build & logs contains detailed output. Ctrl+S saves files without compiling or uploading.'),
    'playback': ('Playback speed',
        'Choose the target speed of simulated time relative to real time. At 0.1×, one simulated second is presented over about ten real seconds; 1× targets real-time playback.\n\n'
        'This is useful for watching LEDs, waveforms and inter-core activity. It does not change the functional CPU clock, register configuration or event timestamps. '
        'Heavy workloads can run slower than the selected target. Pausing and stepping remain available.'),
    'clock': ('Functional CPU clock',
        'This is the simulator’s approximate instruction-timing clock, in hertz, from 1,000 to 133,000,000 Hz on Pico or 150,000,000 Hz on Pico 2. Timing is functional rather than cycle accurate.\n\n'
        'One executed instruction on either core advances one aggregate timing tick. When both cores are busy they share that rate. '
        'The clock also determines how functional timing advances relative to timers and modeled peripherals.\n\n'
        'Apply + Reset commits the value and restarts the chip, clearing execution state and breakpoints. Merely typing a value does not apply it. '
        'Use Playback speed if you only want the on-screen simulation to move slower without restarting it.'),
    'instructions': ('Run a fixed number of instructions',
        'Run N executes the selected instruction budget and then pauses. The count is shared across both simulated cores, from 1 to 1,000,000 instructions.\n\n'
        'A breakpoint or fault can stop execution before the whole budget is used. Sleeping and device events can advance virtual time while the scheduler finds runnable work. '
        'Use this to advance a bounded amount of firmware work, or F10 for one instruction. Apply pending circuit changes before using it.'),
    'cpu': ('CPU0 registers and breakpoints',
        'This inspector shows core 0’s register values. Use Cores to inspect each core’s state. Values are displayed in hexadecimal.\n\n'
        'R0–R12 are general-purpose registers. SP is the stack pointer, LR is the return/link register, PC is the current instruction address, and xPSR contains processor status and flags. '
        'Changed values are highlighted as snapshots arrive. Pause with F6 for a stable inspection point.\n\n'
        'The address/function field adds or removes an execution breakpoint. The list shows active breakpoints; activate an entry to remove it. '
        'Source-line mapping requires matching debug information. F10 advances one machine instruction, not one source line.'),
    'breakpoint': ('Breakpoint address or function',
        'Enter an executable address such as 0x10000008, or a function name available in the loaded ELF’s symbols, then choose Toggle breakpoint. '
        'Toggling the same address again removes it.\n\n'
        'Execution pauses when that address is reached. Address breakpoints apply to the shared program on either core. '
        'A function name needs symbol information; a source-line breakpoint with F9 additionally needs matching C source and debug metadata. '
        'Rebuild edited source before relying on source mapping.'),
    'memory': ('Memory address and inspection',
        'Enter the address of the first byte to inspect. The visible panel updates automatically. Use a 0x prefix for hexadecimal, for example 0x20000000 for the start of SRAM. '
        'Plain digits are parsed as decimal. The chip inspector shows up to 128 bytes of SRAM or flash. Add a Memory widget to select another length or watch several ranges.\n\n'
        'SRAM starts at 0x20000000 and mapped flash at 0x10000000 on both boards. The last SRAM byte is 0x20041FFF on Pico or 0x20081FFF on Pico 2. '
        'Boot ROM access depends on the active startup mode and loaded ROM. Unsupported or unmapped regions produce a diagnostic.\n\n'
        'The visible memory panel refreshes automatically during execution and after each step, reset or load. '
        'Changing the address selects another live range. Detached memory panels also update. '
        'Reads are side-effect-free debug peeks: inspecting FIFO registers does not consume their data. '
        'Unsupported addresses show a message in the panel while execution continues. Pause for a stable snapshot.'),
    'adc': ('ADC input samples',
        'Each slider supplies a simulated 12-bit ADC sample, from 0 to 4095, for ADC0–ADC3 on GPIO26–GPIO29. '
        'ADC4 supplies the internal temperature sensor’s raw sample; it is not a temperature in degrees. '
        'Pico 2 firmware must configure external pins for analog input and enable the temperature sensor before sampling ADC4. '
        'For example, 2048 is about halfway through the numeric input range.\n\n'
        'Firmware sees this value when it uses the modeled ADC. The slider does not directly change your C variables or automatically connect an analog circuit. '
        'Use it to test sensors, thresholds and ADC-dependent logic while the program runs.'),
    'pwm': ('PWM frequency and duty cycle',
        'This read-only table summarizes the configured PWM slices. Hz is the derived functional frequency; A % and B % show the output duty cycle for each channel.\n\n'
        'Pico 2 has twelve slices and two wrap IRQ outputs. Phase-correct mode doubles the period; DIV=0 encodes divide-by-256. '
        'Only slices 0–7 have GPIO outputs on RP2350A. CC/TOP updates while running take effect at the next wrap, so the table can show a pending configuration.\n\n'
        'Your firmware programs the PWM registers. This table reports that configuration rather than overriding it. '
        'The simulator uses approximate functional timing; it does not solve electrical LED brightness or analog waveforms.'),
    'serial': ('Serial UART and MicroPython REPL',
        'The console shows UART0 text emitted by the simulated firmware. For MicroPython it also carries the supported interpreter’s UART REPL, program output and exceptions.\n\n'
        'Type text in the input field and press Enter or Send. A newline is appended. The firmware must read UART input to use it; a message typed here is not C source code.\n\n'
        'In MicroPython, Interrupt Python sends the interpreter interrupt sequence so you can stop a running script and return to the prompt. '
        'This is separate from F6, which pauses the entire simulated chip. File transfers require an idle REPL.'),
    'save': ('Saving project files',
        'Ctrl+S saves the circuit, editor source and available firmware/linker/ROM files in a project folder. '
        'On the first save, choose or create a folder; later saves reuse it. circuit.json describes the project and refers to the separate source file.\n\n'
        'For a C demo the usual files are circuit.json, main.c, direct.ld and firmware.elf. MicroPython uses main.py and firmware.uf2. '
        'Existing source filenames and imported SDK source-tree structure are preserved. Use Save project as… to copy the project to another folder.\n\n'
        'Saving does not compile edited C or upload Python; use F7 for that. The firmware file is the last available build. '
        'Files inside the simulated Pico’s runtime flash are separate: use Export flash image to preserve them.'),
    'label': ('Component label',
        'Give the selected component a short description, such as Status LED or Reset button, then choose Update component. '
        'This changes its displayed label, not its unique ID, wiring or firmware pin number.\n\n'
        'Labels can contain up to 256 characters. Changing a label does not restart execution. Save with Ctrl+S to keep it in the project.'),
    'i2c': ('I²C device address',
        'Set the selected virtual I²C device’s 7-bit bus address in hexadecimal, then choose Update component. '
        'The register sensor accepts 0x08–0x77; the SSD1306 OLED accepts 0x3C or 0x3D.\n\n'
        'This is a bus device address, not a CPU memory address or GPIO number. Firmware must send transactions to the same address. '
        'For example, an OLED configured at 0x3C will not acknowledge a transaction to 0x3D.\n\n'
        'Pause before changing the device. Apply circuit + Reset activates the new bus configuration; Ctrl+S saves it.'),
    'ports': ('Ports and connections',
        'A port name identifies a connection endpoint. pico:GP25 is logical GPIO25 on the chip; led1:signal is the signal port of component led1. '
        'GPIO numbers are not physical Pico header pin numbers.\n\n'
        'Choose a first port and press Connect ports, then choose a second port and press it again. Clicking two canvas ports does the same thing. '
        'Escape or Cancel wire abandons the unfinished connection. Disconnect removes the selected port’s wires.\n\n'
        'The net details list all connected endpoints and their HIGH, LOW, FLOATING or CONFLICT state. FLOATING means no driven value; CONFLICT indicates incompatible drivers. '
        'Wiring is editable only in Circuit while paused. Apply circuit + Reset activates pending wiring.'),
}
