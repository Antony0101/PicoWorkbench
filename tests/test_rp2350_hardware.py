"""Compiler-built RP2350A peripheral oracles using documented DS4 registers."""
from pathlib import Path
import shutil
import struct
import subprocess

import pytest

from rp2040_sim.engine import Drive, Engine, SimulationError, Stop

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'firmware/rp2350_phase2/hardware.c'
LINKER = ROOT / 'firmware/rp2350_phase2/cpu.ld'


@pytest.fixture(scope='module')
def images(tmp_path_factory):
    if not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('Arm cross compiler required for peripheral fixtures')
    root = tmp_path_factory.mktemp('rp2350-hardware')
    cache = {}

    def compile(case, address=0, value=1):
        key = case, address, value
        if key not in cache:
            output = root / f'hardware-{case}-{address:x}-{value:x}.elf'
            subprocess.run([
                'arm-none-eabi-gcc', '-mcpu=cortex-m33', '-mthumb', '-O1', '-g',
                '-ffreestanding', '-nostdlib', '-Wl,--build-id=none', '-T', str(LINKER),
                f'-DCASE={case}', f'-DFAULT_ADDRESS=0x{address:x}u',
                f'-DFAULT_VALUE=0x{value:x}u', str(FIXTURE), '-o', str(output),
            ], check=True, capture_output=True, text=True)
            cache[key] = output
        return cache[key]

    return compile


def finish(engine, budget=257):
    events = []
    for _ in range(10000):
        reason = engine.run(1_000_000, budget)
        events.extend(engine.events())
        if reason != Stop.BUDGET:
            return reason, events
    pytest.fail('Peripheral fixture exceeded its bounded instruction budget')


def results(engine, count):
    return struct.unpack('<' + 'I' * count, engine.peek(0x20081000, count * 4))


def test_gpio_isolation_mux_output_enable_and_sio_offsets(images):
    with Engine(board='pico2') as engine:
        engine.load(images(1))
        assert finish(engine)[0] == Stop.BREAKPOINT
        r = results(engine, 13)
        bit = 1 << 25
        assert r[:2] == (0x116, 31)
        assert not r[2] & bit
        assert r[3] & bit
        assert r[4] & ((1 << 9) | (1 << 13) | (1 << 17)) == (1 << 9) | (1 << 13) | (1 << 17)
        assert r[4] & (1 << 26)  # IRQTOPROC is independent of interrupt masks.
        assert not r[5] & bit and not r[6] & bit
        assert r[7:11] == (0, 0, 0, 0)
        assert not r[11] & (1 << 17)
        assert r[12] & bit


def test_both_uart_receive_interrupts_use_the_second_nvic_bank(images):
    with Engine(board='pico2') as engine:
        engine.load(images(2))
        engine.uart(b'A', port=0, time_ns=100_000)
        engine.uart(b'B', port=1, time_ns=200_000)
        reason, events = finish(engine)
        assert reason == Stop.BREAKPOINT
        assert results(engine, 6) == (1, 1, ord('A'), ord('B'), 0, 0)
        assert [(e.source, e.value) for e in events if e.kind == 2] == [(0, 65), (1, 66)]
        enabled, pending, levels, active = engine.cores().core[0].irq_banks[1]
        assert enabled == 6
        assert not (pending | levels | active) & 6


def test_both_timers_wake_wfi_with_independent_tick_periods(images):
    traces, states = [], []
    for budget in (1, 17, 257):
        with Engine(board='pico2') as engine:
            engine.load(images(3))
            reason, trace = finish(engine, budget)
            assert reason == Stop.BREAKPOINT
            r = results(engine, 5)
            assert r[:3] == (1, 1, 12)
            assert r[3] >= 100 and r[4] >= 60
            assert bytes(e.value for e in trace if e.kind == 2) == b'ab'
            assert int.from_bytes(engine.peek(0x400b0020), 'little') == 0
            assert int.from_bytes(engine.peek(0x400b8020), 'little') == 0
            traces.append(trace)
            states.append(engine.snapshot())
    assert traces[0] == traces[1] == traces[2]
    assert states[0] == states[1] == states[2]


