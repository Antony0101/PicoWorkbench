"""RP2350 DS-4 PWM waveforms, buffering, IRQ banks and SDK acceptance."""
import struct

import pytest

from rp2040_sim.build import ROOT, SdkFirmwareBuild
from rp2040_sim.engine import Engine, SimulationError, Stop
from test_rp2350_cpu import compile_fixture, finish, u32
from test_rp2350_sdk import sdk, object_address

BASE = 0x400a8000


def direct(tmp_path, body, handler='', tail='for (;;) __asm volatile("wfi");'):
    return compile_fixture(tmp_path, '''
void irq(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[24]=(u32)irq,[25]=(u32)irq};
void irq(void) { HANDLER }
void reset_handler(void) { BODY __asm volatile("bkpt #0"); TAIL }
'''.replace('HANDLER', handler).replace('BODY', body).replace('TAIL', tail).replace('PWM', hex(BASE)+'u'))


def run_until(engine, deadline, budget=257):
    events = []
    for _ in range(10000):
        reason = engine.run(deadline, budget)
        events.extend(engine.events())
        if reason != Stop.BUDGET:
            assert reason == Stop.DEADLINE
            return events
    pytest.fail('PWM event scheduler did not reach deadline')


def pin_setup(pin):
    return f'R({0x40028004+8*pin}u)=4; R({0x40038004+4*pin}u)=0x58;'


def test_all_slices_aliases_reset_and_read_only_status(tmp_path):
    image = direct(tmp_path, '''
 for (unsigned i=0;i<12;i++) {
   u32 p=PWM+20*i;
   R(p+4)=0x28; R(p+12)=0x00120009+i; R(p+16)=100+i;
   R(p+0x2000)=12; R(p+0x1000)=8; /* SET then XOR B_INV */
 }
 R(PWM+0x20f0)=0xfff; R(PWM+0x30f0)=0xfff;
 R(PWM+0xfc)=0xabc; R(PWM+0x108)=0x123;
 R(0x20081000)=R(PWM+0x100); R(0x20081004)=R(PWM+0x10c);
 R(PWM+0x100)=0xfff; /* masked status is read-only */
''')
    with Engine(board='pico2') as engine:
        engine.load(image)
        assert finish(engine) == Stop.BREAKPOINT
        assert struct.unpack('<2I', engine.peek(0x20081000, 8)) == (0xabc, 0x123)
        assert engine.snapshot().pwm_available
        assert engine.snapshot().pwm == tuple((4, 0x28, 0x00120009+i, 100+i) for i in range(12))
        engine.reset()
        assert engine.snapshot().pwm == ((0, 16, 0, 65535),)*12


@pytest.mark.parametrize('pin', [0, 16, 20, 25, 29])
@pytest.mark.parametrize('phase_correct', [False, True])
def test_gpio_waveform_in_sleep_and_budget_determinism(tmp_path, pin, phase_correct):
    slice_ = (pin >> 1) & 7
    cc = 4 << (16*(pin & 1))
    image = direct(tmp_path, pin_setup(pin) + f'''
 R(PWM+{slice_*20+16})=9; R(PWM+{slice_*20+12})={cc};
 R(PWM+{slice_*20})={3 if phase_correct else 1};
''')
    traces = []
    for budget in (1, 4096):
        with Engine(board='pico2') as engine:
            engine.load(image)
            assert finish(engine) == Stop.BREAKPOINT
            engine.events()
            start = engine.snapshot().time_ns
            events = run_until(engine, start+200_000, budget)
            edges = [e for e in events if e.kind == 1 and e.source == pin]
            # Compare complete high/low intervals, independent of initial setup time.
            intervals = [(a.value, b.time_ns-a.time_ns) for a, b in zip(edges, edges[1:])]
            assert len(intervals) >= 15
            assert all(dt == (8000 if value else 12000) if phase_correct else dt == (4000 if value else 6000)
                       for value, dt in intervals)
            assert all(e.source < 30 for e in events if e.kind == 1)
            traces.append(events)
    assert traces[0] == traces[1]


