"""Target counts, private-backend execution and inspection ABI contracts."""
from dataclasses import replace

import pytest

from rp2040_sim import engine as native_engine
from rp2040_sim.engine import Capabilities, DeviceRequest, Drive, Engine, SimulationError, Stop, ffi, lib
from rp2040_sim.targets import TARGETS, get_target


@pytest.mark.parametrize('target', TARGETS, ids=lambda item: item.board)
def test_native_capabilities_match_canonical_board_description(target):
    caps = Capabilities.for_target(target)
    assert caps.target_id == target.native_id
    assert (caps.flash_base, caps.flash_size, caps.ram_base, caps.ram_size) == (
        target.flash_base, target.flash_size, target.ram_base, target.ram_size)
    assert (caps.gpio_count, caps.core_count, caps.irq_count, caps.irq_bank_count) == (
        target.gpio_count, target.core_count, target.irq_count, target.irq_banks)
    assert (caps.pwm_slice_count, caps.pio_count, caps.pio_sm_count,
            caps.dma_channel_count, caps.dma_irq_count, caps.timer_count) == (
        target.pwm_slices, target.pio_blocks, target.pio_sms,
        target.dma_channels, target.dma_irq_count, target.timer_count)
    assert caps.clock_max_hz == target.max_clock_hz
    assert caps.execution_supported is target.execution_supported


def test_pico2_inspection_exposes_live_core0_and_unimplemented_banks():
    with Engine(board='pico2', clock_hz=150_000_000) as engine:
        state = engine.snapshot()
        assert state.available and not state.loaded
        assert state.stop == Stop.NO_IMAGE and not state.instructions
        assert state.clock_hz == 150_000_000
        assert len(state.registers) == 16
        assert state.registers[13] == 0x20082000
        assert state.pwm_available and len(state.pwm) == 12 and state.pwm[11] == (0, 16, 0, 65535)
        pio = [engine.pio(index) for index in range(3)]
        assert all(block.available for block in pio)
        assert len(pio[2].sm) == 4 and len(pio[2].instructions) == 32
        dma = engine.dma()
        assert dma.available and len(dma.channels) == 16
        assert len(dma.inte) == len(dma.intf) == len(dma.ints) == 4
        assert not dma.channels[15].busy and dma.channels[15].ctrl == 0
        cores = engine.cores()
        assert cores.available and len(cores.core) == 2
        assert cores.core[0].available and cores.core[1].available and not cores.core[1].launched
        assert len(cores.core[0].fp_registers) == 32
        assert [core.irq_banks for core in cores.core] == [((0, 0, 0, 0),) * 2] * 2
        assert engine.events() == []
        assert engine.snapshot() == state


@pytest.mark.parametrize('operation', [
    lambda engine: engine.load(b'not firmware', startup='sdk'),
    lambda engine: engine.load(b'not firmware', startup='rom'),
    lambda engine: engine.adc(5, 1),
], ids=['sdk', 'rom', 'invalid-adc'])
def test_later_phase_operations_rejected_before_session_mutation(operation):
    with Engine(board='pico2') as engine:
        before = engine.snapshot()
        cores = engine.cores()
        with pytest.raises((SimulationError, ValueError)):
            operation(engine)
        assert engine.snapshot() == before
        assert engine.cores() == cores
        assert engine.events() == []


@pytest.mark.parametrize('selection', [
    {'board': 'pico2', 'arm_profile': 'rp2350-riscv'},
    {'board': 'pico2', 'arm_profile': 'rp2040-arm'},
    {'board': 'pico', 'target': 'pico2'},
    {'target': replace(get_target('pico2'), flash_size=2 * 1024 * 1024)},
    {'target': replace(get_target('pico2'), execution_supported=False)},
    {'target': 'unknown-board'},
])
def test_invalid_or_forged_selection_cannot_change_an_existing_engine(selection, thumb):
    with Engine() as engine:
        engine.load(thumb.op(0x2007).elf(loop=True))
        engine.run(budget=1)
        before = engine.snapshot()
        with pytest.raises(ValueError):
            Engine(**selection)
        assert engine.snapshot() == before
        assert engine.run(budget=1) == Stop.BUDGET


