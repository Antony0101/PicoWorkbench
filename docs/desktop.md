# Desktop workflow

Launch `.venv/bin/rp2040-sim gui`. Choose **File → New project / examples…**
or press Ctrl+N for C blink, MicroPython, buses, PIO, DMA or two cores.
The older direct example entries are grouped under **File → Examples**.
Bundled C examples need no compiler; MicroPython/ROM projects need the local B2 ROM.
**Help → ROM and compiler setup** explains the existing preparation commands.

## Layout and controls

Select **Circuit / Code / Runner / Info** beside the menus, or use **Ctrl+Alt+1–4**.
Each view has its own controls and uses the same project and simulation session.

- **Circuit** contains the editable board, component controls and a sidebar with
  component summaries, ports and connections. Editing requires a paused simulation.
- **Code** contains the source editor, build/startup controls and code assistance.
- **Runner** contains Run/Pause/Step/Reset, a read-only live circuit, CPU/memory/I/O
  inspectors, and UART, logic analyzer, plotting, bus and Pico-file tools. Buttons
  on the circuit remain interactive; wiring, movement and deletion stay locked.
- **Info** contains the project overview, **Build & logs**, support details and
  getting-started guidance.
- **View** restores hidden panels, resets the layout, changes editor text size and
  exposes Advanced controls for the functional CPU clock and instruction limits.

Ctrl+J opens Runner or toggles the Output tools widget. C builds keep Code available; their output
appears in Info. F5 opens Runner and runs in Normal mode or advances one
instruction in Step mode. See the [code editor guide](editor.md)
for editing shortcuts, find/replace, code assistance and Problems.

Window geometry, workspace, panel sizes/visibility and text size are per-user
preferences. They do not change project JSON, chip timing or recorded input.
Reset layout restores a usable Circuit workspace. Playback speed changes the
relationship to wall time; applying a functional CPU clock resets execution.

Runner's **Normal mode / Step mode** selector controls execution. Selecting
**Step mode** resets the loaded firmware and pauses before the first instruction.
Use **Step instruction / F10**, or **Step / F5**, to execute one machine
instruction and pause again. **Reset / Ctrl+R** returns to instruction zero and
keeps Step mode selected. **Run → Step mode · restart from beginning** can also
restart a stepping session. A C build loads its new firmware at instruction zero.
Switch to **Normal mode**, then **Run / F5**, to continue from the current
position. Mode selection applies to the current app session.

Stepping starts at the selected startup entry: direct-load reset entry, SDK
startup or real boot ROM. It steps machine instructions, not C statements or
Python source lines. Use Normal mode for MicroPython uploads and device files;
Step mode can inspect the interpreter's firmware instructions and ROM startup.

The selected chip inspector displays live state. In **Memory**, enter a start
address and the bytes refresh automatically while the panel is visible, during
execution and after each step, reset or firmware load. Detached memory windows
also refresh. Invalid or unavailable ranges show a local message without stopping
execution. Memory reads use debug peeks and do not consume FIFO/register data.

![Circuit workspace on Linux](images/desktop.png)

## Runner dashboards

**Layout → Empty** starts a blank dashboard. Select **Add widget**, search
by name and press Enter. Add the same inspector again to compare different
addresses, pins, DMA channels or CPU cores. A single widget fills the workspace.
More widgets form a scrolling grid of one to three columns depending on window
width. The toolbar stays at the top. Click a table or text area to scroll its
contents. The circuit uses Ctrl+wheel to zoom.

- **Layout → Multicore** shows Core 0 and Core 1 side by side on wide screens.
  Each CPU, source, assembly or stack widget can independently follow a core.
  **Follow CPU** shows the most recently executed core. The scheduler still
  chooses which runnable core advances on F10.
- **Layout → GPIO monitoring** fills the screen with pin levels. Use the
  filter to select pins such as `0, 4-7, 25`. DMA and PWM use the same filter
  syntax for channels and slices. **DMA & PIO** also includes two independent
  memory ranges. Set them to the addresses used by your transfer.