def test_phase_correct_repeats_both_endpoints(tmp_path):
    image = direct(tmp_path, 'R(PWM+16)=3; R(PWM)=3;', tail='for (;;) __asm volatile("nop");')
    with Engine(board='pico2') as engine:
        engine.load(image)
        assert finish(engine) == Stop.BREAKPOINT
        counts = []
        for _ in range(16):
            counts.append(u32(engine, BASE+8))
            assert engine.run(budget=1) == Stop.BUDGET
        sequence = [0, 1, 2, 3, 3, 2, 1, 0]*3
        assert any(counts == sequence[i:i+16] for i in range(8))


@pytest.mark.parametrize('divider,period', [(24, 15000), (0, 2560000)])
def test_fractional_divider_and_zero_integer_encoding(tmp_path, divider, period):
    image = direct(tmp_path, pin_setup(0)+f'R(PWM+4)={divider}; R(PWM+16)=9; R(PWM+12)=4; R(PWM)=1;')
    with Engine(board='pico2') as engine:
        engine.load(image)
        assert finish(engine) == Stop.BREAKPOINT
        engine.events()
        events = run_until(engine, engine.snapshot().time_ns+period*8)
        rising = [e.time_ns for e in events if e.kind == 1 and e.source == 0 and e.value]
        assert len(rising) >= 7
        assert all(b-a == period for a, b in zip(rising, rising[1:]))


def test_fractional_periods_alternate_without_drift(tmp_path):
    image = direct(tmp_path, pin_setup(0)+'R(PWM+4)=24; R(PWM+16)=4; R(PWM+12)=2; R(PWM)=1;')
    with Engine(board='pico2') as engine:
        engine.load(image)
        assert finish(engine) == Stop.BREAKPOINT
        engine.events()
        edges = run_until(engine, engine.snapshot().time_ns+200_000)
        rising = [e.time_ns for e in edges if e.kind == 1 and e.source == 0 and e.value]
        intervals = [b-a for a, b in zip(rising, rising[1:])]
        assert set(intervals) == {7000, 8000}
        assert all(sum(intervals[i:i+2]) == 15000 for i in range(len(intervals)-1))


@pytest.mark.parametrize('cc,invert,value', [(0, False, 0), (10, False, 1), (0, True, 1), (10, True, 0)])
def test_zero_full_duty_and_inversion(tmp_path, cc, invert, value):
    image = direct(tmp_path, pin_setup(25)+f'R(PWM+96)=9; R(PWM+92)={cc<<16}; R(PWM+80)={9 if invert else 1};')
    with Engine(board='pico2') as engine:
        engine.load(image)
        assert finish(engine) == Stop.BREAKPOINT
        engine.events()
        assert (u32(engine, 0xd0000004) >> 25) & 1 == value
        events = run_until(engine, engine.snapshot().time_ns+100_000)
        assert not [e for e in events if e.kind == 1 and e.source == 25]


@pytest.mark.parametrize('pad,ctrl,expected', [(0x150, 4, 0), (0xd0, 4, 0), (0x50, 0x2004, 0), (0x50, 0x3004, 1)])
def test_pwm_respects_pad_isolation_output_disable_and_override(tmp_path, pad, ctrl, expected):
    image = direct(tmp_path, f'R(0x40038004)={pad}; R(0x40028004)={ctrl}; R(PWM+12)=100;')
    with Engine(board='pico2') as engine:
        engine.load(image)
        assert finish(engine) == Stop.BREAKPOINT
        assert u32(engine, 0xd0000004) & 1 == expected


def test_buffered_cc_top_latch_on_wrap(tmp_path):
    image = direct(tmp_path, pin_setup(0)+'''
 R(PWM+4)=160; R(PWM+16)=99; R(PWM+12)=40; R(PWM)=1;
 R(PWM+12)=20; R(PWM+16)=49; /* shadows update, current cycle stays 100 ticks */
 R(0x20081000)=R(PWM+12); R(0x20081004)=R(PWM+16);
''')
    with Engine(board='pico2') as engine:
        engine.load(image)
        assert finish(engine) == Stop.BREAKPOINT
        assert struct.unpack('<2I', engine.peek(0x20081000, 8)) == (20, 49)
        initial = engine.events()
        start = next(e.time_ns for e in initial if e.kind == 1 and e.source == 0 and e.value)
        edges = [e for e in run_until(engine, start+2_600_000) if e.kind == 1 and e.source == 0]
        # Programming CC drives the disabled slice high before the enabling
        # store. Test complete intervals without depending on compiler setup.
        assert 400_000 <= edges[0].time_ns-start < 410_000
        assert [e.value for e in edges] == [0, 1, 0, 1, 0, 1, 0, 1]
        assert [b.time_ns-a.time_ns for a, b in zip(edges, edges[1:])] == [
            600_000, 200_000, 300_000, 200_000, 300_000, 200_000, 300_000]


