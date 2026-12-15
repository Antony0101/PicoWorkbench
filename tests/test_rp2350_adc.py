"""Pinned RP2350A ADC register, FIFO, pacing, IRQ35 and SDK oracles."""
from contextlib import closing
import json
import struct

import pytest
from rp2040_sim import demo
from rp2040_sim.build import ROOT, SdkFirmwareBuild
from rp2040_sim.controller import Simulation
from rp2040_sim.engine import Engine, Stop, SimulationError
from rp2040_sim.project import Project
from test_rp2350_cpu import compile_fixture, finish, u32
from test_rp2350_sdk import sdk, object_address

ADC = 0x400a0000
VALUES = (512, 1024, 2048, 4095, 876)
PINS = '''for(unsigned p=26;p<30;p++){ R(0x40028004+8*p)=31; R(0x40038004+4*p)=0x10; }'''


def direct(tmp_path, body, handler='', tail='for (;;) {}'):
    return compile_fixture(tmp_path, '''
void irq(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[51]=(u32)irq};
void irq(void) { HANDLER }
void reset_handler(void) { PINS BODY __asm volatile("bkpt #0"); TAIL }
'''.replace('HANDLER', handler).replace('PINS', PINS).replace('BODY', body).replace('TAIL', tail).replace('ADC', hex(ADC)+'u'))


def run_stop(engine, budget=257):
    for _ in range(100000):
        reason = engine.run(100_000_000, budget)
        if reason != Stop.BUDGET: return reason
    pytest.fail('ADC firmware did not reach its stop')


@pytest.mark.parametrize('channel', range(5))
def test_single_sample_all_a_profile_inputs(tmp_path, channel):
    image = direct(tmp_path, f'R(ADC)={channel<<12 | 7}; while(!(R(ADC)&256)){{}} R(0x20081000)=R(ADC+4);')
    with Engine(board='pico2') as engine:
        engine.load(image)
        engine.adc(channel, VALUES[channel], 0)
        assert finish(engine) == Stop.BREAKPOINT
        assert u32(engine, 0x20081000) == VALUES[channel]
        assert u32(engine, ADC) & 0x107 == 0x103
        assert not u32(engine, ADC+8) >> 16 & 15


@pytest.mark.parametrize('shift', [False, True])
def test_eight_entry_fifo_round_robin_drop_peek_underflow_w1c(tmp_path, shift):
    image = direct(tmp_path, f'''
 R(ADC+8)=0x08000001 | {2 if shift else 0}; R(ADC+24)=1;
 R(ADC)=0x1f000b;
 while(!(R(ADC+8)&512)){{}}
 for(unsigned i=0;i<20;i++) __asm volatile("nop");
 R(ADC+0x3000)=8; while(!(R(ADC)&256)){{}}
''', tail='''
 for(unsigned i=0;i<8;i++) R(0x20081100+4*i)=R(ADC+12);
 R(ADC+12); R(0x20081000)=R(ADC+8); R(ADC+0x2008)=0xc00;
 __asm volatile("bkpt #0"); for(;;){}
''')
    with Engine(board='pico2') as engine:
        engine.load(image)
        for i, value in enumerate(VALUES): engine.adc(i, value, 0)
        assert finish(engine) == Stop.BREAKPOINT
        assert u32(engine, ADC+8) & 0xf0f00 == 0x80a00  # level8, full, overflow
        assert u32(engine, ADC+32) == 1
        assert u32(engine, ADC+12) == u32(engine, ADC+12) == (VALUES[0] >> (4 if shift else 0))
        assert finish(engine) == Stop.BREAKPOINT
        expected = tuple(VALUES[i % 5] >> (4 if shift else 0) for i in range(8))
        assert struct.unpack('<8I', engine.peek(0x20081100, 32)) == expected
        assert u32(engine, 0x20081000) & 0xd00 == 0xd00
        assert u32(engine, ADC+8) == 0x08000101 | (2 if shift else 0)
        assert u32(engine, ADC+32) == 0


def test_paced_irq_wakes_sleep_and_reset_holds_configuration(tmp_path):
    image = direct(tmp_path, '''
 R(ADC+16)=47999u<<8; R(ADC+8)=0x01000009; R(ADC+24)=1;
 R(0xe000e104)=1u<<3; R(ADC)=0x3009;
 while(R(0x20081000)<3) __asm volatile("wfi");
 R(0x40022000)=1; R(ADC+8)=0xf; R(0x40023000)=1;
''', '''
 u32 i=R(0x20081000); R(0x20081100+4*i)=R(ADC+12); R(0x20081000)=i+1;
 if(i==2){ R(ADC+24)=0; R(ADC+0x3000)=8; }
''')
    traces = []
    for budget in (1, 4096):
        with Engine(board='pico2') as engine:
            engine.load(image); engine.adc(3, 4095, 0)
            assert run_stop(engine, budget) == Stop.BREAKPOINT
            assert struct.unpack('<3I', engine.peek(0x20081100, 12)) == (4095,)*3
            assert engine.snapshot().time_ns >= 2_000_000
            assert u32(engine, ADC) == u32(engine, ADC+16) == u32(engine, ADC+24) == 0
            assert u32(engine, ADC+8) == 256
            traces.append(engine.events())
    assert traces[0] == traces[1]