- **Memory** accepts decimal and hexadecimal addresses. Choose Fixed, SP, PC
  or Stack and a length from 16 bytes to 4 KiB. Values use little-endian order.
  Stack centers on SP within SRAM. MMIO peeks read one aligned word. Amber
  highlights changes between snapshots. Running samples can span many instructions.
- **Verification** compares expected bytes, GPIO levels, CPU registers and readable
  peripheral registers. Press **Check now** while paused, after a step or at a
  breakpoint. **Layout → Verification** includes CPU, memory, GPIO, source and
  assembly alongside the checks. See [Verification](verification.md) for examples,
  external reference files and the JSON format.
- **Assembly** decodes Thumb starting at PC. Uncheck Follow PC to type an
  even address. Hover for raw bytes or double-click a row to toggle a breakpoint.
  Unsupported encodings display raw bytes. Use **Build + Load** to get C line
  information for bundled examples. The read-only source view follows the
  loaded build. External edits require rebuilding. SDK source previews require
  a matching build manifest. Optimized C can map many instructions to one line.
- **MicroPython** shows uploaded source and exception locations. In a
  MicroPython project, choose **Run → Load Python tracing firmware** and
  confirm the reset. Use **Normal mode → F7** to upload. The source widget
  samples the latest bytecode line of the uploaded script. Short lines can
  pass between updates. Imported files and native code do not have separate
  live mappings. Tracing adds guest instructions and changes timing. F10
  continues to step an ARM instruction. Reload project firmware from Run
  or reopen the project to return to the normal profile. Export any modified
  simulated flash before replacing firmware. Use **Refresh** in Pico files
  when the REPL is already connected.
- **Output tools** and **Chip inspector** retain the original tabbed tools.
  Serial, plotter, ADC and Pico files move out of their groups when added
  separately. Removing the widget returns the tool to its group. UART0
  supports input and UART1 is a monitor.

Drag the dotted header grip to move a widget, drag the lower corner to resize,
or use **⋮** for keyboard-accessible sizing, movement, duplication and removal.
The diagonal arrow opens a separate window. Closing it docks the widget.
**Layout → Lock layout** protects against accidental moves. Project layouts
are remembered in desktop settings. Save a named layout for reuse, or import
and export layouts as JSON. Layout files contain widget settings and addresses,
without program source, simulated memory or execution state.

**View → Appearance** controls the interface font, debugger font and compact
spacing. Ctrl++, Ctrl+- and Ctrl+0 change or reset the scale independently of
the code editor.

![Runner with synchronized source, instructions and registers](images/runner.png)

## Help for forms and controls

Small **?** buttons beside form labels, toolbars and panel headers explain their
controls. The question mark beside the four view switches follows the selected
view. The component selector’s question mark explains the selected device, with
ports and example wiring. The inspector question mark follows CPU0, Memory, I/O,
PIO, DMA or Cores.

Focus a field or button and press **F1** for its explanation. For example, F1 in
the memory address field explains hexadecimal addresses and the 128-byte read;
the I²C address field explains device addresses and the supported ranges.
Short hover tips are also available. **Help → Help for focused control** opens
the same reader.

The help window is separate and nonmodal, so the simulation can continue while
you read. Opening help does not run, apply, save, install or delete anything.
Closing it returns keyboard focus to the original control. Question marks and
F1 also work in detached panels, setup dialogs and text-entry forms. Enter on a
question mark opens help rather than accepting the surrounding form.

Help covers component settings and wiring; startup, build and execution controls;
registers, memory and timing; UART, logic analysis, plotting and buses; Pico files;
Find/Replace and Problems; and SDK/language-server setup. Explanations include
examples, units, requirements and the effects of actions such as reset, export
and deleting a file.

![Contextual help for memory inspection](images/context-help.png)

## Separate panel windows

Use the **↗** button beside the editor header, output tabs or inspector selector
to open the current panel in a separate window. Output tabs and the editor header
also offer **Open in separate window** through their context menus. The circuit
canvas and main simulation controls stay in the main window.

