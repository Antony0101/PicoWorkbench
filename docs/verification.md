# Verify a stopped program

**Runner → Add widget → Verification** lets you compare a buffer, GPIO pins and
registers at the same point in execution. Add several widgets to keep different
sets of checks on screen, or choose **Layout → Verification** for a ready-made
dashboard.

## Try it in a minute

From a source checkout with [ARM GCC](getting-started.md#build-your-own-c-code)
installed, open **File → Examples → Verify an array and GPIO25 · Pico 2 C** or run

```sh
.venv/bin/rp2040-sim gui examples/verification/array
```

1. Choose **Normal mode**, press **F7** to build and load, then **F5** to run.
   The program fills a 64-byte array, XORs every byte with `0F`, drives GPIO25
   high and stops at a `bkpt` instruction.
2. In Runner select **processing.json** in the Verification widget and press
   **Check now**. All five checks should pass, including the output array and
   Core 0's `R0` value of 42.
3. To see a mismatch, use **Save project as…** to work in a copy. Change the
   first `A5` in `checks/output.txt` to `00` and save it in your editor.
   Press **Check now** again. The first output byte shows expected `00` and
   actual `A5`. Revert the edit to restore the passing check.

The screenshot shows a different example with three deliberately changed
reference bytes in a 512-byte SD card readback.

![Runner highlighting expected and actual bytes alongside CPU and memory](images/verification.png)

## Set up your own checks

1. Choose **+ Add check**. Give it a name and select Memory, GPIO pin, CPU
   register or Peripheral register. The first check creates a suite. Use
   **More → New suite…** to start another. **Load…** accepts a JSON suite
   or opens the memory form for a binary or text file.
2. For memory, enter a start address such as `0x20000000` or select **ELF
   global variable** and type the name of your buffer. Enter a length in
   bytes or the inclusive end address. The form calculates the other field.
   Leave both empty to infer the length from the pattern.
3. Choose the expected data. For a quick test enter `AA 55 ?? 00` as
   hexadecimal bytes. A `.txt` file defaults to hex. Select **UTF-8 text file**
   to compare its literal contents. **Binary file** compares raw bytes.
4. **Ctrl+S** saves the project, including its `checks/` folder. The widget's
   **Save** button writes all pending suites and references. For a project
   without a folder it opens the project save dialog.
5. Pause execution, step with **F10**, or let a breakpoint stop the program.
   Press **Check now** to compare every enabled row against that stopped state.
   This is the only action that runs comparisons. It leaves execution,
   simulated time and peripheral FIFOs unchanged.

Double-click a row to edit it or uncheck its box to skip it. **More** includes
duplicate and delete actions. Removing a check keeps its reference file.
To record a known good result, choose **Capture current bytes…** in the memory
form or in **More** for the selected memory check. Supply a range or a sized
global variable and choose a `.bin` name. Capture changes the check to compare
every captured byte exactly. Saving under an existing name affects all checks
that reference that file and requires confirmation.

### Read the result

- **Failed** means a value differed. **Error** means the check could not be
  evaluated, for example because a file or symbol was missing, a CPU was
  waiting for launch, or an address was unreadable. Other checks still run.
  **Failures only** shows both kinds of problems.
- Select a memory result to see the matched, different and ignored byte counts.
  Red marks differences. Muted bytes are ignored and excluded from the match
  percentage. **First**, **Prev** and **Next** navigate individual differences.
  **Differences only** lists their addresses, offsets, masks and masked XOR
  values. Choose Hex, Decimal or ASCII. **Open in Memory** adds a live viewer
  at the selected difference, or at the start of a matching block.
- **More → Copy differences** copies up to 10,000 differences from the selected
  block. **Export results…** writes the full report as JSON or CSV, including
  the board, stop location, instruction count, simulation time and every
  differing byte. Save reports outside `checks/` to keep the suite list tidy.
- **Outdated** means execution, inputs or expectations changed. Press **Check
  now** again. Resetting or loading firmware clears results. Layouts remember
  the selected suite. Each widget keeps its own results.

## Edit files outside PicoWorkbench

Each suite is a UTF-8 JSON file in `checks/` beside `circuit.json`. When you
load a suite from another folder, PicoWorkbench copies it and its referenced
patterns into the project on save. Duplicate filenames get a numeric suffix.
Edit the project copies after saving. The original files stay untouched.

Runner detects changes to saved suites and their inputs. **Reload** reads
them again and asks before discarding pending edits. If an external edit
conflicts with an unsaved change to the same file, choose **Reload** to keep
the disk version or **Save project as…** to preserve your version separately.

### Version 1 JSON

This example checks a repeated pattern, a pin, a CPU register and one bit
of the SIO output register. The memory check covers 16 bytes ending at
`0x2000000F`. Adjust it to the data produced by your program.

```json
{
  "version": 1,
  "name": "After processing",
  "checks": [
    {
      "name": "Four records",
      "type": "memory",
      "address": "0x20000000",
      "end": "0x2000000F",
      "expected": "AA 55 ?? C0",
      "mask": "FF FF FF F0",
      "repeat": true
    },
    {"name": "LED", "type": "gpio", "pin": 25, "field": "input", "expected": "HIGH"},
    {"name": "Return value", "type": "cpu", "core": 0, "register": "R0", "expected": 42},
    {
      "name": "SIO bit 25",
      "type": "peripheral",
      "address": "0xD0000010",
      "expected": "0x02000000",
      "mask": "0x02000000"
    }
  ]
}
```

Each check needs a `name` and a `type`. Add `"enabled": false` to skip a check.
Use decimal integers or quoted `0x` numbers for addresses, lengths and
register values.

| Type | Location and expected data |
| --- | --- |
| `memory` | Use `address` or `symbol`, optionally `length` or inclusive `end`. Supply either `expected` or `file`. |
| `gpio` | Use the logical GPIO `pin` number. The default `field` is `input` with `HIGH`, `LOW`, `FLOATING` or `CONFLICT`. Use `output` for the HIGH/LOW latch or `direction` for `IN` or `OUT`. |
| `cpu` | Select `core` 0 or 1 and a `register` from R0–R15, SP, LR, PC, xPSR, MSP, PSP, CONTROL or PRIMASK. The core must be launched. |
| `peripheral` | Use the aligned `address` of a 32-bit register supported by the debugger's read-only inspection. Banked registers use Core 0. Addresses depend on the board. |

For CPU and peripheral checks, `mask` is an optional 32-bit number. Only
bits set in the mask are compared. The table shows the full register values.

### Memory patterns and limits

- `"format": "hex"` is the default. Write pairs of hex digits in increasing
  address order. Whitespace and `#` comments are ignored. A whole byte `??`
  matches anything. A memory `mask` contains one hex byte for the entire
  pattern or one per pattern byte. `F0` checks the upper four bits. `00`
  ignores a byte. An entirely ignored check is an error.
- `"format": "text"` uses exact UTF-8 bytes including spaces, line breaks
  and any final newline. `"format": "binary"` requires a file. For example,
  use `"symbol": "received", "format": "binary", "file": "ramp.bin"` in a
  memory check. File paths are relative to the suite directory. Avoid
  absolute paths, parent traversal and symbolic links.
- `"repeat": true` repeats the pattern and its mask. The length must hold
  a whole number of repetitions. Without an explicit length, repeating over
  a sized symbol fills that object. Otherwise the default length is one
  pattern. Without repeat the expected data must match the range length.
- Symbols use global or weak data objects from the loaded ELF. Rebuild with
  **F7** if using a stripped demo. Use addresses for raw images or missing
  symbols. The range must stay inside the object when its size is known and
  fit in one readable memory region. Use peripheral checks for MMIO.
- A suite supports 512 checks, up to 4 MiB per memory range and 16 MiB of
  memory comparisons per run. Each input file can be up to 16 MiB.

### More examples

- Open [the two-core demo](../examples/multicore.json), rebuild with **F7**,
  run until the first UART count and pause. Load
  [multicore.json](../examples/verification/multicore.json) to check the
  core identifiers, Core 1 stack and LED direction.
- Open [raw SD sectors](../examples/sdcard-raw-c.json), rebuild and run to
  the breakpoint. Load [sd-readback.json](../examples/verification/sd-readback.json)
  to compare the received sector with [ramp.bin](../examples/verification/ramp.bin)
  and verify the completion flag, chip select and SPI register.