def test_clock_gating_pauses_pending_conversion(tmp_path):
    image = direct(tmp_path, 'R(ADC)=5; R(0x4001306c)=0x800;', tail='''
 R(0x4001206c)=0x800; while(!(R(ADC)&256)){} R(0x20081000)=R(ADC+4);
 __asm volatile("bkpt #0"); for(;;){}
''')
    with Engine(board='pico2', clock_hz=150_000_000) as engine:
        engine.load(image); engine.adc(0, 1234, 0)
        assert finish(engine) == Stop.BREAKPOINT
        assert not u32(engine, ADC) & 256
        assert u32(engine, ADC+4) == 0
        assert finish(engine) == Stop.BREAKPOINT
        assert u32(engine, 0x20081000) == 1234


def test_fractional_pacing_continues_in_sleep(tmp_path):
    image = direct(tmp_path, 'R(ADC+8)=1; R(ADC+16)=511u*256+128; R(ADC)=9;', tail='for(;;) __asm volatile("wfi");')
    traces = []
    for budget in (1, 4096):
        with Engine(board='pico2', clock_hz=150_000_000) as engine:
            engine.load(image); engine.adc(0, 777, 0)
            assert finish(engine) == Stop.BREAKPOINT
            start = engine.snapshot().time_ns
            # Samples finish at 2 us, then at 12.666/23.354/... us. No
            # instruction after WFI is needed to advance this clock domain.
            for _ in range(1000):
                reason = engine.run(start+70_000, budget)
                if reason != Stop.BUDGET: break
            assert reason == Stop.DEADLINE
            assert u32(engine, ADC+8) >> 16 & 15 == 7
            assert u32(engine, ADC+12) == 777
            traces.append((engine.snapshot(), engine.events()))
    assert traces[0] == traces[1]


@pytest.mark.parametrize('body,match', [
    ('R(ADC)=0x5001;', 'inputs 0-4'), ('R(ADC)=0x200001;', 'round-robin'),
    ('R(ADC)=0x4005;', 'TS_EN'), ('R(0x4003806c)=0x150; R(ADC)=5;', 'isolation'),
    ('R(0x4003806c)=0x50; R(ADC)=5;', 'digital input'),
    ('R(0x400280d4)=5; R(ADC)=5;', 'NULL mux'),
    ('R(0x4001306c)=0x800; R(ADC)=5;', 'clk_adc'),
    ('R(0x4001006c)=0x820;', 'PLL_USB'),
])
def test_invalid_channel_and_analog_routing_stop_explicitly(tmp_path, body, match):
    image = direct(tmp_path, body)
    with Engine(board='pico2') as engine:
        engine.load(image)
        with pytest.raises(SimulationError, match=match): finish(engine)


@pytest.fixture(scope='module', params=['pico', 'pico2'])
def sdk_adc(sdk, tmp_path_factory, request):
    root = tmp_path_factory.mktemp('sdk-adc-'+request.param)
    source, image = root/'main.c', root/'firmware.elf'
    source.write_text((ROOT/'firmware/rp2350_phase4/adc.c').read_text())
    SdkFirmwareBuild(source, image, target=request.param, options={'sdk_path': str(sdk)}).finish()
    return image, request.param


def test_sdk_samples_and_fifo_irq_on_both_targets(sdk_adc):
    image, board = sdk_adc
    traces = []
    for budget in (17, 4096):
        with Engine(board=board) as engine:
            engine.load(image, startup='sdk')
            for i, value in enumerate(VALUES): engine.adc(i, value, 0)
            assert run_stop(engine, budget) == Stop.BREAKPOINT
            assert struct.unpack('<5I', engine.peek(object_address(image, 'samples'), 20)) == VALUES
            assert struct.unpack('<8I', engine.peek(object_address(image, 'fifo_samples'), 32)) == (4095,)*8
            assert u32(engine, object_address(image, 'sample_count')) == 8
            traces.append(engine.events())
    assert traces[0] == traces[1]


@pytest.fixture(scope='module')
def dashboard_image(sdk, tmp_path_factory):
    root = tmp_path_factory.mktemp('pico2-dashboard')
    source, image = root/'main.c', root/'firmware.elf'
    source.write_text(demo.source('sdk_dashboard'))
    SdkFirmwareBuild(source, image, target='pico2', options={'sdk_path': str(sdk)}).finish()
    return image


def test_dashboard_oled_plot_bus_and_adc_replay(dashboard_image, tmp_path):
    from rp2040_sim.capture import SerialPlot
    project = Project.load(ROOT/'examples/pico2-sdk-dashboard.json')
    with closing(Simulation(project)) as sim:
        sim.load(dashboard_image); sim.adc(0, 2048)
        events = []
        for _ in range(10000):
            reason = sim.run(150_000_000, 4096); events.extend(sim.engine.events())
            if reason != Stop.BUDGET: break
        assert reason == Stop.DEADLINE
        assert b'temperature:50,voltage:1.650' in bytes(e.value for e in events if e.kind == 2)
        assert sim.devices['oled'].on and any(sim.devices['oled'].ram)
        records = list(sim.bus_capture.records)
        assert any(r.bus == 'SPI' and r.tx == r.rx == 0xa5 for r in records)
        assert any(r.target == 0x3d and r.status == 'NACK' for r in records)
        plot = SerialPlot(); plot.feed(events)
        assert plot.channels['temperature'][0].value == 50
        recording = tmp_path/'adc-replay.json'; sim.export_recording(recording)
        state = sim.engine.snapshot()
        assert any(e['kind'] == 'adc' for e in json.loads(recording.read_text())['inputs'])
        assert sim.replay(recording, 150_000_000, budget=257) == events
        assert sim.engine.snapshot() == state
