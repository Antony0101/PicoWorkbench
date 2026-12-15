# Unmodified Pico examples

The source files and subdirectory CMake files come byte-for-byte from
Raspberry Pi's `pico-examples`, tag `sdk-2.2.0`. `provenance.json` records the
commit, archive digest and individual file digests. The root CMake file is our
test harness. The original BSD 3-Clause license is in `LICENSE.TXT`.

The acceptance test uses the ordinary Pico SDK GPIO, float and double defaults
on `pico2` / `rp2350-arm-s`. The simulator still starts at the vector reset
handler using its bounded SDK ROM shortcut. This does not test authentic flash
boot, USB, or arbitrary Pico examples.