The editor, five runtime outputs, six chip inspectors, component details, project
overview, build logs and support details detach independently.
Every window shares the same running chip, source buffer and capture history.
View switches affect docked panels; floating panels stay visible.
The complete editor moves together, including Find, Problems and code assistance.

Use **Dock back**, or close the floating window, to return a panel to its original
position. Its destination becomes visible: editor to Code, runtime tools to Runner,
component details to Circuit, and project information or logs to Info. Closing a panel
does not discard source, stop execution or prompt to save. **Show main window**
brings the circuit and main controls forward.

**View → Panels** lists every tool, including detached ones. Each entry offers
**Show / Focus**, **Open in separate window** and **Dock back**. **Dock all panels**
returns everything without changing the workspace. **View → Reset layout** also
returns every panel and restores the default Circuit layout. Empty output or
inspector groups collapse; their visibility toggles are disabled until a tool
returns. Ctrl+J controls the docked Runner output group.

Save, Run, Pause, F7, F9 and instruction-step shortcuts work from floating windows
for their owning session. Editor shortcuts remain local to the editor. Text undo
affects the focused editable field; circuit undo requires focus on the canvas or
Properties controls. F9 still requires matching C source and debug information.
Build errors, diagnostic clicks and opening Pico files find the existing editor or
output window wherever it is located.

Floating status, positions, sizes and selected docked tools are per-user settings.
They restore on the next launch. Windows from a removed monitor are moved back
onto an available screen. Project files do not contain layout or capture data.
Exact window placement remains subject to the window manager, especially on Wayland.
Closing the main window applies the existing source and flash save protections
and closes the entire session; cancelling keeps all panel windows available.
Panels return to fixed home positions; arbitrary drag docking is not supported.

![The existing editor running in a separate window](images/detached-editor.png)

## Edit, apply and recover

Add parts from the visible component control or the background right-click menu.
Click two ports to wire them. A dashed preview follows the pointer; Escape cancels
without changing connections. Optional Snap rounds movement to a 16-unit grid.
The board shows logical GPIO numbers, not physical Pico header numbers.

The **Component details** sidebar in Circuit provides keyboard-accessible controls for
selecting components/ports, setting labels and I²C addresses, connecting and
disconnecting, movement, duplication and deletion. A selected net lists endpoints
and textual GPIO states. The graphics remain a functional diagram, not an
electrical current/power simulation.

Circuit edits are validated and undoable while paused. Removing parts also removes
their attached wires; undo restores both. A completed drag is one history step.
Movement and label changes do not restart the chip. Wiring/device changes remain
pending until **Apply circuit + Reset** or **Apply + Run**, which restart CPU/RAM
and clear breakpoints. ROM-mode circuit application retains modified flash files.
Modified SDK flash requires export and an explicit discard/replacement workflow;
automatic SDK flash restoration is not supported.

Ctrl+Z/Ctrl+Shift+Z undo/redo circuit changes when focus is on the canvas or
Component details controls. Editable text fields use their own undo/redo. Arrow keys
move selected canvas parts; Ctrl+D duplicates selected components and internal
connections. Delete removes the selection. Shift+F10/the keyboard menu key opens
a context menu for the focused or selected canvas object on supporting platforms.
Properties controls provide an alternative to canvas gestures.

## Source and loaded program

Saved host source files can be edited in another editor. PicoWorkbench watches
the active file and reloads a clean buffer after external saves, including
atomic file replacements. If the buffer has unsaved edits, the Code view shows
a notice and keeps those edits. **File → Reload source from disk**
(**Ctrl+Shift+R**) reloads manually, with confirmation before discarding editor
changes. **File → Automatically reload source files** controls automatic
reload and remembers the preference.

Reloading keeps the current simulation running. Press **F7** to build C or upload
Python from the updated source. F7 also checks the disk before starting, so an
unresolved disk conflict cannot silently build stale code. Missing or unreadable
files preserve the buffer. This watches the active host file; SDK builds read
other saved sources and headers normally, and device files use the Pico Files
panel. Circuit edits and the identity of the loaded program are preserved.