@pytest.mark.parametrize('bank', [0, 1])
def test_highest_slice_wrap_irq_and_peripheral_reset(tmp_path, bank):
    image = direct(tmp_path, f'''
 R(PWM+220+16)=999; R(PWM+{0xf8+12*bank})=1u<<11;
 R(0xe000e100)=1u<<{8+bank}; R(PWM+0x20f0)=1u<<11;
 while (!R(0x20081000)) __asm volatile("wfi");
 R(0x40022000)=1u<<16; R(PWM+220+4)=48;
 R(0x40023000)=1u<<16;
''', '''
 R(0x20081000)=R(PWM+0xf4);
 R(PWM+0xf4)=1u<<11; R(PWM+0x30f0)=1u<<11;
''')
    with Engine(board='pico2') as engine:
        engine.load(image)
        assert finish(engine) == Stop.BREAKPOINT
        assert u32(engine, 0x20081000) == 1 << 11
        assert u32(engine, BASE+0xf4) == u32(engine, BASE+0xf0) == 0
        assert engine.snapshot().pwm == ((0, 16, 0, 65535),)*12


def test_irq_banks_independent_masks_forces_and_w1c(tmp_path):
    image = direct(tmp_path, '''
 R(PWM+0xf8)=1; R(PWM+0x104)=2;
 R(PWM+16)=1; R(PWM+20+16)=1; R(PWM+0xf0)=3;
 R(PWM+0xf0)=0;
 R(PWM+0xfc)=4; R(PWM+0x108)=8;
 R(0x20081000)=R(PWM+0xf4); R(0x20081004)=R(PWM+0x100); R(0x20081008)=R(PWM+0x10c);
 R(PWM+0xf4)=1;
 R(0x2008100c)=R(PWM+0x100); R(0x20081010)=R(PWM+0x10c);
''')
    with Engine(board='pico2') as engine:
        engine.load(image)
        assert finish(engine) == Stop.BREAKPOINT
        assert struct.unpack('<5I', engine.peek(0x20081000, 20)) == (3, 5, 10, 4, 10)


@pytest.mark.parametrize('body,message', [
    ('R(PWM)=0x11;', 'external B'), ('R(PWM)=0x81;', 'phase advance'),
    ('R(PWM)=0x41;', 'phase advance'), ('R(PWM+4)=1;', 'divider'),
    ('R(PWM+16)=9; R(PWM+8)=10;', 'counter writes above'),
    ('R(PWM+8)=10; R(PWM+16)=9;', 'TOP below counter'),
])
def test_unimplemented_clock_modes_and_noncanonical_counter_states(tmp_path, body, message):
    image = direct(tmp_path, body)
    with Engine(board='pico2') as engine:
        engine.load(image)
        with pytest.raises(SimulationError, match=message):
            finish(engine)


def test_sdk_pwm_example(sdk, tmp_path):
    source, image = tmp_path/'main.c', tmp_path/'firmware.elf'
    source.write_text((ROOT/'firmware/rp2350_phase4/pwm.c').read_text())
    SdkFirmwareBuild(source, image, target='pico2', options={'sdk_path': str(sdk)}).finish()
    traces = []
    for budget in (17, 4096):
        with Engine(board='pico2') as engine:
            engine.load(image, startup='sdk')
            events = []
            for _ in range(10000):
                reason = engine.run(100_000_000, budget)
                events.extend(engine.events())
                if reason != Stop.BUDGET:
                    break
            assert reason == Stop.BREAKPOINT
            assert u32(engine, object_address(image, 'wrap_count')) == 4
            edges = [e for e in events if e.kind == 1 and e.source == 25]
            assert len(edges) >= 8
            assert all(0 <= e.source < 30 for e in events if e.kind == 1)
            assert engine.snapshot().pwm[4][0] == 0
            traces.append(events)
    assert traces[0] == traces[1]