@pytest.mark.parametrize('clock', [False, 999, 150_000_001])
def test_target_clock_bounds_reject_invalid_values(clock):
    with pytest.raises(ValueError):
        Engine(board='pico2', clock_hz=clock)
    with pytest.raises(ValueError):
        Engine(board='pico', clock_hz=133_000_001)


@pytest.mark.parametrize('block', [-1, True, 3, 1.5])
def test_invalid_pio_selection_preserves_empty_session(block):
    with Engine(board='pico2') as engine:
        before = engine.snapshot()
        with pytest.raises(ValueError, match='PIO block'):
            engine.pio(block)
        assert engine.snapshot() == before


def test_native_capability_output_sizes_and_unknown_target_are_transactional():
    out = ffi.new('sim_capabilities_t *')
    ffi.buffer(out)[:] = b'\xa5' * ffi.sizeof(out[0])
    before = bytes(ffi.buffer(out))
    assert lib.sim_get_target_capabilities(0xffffffff, out, ffi.sizeof(out[0])) < 0
    assert bytes(ffi.buffer(out)) == before
    assert lib.sim_get_target_capabilities(1, out, ffi.sizeof(out[0]) - 1) < 0
    assert bytes(ffi.buffer(out)) == before
    assert lib.sim_get_target_capabilities(1, ffi.NULL, ffi.sizeof(out[0])) < 0


NATIVE_V2_QUERIES = [
    ('sim_security_snapshot_v2', 'sim_security_snapshot_v2_t', (1,)),
    ('sim_fault_snapshot_v2', 'sim_fault_snapshot_v2_t', (1,)),
    ('sim_snapshot_v2', 'sim_snapshot_v2_t', ()),
    ('sim_mpu_snapshot_v2', 'sim_mpu_snapshot_v2_t', (1,)),
    ('sim_multicore_snapshot_v2', 'sim_multicore_snapshot_v2_t', ()),
    ('sim_pwm_snapshot_v2', 'sim_pwm_snapshot_v2_t', (11,)),
    ('sim_pio_snapshot_v2', 'sim_pio_snapshot_v2_t', (2,)),
    ('sim_dma_channel_snapshot_v2', 'sim_dma_channel_snapshot_v2_t', (15,)),
    ('sim_dma_irq_snapshot_v2', 'sim_dma_irq_snapshot_v2_t', (3,)),
    ('sim_core_snapshot_v2', 'sim_core_snapshot_v2_t', (1,)),
    ('sim_irq_bank_snapshot_v2', 'sim_irq_bank_snapshot_v2_t', (1, 1)),
]


@pytest.mark.parametrize('function,ctype,indices', NATIVE_V2_QUERIES)
def test_native_v2_queries_check_sizes_and_leave_canaries_untouched(function, ctype, indices):
    with Engine(board='pico2') as engine:
        query = getattr(lib, function)
        size = ffi.sizeof(ctype)
        buffer = ffi.new('uint8_t[]', size + 16)
        ffi.buffer(buffer)[:] = b'\xa5' * (size + 16)
        out = ffi.cast(ctype + ' *', buffer)
        assert query(engine.handle, *indices, out, size - 1) < 0
        assert bytes(ffi.buffer(buffer)) == b'\xa5' * (size + 16)
        assert query(engine.handle, *indices, out, size + 16) == 0
        assert out.version == 2 and out.struct_size == size
        assert out.available == 1
        assert bytes(ffi.buffer(buffer))[size:] == b'\xa5' * 16
        assert query(ffi.NULL, *indices, out, size) < 0
        assert query(engine.handle, *indices, ffi.NULL, size) < 0