The execution bar identifies the loaded image and paused/running/build/upload
state. Editing C shows **Edited — rebuild required**. F7 builds a scratch copy and
loads it only after success; editing during a build leaves the newer source marked
different. A failed load keeps the previous working session. During document
replacement the editor becomes read-only until acknowledgement.

MicroPython uses **Run Python** and the raw UART REPL. The identity compares the
editor with the last uploaded source; it does not imply Python line debugging.
Uploads/programs can be interrupted through the serial panel. Output appears in
Serial · UART0, and the program returns to the interpreter when finished.

The editor has line numbers and language-appropriate highlighting. For C builds
with DWARF information, click the gutter or press F9 to toggle a mapped breakpoint.
The CPU inspector lists breakpoints; activate an entry to remove it. Address/function
breakpoints remain available without line information. The source execution marker
appears only when it matches the loaded source. Bundled ELF assets lack DWARF:
build their source to obtain line mapping. Unsupported mappings show the PC address
and retain side-effect-free memory inspection. F10 steps one instruction on the
next runnable core; it is not source-level Step Over.

Compiler errors navigate to the editor line when they refer to the same source
revision. Detailed output remains in Info → Build & logs; error banners offer
details, setup help and flash export.

## Save and close

**Ctrl+S** saves all project files. On the first save, select a project folder
or create one in the folder picker. A C demo produces `circuit.json`, `main.c`,
`firmware.elf` and `direct.ld`; MicroPython uses `main.py` and `firmware.uf2`.
An existing source filename is preserved. Configured firmware, linker and ROM
files are copied into the folder and referenced with relative paths.
Subsequent Ctrl+S presses update that folder without opening another dialog.
Saving preserves the last firmware build; use **F7** to compile source changes.

Use **File → Save project as…** to copy the project to another folder, and
**File → Open project folder…** to reopen it. **Ctrl+O** can still open its
`circuit.json`, including older standalone JSON projects. Saving an older project
with Ctrl+S creates the folder layout. Reopening a folder reads its source file,
so edits made in another editor appear in the app. Conflicting disk edits are
preserved; reopen the source or save the editor version in another project folder.

**Ctrl+Shift+S** saves a separate source copy. A modified marker compares content
with the saved project; undoing to saved content clears it. Close/project
replacement offers Save/Discard/Cancel. Canceled or failed saves leave the document
available; a failed replacement restores previously saved project files.

Runtime flash is a separate artifact. A changed MicroPython filesystem is not
stored in project JSON. Export it from File or the error-recovery controls. Closing
or replacing modified, unexported flash prompts for export/discard/cancel. Loading
the exported binary later restores its runtime files. Layout changes and clearing
output do not reset the chip or discard flash.

## Logic analyzer

In Runner, open Logic analyzer and enter comma-separated GPIO numbers, then Set.
Use zoom, pan, Fit and Follow latest independently of the simulation. Click for
cursor A; Shift+click sets B. Both cursors also have keyboard-editable fields,
accepting exact nanoseconds or values such as `250 ms` and `1 us`.

Measurements use virtual timestamps. Δt is the cursor separation. Frequency/duty
for the first selected channel require two rising edges and known digital states.
Buffer truncation or dropped events disables signal measurements until clearing
the trace starts a new capture interval. HIGH/LOW/FLOATING/CONFLICT also have
1/0/Z/! labels. This panel does not synthesize I²C/SPI pin waveforms from bus transactions.

## Validation limits

The desktop was checked through automated Qt workflows on Linux/WSLg, including
1366×768 and offscreen 100%/125%/150% scaling. Standard-widget accessibility
interfaces and keyboard alternatives were inspected. Participant usability sessions
and an Orca/screen-reader audit have not been performed. These remain open in
[Phase 2 status](../plan/phase-2/implementation-status.md).
