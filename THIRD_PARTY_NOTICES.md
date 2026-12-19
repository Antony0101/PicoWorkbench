# License scope and third-party notices

## Original project material

Original RP2040 Lab source code, tests, tools and documentation are licensed
under the GNU General Public License as published by the Free Software
Foundation, either version 2 of the License or, at your option, any later
version. The SPDX identifier is **GPL-2.0-or-later**. The complete GPL version 2
text is in [LICENSE](LICENSE).

The project is distributed without any warranty, including the implied warranties
of merchantability or fitness for a particular purpose, as described in that
license. Third-party material retains its existing terms and attribution; the
project's license does not relicense those dependencies or bundled assets.

## Runtime dependencies

| Component | Use and license information |
| --- | --- |
| Unicorn 2.1.4 | The production native engine statically links a private Arm-only build of the pinned GPLv2 engine, with M33 state, FP/PPB-permission changes under `bindings/unicorn/` and `engine/include/mclass_backend.h`. Upstream [README](https://github.com/unicorn-engine/unicorn/blob/2.1.4/README.md) and [COPYING](https://github.com/unicorn-engine/unicorn/blob/2.1.4/COPYING) describe its license. The separately installed Python wheel supplies the raw probe API; its BSD metadata must not be treated as the native engine's license. |
| PySide6 Essentials / Shiboken6 | Optional GUI and Python bindings. The tested wheels report `LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only`; consult the installed package notices and [Qt for Python license documentation](https://doc.qt.io/qtforpython-6/licenses.html) for the components you distribute. |
| CFFI | Native Python binding layer. The tested 2.1.1 package reports `MIT-0`; retain its packaged notices. |
| Capstone 5 | Optional desktop Thumb disassembly. The Python wheel includes the disassembly framework and its LICENSE.TXT with attribution to COSEINC and contributors. |
| pyelftools | ELF/DWARF inspection. The tested 0.33 package reports public domain; retain its packaged notices. |

The private Unicorn build is prepared by `bindings/backend.py` from the exact
2.1.4 source archive, SHA256
`ea8863f095a0136388694e5a6063afd9bb7650e30243dd6251af59c5ce5601f4`.
The build records source/patch identity in `build/unicorn-private/backend.json`
and the native `sim_backend_identity()` API. It adds named stopped-M33 state
access, restores M-profile FP and M33 PPB permission checking, and supplies the
RP2350 SAU/IDAU and bus-security hooks; installed Unicorn libraries
are not modified. Native symbols are kept private so the Python probe library
and application cannot accidentally share backend state.

Redistributors of the statically linked engine must provide corresponding
Unicorn source, notices and these patch/build sources under the engine's GPL
terms. The helper's verified source cache contains the full upstream source and
notices for that purpose; the wheel alone is not a corresponding-source offer.
Other libraries above remain separately installed dependencies. Preserve their
notices and source/build information where their terms require it.

## Bundled firmware and drivers

These files contain upstream material in addition to this project's own example
code. Preserve the accompanying full notices and provenance when redistributing
them, including when firmware is encoded as text:

| Material | Notice and provenance |
| --- | --- |
| FatFs R0.15 w/patch1 | Copyright (C) 2022, ChaN. The desktop SD adapter and Pico SDK examples use [FatFs sources and notices](firmware/sdcard/fatfs/ff.c) from `lib/tinyusb/lib/fatfs/source` in the MicroPython 1.26.1 checkout. Local configuration enables formatting and UTF-8 long names. The character conversion source retains the CP437 and case-conversion tables used by this build. Preserve the copyright, condition and disclaimer in source redistributions. |
| Compiled Pico SDK C workloads | [SDK-NOTICES.txt](python/rp2040_sim/assets/SDK-NOTICES.txt) and [sdk-provenance.json](python/rp2040_sim/assets/sdk-provenance.json): Pico SDK, pico_printf, Newlib and compiler runtime notices |
| MicroPython 1.26.1 UART firmware | [MICROPYTHON-NOTICES.txt](python/rp2040_sim/assets/MICROPYTHON-NOTICES.txt) and [micropython-provenance.json](python/rp2040_sim/assets/micropython-provenance.json): interpreter and pinned dependency notices |
| Pico 2 Arm MicroPython 1.26.1 UART firmware | Separate [MICROPYTHON-PICO2-NOTICES.txt](python/rp2040_sim/assets/MICROPYTHON-PICO2-NOTICES.txt) and [micropython-pico2-provenance.json](python/rp2040_sim/assets/micropython-pico2-provenance.json): interpreter, dependency and Cortex-M33 attribution |
| Optional line-tracing MicroPython firmware | The two UART profiles above with a bytecode line hook. Their respective notices apply. See [builder](tools/prepare_python_trace.py), [Pico](python/rp2040_sim/assets/trace-pico.json) and [Pico 2](python/rp2040_sim/assets/trace-pico2.json). |
| SSD1306 driver and inline dashboard driver | [ssd1306-LICENSE.txt](python/rp2040_sim/assets/ssd1306-LICENSE.txt) and [ssd1306-provenance.json](python/rp2040_sim/assets/ssd1306-provenance.json): upstream source, revision, checksum and license collection |

The source and build instructions for these profiles are in
[SDK startup](docs/sdk-startup.md), [MicroPython](docs/micropython.md) and
[Runtime tools](docs/runtime-tools.md). C examples use SDK 2.2.0; MicroPython uses
its own pinned SDK revision. The manifests record the exact upstream revisions
and source/archive hashes, rather than depending on an unspecified latest build.

## Locally prepared tools and ROM

The official RP2040 B2 ROM is **not bundled**. The user-directed preparation
helper downloads and verifies an upstream release, whose source and license
references are in the [boot guide](docs/boot.md#prepare-the-rom-once). Preserve
those terms if you separately redistribute a ROM.

ARM GCC/Newlib, Pico SDK source checkouts, clangd, Pyright and editor stubs are
local build/analysis tools. They are not bundled as executable tools in the
simulator package. Their own licenses still apply; the notices above cover
third-party code included in the packaged firmware, not an entire toolchain
distribution.

The explicit SDK installer downloads the verified official 2.2.0 archive into a
separate per-user directory and retains its upstream license files. The official
example preparation helper similarly retains the pinned `pico-examples` source
and notices. Its commit/archive/source hashes and BSD-3-Clause identification are
recorded in [the catalog](python/rp2040_sim/assets/sdk-examples.json). Neither
source tree is included in the simulator wheel. If you redistribute ELF files
you build, preserve the upstream example, SDK, Newlib and compiler-runtime notices
applicable to those binaries.

## Pico examples acceptance sources

`firmware/rp2350_phase3/upstream/` includes unmodified Raspberry Pi Pico
examples at commit `4c3a3dc0196dd426fddd709616d0da984e027bab` (`sdk-2.2.0`).
Copyright Raspberry Pi (Trading) Ltd., BSD-3-Clause. The full license is in
`firmware/rp2350_phase3/upstream/LICENSE.TXT`; file hashes are in
`firmware/rp2350_phase3/upstream/provenance.json`.
