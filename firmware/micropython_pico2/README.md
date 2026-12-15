# Pico 2 Arm MicroPython UART profile

This board configuration uses the pinned unmodified MicroPython 1.26.1 RP2 port
and its own pinned SDK dependency. It selects `pico2` / `rp2350-arm-s`, UART0
REPL, a 3 MiB LittleFS partition, USB disabled and Python threads disabled. It has separate firmware,
provenance and A2 ROM identity from the RP2040 profile.

Build with `tools/prepare_micropython_pico2.py`. RISC-V, wireless boards and USB
REPL are outside this profile. See `docs/rp2350-phase8.md` for measured runtime
acceptance and limitations.