def test_timer_latching_aliases_lock_reset_and_tick_enable(images):
    with Engine(board='pico2') as engine:
        engine.load(images(4))
        assert finish(engine)[0] == Stop.BREAKPOINT
        r = results(engine, 12)
        assert r[:6] == (6, 0xabcdef01, 0x12345678, 4, 2, 2)
        assert not r[6] & (1 << 23)
        assert r[7:10] == (0, 0, 0)
        assert r[10:12] == (3, 0)


def test_reset_holds_io_and_pad_writes_without_resetting_sio(images):
    with Engine(board='pico2') as engine:
        engine.load(images(5))
        assert finish(engine)[0] == Stop.BREAKPOINT
        assert results(engine, 7) == (31, 0x116, 31, 0x116, 1 << 25, 1 << 25, 0x111111)


def test_gpio_interrupt_override_is_independent_of_input_override(images):
    with Engine(board='pico2') as engine:
        engine.load(images(6))
        engine.gpio(4, Drive.HIGH, time_ns=100_000)
        engine.gpio(4, Drive.LOW, time_ns=200_000)
        assert finish(engine)[0] == Stop.BREAKPOINT
        count, first, second, sio_first, sio_second = results(engine, 5)
        assert count == 2
        assert first & (1 << 17) and not first & (1 << 26)
        assert not second & (1 << 17) and second & (1 << 26)
        assert sio_first & 16 and sio_second & 16


def test_timer_time_jump_keeps_low_word_alarm_comparison(images):
    with Engine(board='pico2') as engine:
        engine.load(images(8))
        assert finish(engine)[0] == Stop.BREAKPOINT
        assert results(engine, 4) == (0, 1, 1, 0)


def test_functional_clock_selection_xosc_and_pll_readiness(images):
    with Engine(board='pico2') as engine:
        engine.load(images(7))
        assert finish(engine)[0] == Stop.BREAKPOINT
        assert results(engine, 10) == (
            4, 2, 0x10000800, 0x80001002, 0xfabaa2,
            0x81001002, 0x80001002, 0x80000001, 0x62000, 0x1fffffff,
        )


@pytest.mark.parametrize('address,value,match', [
    (0x50500000, 1, 'RP2350'),  # No fourth PIO block.
    (0x50000600, 1, 'RP2350'),  # Reserved DMA register.
    (0xd0000078, 1, 'RP2350'),  # No M0 divider fallback on M33.
    (0x40034030, 0x101, 'RP2350'),  # RP2040 UART address is not UART0 here.
    (0x40054000, 1, 'RP2350'),  # RP2040 TIMER address is not TIMER0 here.
    (0x40028004, 30, 'mux'),  # Reserved function cannot act as SIO; SPI=1 is supported.
    (0x400380c4, 1, 'RP2350'),  # Beyond all 48 physical pad registers.
    (0x40068000, 1, 'RP2350'),  # BUSCTRL is outside the accepted profile.
    (0x4010803c, 1, 'RISC-V'),
    (0x40010040, 0x20000, 'dividers'),
    (0x40070048, 4, 'DMA'),
    (0x20082000, 1, 'RP2350'),  # First byte beyond physical SRAM.
    (0x10400000, 1, 'RP2350'),  # First byte beyond Pico2 flash.
])
def test_unsupported_peripherals_and_memory_bounds_fail_explicitly(images, address, value, match):
    with Engine(board='pico2') as engine:
        engine.load(images(0, address, value))
        with pytest.raises(SimulationError, match=match):
            finish(engine)


def test_uart_peek_does_not_consume_received_data(images):
    with Engine(board='pico2') as engine:
        engine.load(images(2))
        engine.uart(b'A', time_ns=0)
        assert engine.run(0, 1) == Stop.DEADLINE
        assert engine.peek(0x40070000) == b'A\0\0\0'
        assert engine.peek(0x40070000) == b'A\0\0\0'
        engine.uart(b'B', port=1, time_ns=200_000)
        assert finish(engine)[0] == Stop.BREAKPOINT
        assert results(engine, 4) == (1, 1, 65, 66)