@pytest.mark.parametrize('function,ctype,indices', [
    ('sim_fault_snapshot_v2', 'sim_fault_snapshot_v2_t', (2,)),
    ('sim_fault_snapshot_v2', 'sim_fault_snapshot_v2_t', (0xffffffff,)),
    ('sim_pwm_snapshot_v2', 'sim_pwm_snapshot_v2_t', (12,)),
    ('sim_pio_snapshot_v2', 'sim_pio_snapshot_v2_t', (3,)),
    ('sim_dma_channel_snapshot_v2', 'sim_dma_channel_snapshot_v2_t', (16,)),
    ('sim_dma_irq_snapshot_v2', 'sim_dma_irq_snapshot_v2_t', (4,)),
    ('sim_core_snapshot_v2', 'sim_core_snapshot_v2_t', (2,)),
    ('sim_mpu_snapshot_v2', 'sim_mpu_snapshot_v2_t', (2,)),
    ('sim_irq_bank_snapshot_v2', 'sim_irq_bank_snapshot_v2_t', (0, 2)),
    ('sim_irq_bank_snapshot_v2', 'sim_irq_bank_snapshot_v2_t', (2, 0)),
    ('sim_pwm_snapshot_v2', 'sim_pwm_snapshot_v2_t', (0xffffffff,)),
    ('sim_pio_snapshot_v2', 'sim_pio_snapshot_v2_t', (0xffffffff,)),
    ('sim_dma_channel_snapshot_v2', 'sim_dma_channel_snapshot_v2_t', (0xffffffff,)),
    ('sim_dma_irq_snapshot_v2', 'sim_dma_irq_snapshot_v2_t', (0xffffffff,)),
    ('sim_core_snapshot_v2', 'sim_core_snapshot_v2_t', (0xffffffff,)),
    ('sim_irq_bank_snapshot_v2', 'sim_irq_bank_snapshot_v2_t', (0, 0xffffffff)),
])
def test_native_index_past_target_extent_is_rejected(function, ctype, indices):
    with Engine(board='pico2') as engine:
        out = ffi.new(ctype + ' *')
        ffi.buffer(out)[:] = b'\xa5' * ffi.sizeof(ctype)
        before = bytes(ffi.buffer(out))
        assert getattr(lib, function)(engine.handle, *indices, out, ffi.sizeof(ctype)) < 0
        assert bytes(ffi.buffer(out)) == before


@pytest.mark.parametrize('function,ctype,indices', [
    ('sim_snapshot', 'sim_snapshot_t', ()),
    ('sim_pio_snapshot', 'sim_pio_snapshot_t', (0,)),
    ('sim_dma_snapshot', 'sim_dma_snapshot_t', ()),
    ('sim_cores_snapshot', 'sim_cores_snapshot_t', ()),
])
def test_abi1_fixed_arrays_reject_pico2_without_truncating_output(function, ctype, indices):
    with Engine(board='pico2') as engine:
        out = ffi.new(ctype + ' *')
        ffi.buffer(out)[:] = b'\xa5' * ffi.sizeof(ctype)
        before = bytes(ffi.buffer(out))
        session = engine.snapshot()
        assert getattr(lib, function)(engine.handle, *indices, out) < 0
        assert bytes(ffi.buffer(out)) == before
        assert ffi.string(lib.sim_error(engine.handle))
        assert engine.snapshot() == session


@pytest.mark.parametrize('field,value', [('version', 99), ('struct_size', 1)])
def test_python_decoder_rejects_mismatched_snapshot_header(monkeypatch, field, value):
    real = native_engine.lib
    class BadHeader:
        def __getattr__(self, name):
            return getattr(real, name)

        def sim_snapshot_v2(self, handle, out, size):
            result = real.sim_snapshot_v2(handle, out, size)
            setattr(out, field, value)
            return result

    with Engine(board='pico2') as engine:
        monkeypatch.setattr(native_engine, 'lib', BadHeader())
        with pytest.raises(SimulationError, match='snapshot version mismatch'):
            engine.snapshot()


def test_rp2040_v2_snapshot_preserves_legacy_pwm_order_and_live_state(thumb):
    # Give each legacy PWM column a distinct value. CTR deliberately differs
    # from CC so a new wrapper cannot accidentally expose the wrong row order.
    thumb.write(0x40050000, 0).write(0x40050004, 0x123)
    thumb.write(0x40050008, 7).write(0x4005000c, 0x00090008).write(0x40050010, 31)
    with Engine() as engine:
        engine.load(thumb.elf(loop=True))
        engine.run(budget=50)
        state = engine.snapshot()
        legacy = ffi.new('sim_snapshot_t *')
        assert lib.sim_snapshot(engine.handle, legacy) == 0
        assert state.available and len(state.pwm) == 8
        assert state.pwm == tuple(tuple(row) for row in legacy.pwm)
        assert state.pwm[0] == (0, 0x123, 0x00090008, 31)
        assert state.registers == tuple(legacy.registers)
        assert state.time_ns == legacy.time_ns and state.instructions == legacy.instructions
        assert all(len(core.irq_banks) == 1 for core in engine.cores().core)
