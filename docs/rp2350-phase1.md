# RP2350 Arm Phase 1: target profiles and project plumbing

This records the Phase 1 delivery. Current Pico 2 execution support is described
in the [Phase 2 direct-load preview](rp2350-phase2.md).

Status: implemented and validated on Linux, 2026-12-10.

Phase 1 adds explicit Pico/RP2040 and Pico 2/RP2350A Arm profiles throughout
project files, the native boundary, build identities, recordings and desktop
views. Pico 2 supports circuit/source editing and folder saving. Firmware
execution, compilation, memory access and runtime input remain gated for the
later implementation milestones.

## Try a Pico 2 project

Choose **File → New project with board… → Raspberry Pi Pico 2**, select the
**Pico 2 Arm project · edit only** starter in the examples chooser, or open
the supplied project:

```sh
.venv/bin/rp2040-sim gui --project examples/pico2.json
```

Circuit shows the Pico 2/RP2350A board and the usual stable `pico:GP0` through
`pico:GP29` endpoints. Code contains a board-specific, unbuilt starter. Ctrl+S
saves the source, matching linker and `circuit.json` in the chosen folder; it
does not generate an RP2040 firmware file. Reopening or relocating that folder
retains the target and file references.

**File → Project board…** changes an existing project's board after the usual
unsaved-source and modified-flash checks. It replaces the simulation, retains
authored source and wiring, clears firmware/linker/ROM/build associations and
marks the document unsaved. Untouched bundled starters are replaced with the
selected board's starter. Source retained across boards may need porting.
Cancel and invalid target metadata preserve the existing session.

Runner and Info identify Pico 2's capabilities while runtime values explicitly
say **Unavailable**. Run, Build + Load and runtime input are disabled. PIO2,
DMA channels 12–15, all four DMA IRQ outputs and both NVIC banks are represented;
their zero-initialized storage is not presented as live hardware state.

## Profiles and persistence

[`targets.py`](../python/rp2040_sim/targets.py) separates canonical chip
geometry from board flash/pin exposure. Unknown boards, contradictory Arm
profiles and modified/forged descriptors are rejected.

| Property | Pico | Pico 2 |
| --- | --- | --- |
| Chip / Arm profile | RP2040 / `rp2040-arm` | RP2350A / `rp2350-arm-s` |
| SRAM | 264 KiB | 520 KiB |
| Board flash | 2 MiB | 4 MiB |
| GPIO / cores | 30 / 2 | 30 / 2 |
| External IRQ slots / banks | 32 / 1 | 52 / 2 |
| PWM slices / PIO blocks | 8 / 2 | 12 / 3 |
| DMA channels / IRQ outputs | 12 / 2 | 16 / 4 |
| Generic timers | 1 | 2 |
| Maximum functional clock | 133 MHz | 150 MHz |
| Execution available | Yes, existing documented workloads | No, later milestones |

New saves use project schema 2 with explicit `board` and `arm_profile`. Schema-1
Pico projects still load as RP2040. Circuit endpoint identifiers are unchanged.
Folder saving remains transactional and keeps relative paths. Pico 2 has no
bundled executable fallback; explicit image files are validated against its
target before folder writes. RP2350 UF2/raw/ROM loading remains unavailable.

## Native and Python contracts

ABI version 1, its existing struct layouts and `sim_create(clock_hz)` keep their
RP2040 behavior. Additive functions provide target-aware construction and
capabilities:

```c
sim_create_target(SIM_TARGET_RP2350A_ARM_S, 1000000);
sim_get_target_capabilities(target_id, &caps, sizeof(caps));
sim_get_capabilities(sim, &caps, sizeof(caps));
```

Common v2 snapshots and indexed PWM/PIO/DMA/core/IRQ-bank snapshots include
version, struct size and availability. Indexed queries cover every profile
element without expanding ABI-1 arrays. Legacy fixed-layout inspection rejects
RP2350 handles instead of truncating state. Invalid sizes/indices preserve the
output buffer. The RP2350 handle has profile-sized memory allocation but creates
no CPU and exposes no simulated MMIO behavior.

```python
from rp2040_sim.engine import Engine
from rp2040_sim.project import Project

project = Project.for_board("pico2")
with Engine(target=project.target) as engine:
    assert engine.capabilities.dma_channel_count == 16
    assert len(engine.cores().core[0].irq_banks) == 2
    assert not engine.snapshot().available
```

Python checks native profile geometry and snapshot versions before decoding.
Unsupported runtime calls fail before changing session state. A live
`Simulation` cannot be retagged by mutating its project's board: board changes
require explicit reconstruction.

## Build, image and recording identities

Build APIs accept an explicit target; SDK/direct caches and schema-2 build
manifests include board, chip, Arm profile, startup, compiler flags, model version
and applicable ROM identity. CMake board/platform variables are reserved and
the configured cache is checked. Pico 2 builds reject before starting a compiler
or creating output/cache files. Editor analysis never uses the RP2040 profile
for Pico 2; analysis is explicitly unavailable for that target in this phase.

ELF validation checks architecture attributes, load ranges and contradictory
metadata before replacing a program. `EM_ARM` alone does not identify a chip;
attribute-free images use the explicitly selected project target. RISC-V,
unsupported containers, wrong target/startup/ROM identities and mismatched
firmware hashes are rejected. Explicit provenance objects and path sidecars
follow the same checks. Late build results cannot load into another target.

Recordings use schema 2 with target/model/compiler/startup/ROM identity alongside
firmware and circuit hashes. Replay validates the complete input document before
resetting a session. Schema-1 recordings remain RP2040-only. Legacy build
manifests also remain RP2040-only; an old manifest without a ROM startup identity
does not become a verified ROM build merely because the selected mode changed.

## Validation and remaining work

Target tests cover schema migration, folder relocation, source/linker identity,
transaction rollback, native ABI sizes, every highest/past-end capability index,
unavailable snapshots, board switching and cancellation, provenance rejection,
replay identity and state preservation. Existing RP2040 native, Python and
desktop tests remain part of the regression checks.

The complete suite was executed in three disjoint batches covering all 739
collected tests: **721 passed, 18 skipped, no failures or errors**. The skipped
checks require opt-in language-server or imported-SDK acceptance flags. The
prepared, hash-checked B2 ROM enabled the real ROM/MicroPython regressions.
The standalone native contract passed. A rebuilt wheel was tested outside the
checkout for RP2040 execution, Pico 2 capabilities, folder saving/opening and GUI
gates. The source archive includes the new target modules, native source,
starter assets, example and documentation.

The [recorded Phase 1 validation](benchmarks/rp2350-phase1-linux.json) identifies
the source hashes, tools, batch totals and package checks.

The implementation does not integrate the Phase 0 M33 backend prototype into
the production engine. That work, interrupts/faults and GPIO/UART/timer execution
belong to Phase 2. SDK startup, expanded peripherals, both cores, protection,
real ROM boot and MicroPython retain their later acceptance gates in the
[implementation plan](../plan/rp2350-arm.md).
