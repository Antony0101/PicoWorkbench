"""Watchdog ELF restart and POWMAN running-time SDK acceptance (not ROM boot)."""
import struct
import pytest
from rp2040_sim.build import ROOT, SdkFirmwareBuild
from rp2040_sim.engine import Engine, SimulationError, Stop
from test_rp2350_cpu import compile_fixture, u32
from test_rp2350_sdk import sdk, object_address


def direct(tmp_path, body, handler=''):
    return compile_fixture(tmp_path, '''
void irq(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[61]=(u32)irq};
void irq(void){ HANDLER }
void reset_handler(void){ BODY __asm volatile("bkpt #0"); for(;;){} }
'''.replace('BODY', body).replace('HANDLER', handler).replace('WD', '0x400d8000u').replace('POW', '0x40100000u'))


def finish(engine, budget=257):
    for _ in range(100000):
        reason = engine.run(100_000_000, budget)
        if reason != Stop.BUDGET: return reason
    pytest.fail('System firmware did not stop')


@pytest.mark.parametrize('force', [False, True])
def test_watchdog_restart_reason_sram_scratch_and_future_inputs(tmp_path, force):
    image = direct(tmp_path, '''
 if(!R(WD+8)) {
   R(WD+12)=0x12345678; R(WD+40)=0x87654321; R(0x20081000)=0xa5a5;
   R(0x40018008)=0x1fffff3;
   R(0x40108034)=12; R(0x40108030)=1;
   R(WD+4)=200;
   R(WD)=TRIGGER;
   for(;;) __asm volatile("wfi");
 }
 R(0x20081004)=R(WD+8); R(0x20081008)=R(WD+12); R(0x2008100c)=R(WD+40);
'''.replace('TRIGGER', '0x80000000u' if force else '0x40000000u'))
    results = []
    for budget in (1, 4096):
        with Engine(board='pico2') as engine:
            engine.load(image); engine.adc(4, 1234, 1_000_000)
            assert finish(engine, budget) == Stop.BREAKPOINT
            assert struct.unpack('<4I', engine.peek(0x20081000, 16)) == (0xa5a5, 2 if force else 1, 0x12345678, 0x87654321)
            assert u32(engine, 0x400d8000) == 0x07000000
            results.append((engine.snapshot(), engine.events()))
            assert engine.run(1_100_000, 100000) == Stop.DEADLINE
            assert any(e.kind == 3 and e.source == 36 and e.value == 1234 for e in engine.events())
            engine.reset()
            assert u32(engine, 0x400d8008) == u32(engine, 0x400d800c) == 0
            assert u32(engine, 0x20081000) == 0  # cold debugger reset uses original ELF RAM
    assert results[0] == results[1]


def test_watchdog_feed_pause_disable_and_tick_divider(tmp_path):
    image = direct(tmp_path, '''
 R(0x40108034)=24; R(0x40108030)=1; R(WD+4)=1000; R(WD)=0x40000000;
 for(unsigned i=0;i<20;i++) __asm volatile("nop");
 R(0x20081000)=R(WD)&0xffffff;
 R(0x4010b030)=1; /* stop watchdog tick */
 R(0x20081004)=R(WD)&0xffffff;
 for(unsigned i=0;i<20;i++) __asm volatile("nop");
 R(0x20081008)=R(WD)&0xffffff;
 R(WD+4)=999; R(0x2008100c)=R(WD)&0xffffff;
 R(WD+0x3000)=0x40000000; R(0x4010a030)=1;
 for(unsigned i=0;i<20;i++) __asm volatile("nop");
 R(0x20081010)=R(WD)&0xffffff;
''')
    with Engine(board='pico2') as engine:
        engine.load(image); assert finish(engine) == Stop.BREAKPOINT
        a, b, c, d, e = struct.unpack('<5I', engine.peek(0x20081000, 20))
        assert 900 < a < 1000 and b == c and 0 < b <= a
        assert d == e == 999
        assert u32(engine, 0x400d8008) == 0


def test_powman_password_time_rollover_alarm_irq45_and_clear(tmp_path):
    image = direct(tmp_path, '''
 R(POW+0x6c)=123; R(0x20081000)=R(POW); /* bad password ignored */
 R(POW)=0x5afe0001;
 R(POW+0x6c)=0x5afefffe; R(POW+0x68)=0x5afeffff;
 R(POW+0x7c)=0x5afe0000; R(POW+0x80)=0x5afe0000; R(POW+0x84)=0x5afe0002;
 R(POW+0x7c)=0x5afe0001; /* target = 2^32+2 */
 R(POW+0xe4)=0x5afe0002;
 R(0xe000e104)=1u<<13;
 R(POW+0x88)=0x5afe0012;
 while(!R(0x20081004)) __asm volatile("wfi");
 R(POW+0x3088)=0x5afe0002;
 R(0x20081010)=R(POW+0x70); R(0x20081014)=R(POW+0x74); R(0x20081018)=R(POW);
''', '''
 R(0x20081004)=R(POW+0xe0); R(0x20081008)=R(POW+0xec);
 R(POW+0x3088)=0x5afe0010; R(POW+0x3088)=0x5afe0040;
 R(0x2008100c)=R(POW+0xec);
''')
    for budget in (1, 4096):
        with Engine(board='pico2') as engine:
            engine.load(image); assert finish(engine, budget) == Stop.BREAKPOINT
            values = struct.unpack('<7I', engine.peek(0x20081000, 28))
            assert values == (1, 2, 2, 0, 1, 2, 0)
            assert engine.snapshot().time_ns >= 4_000_000
            assert not engine.cores().core[0].irq_banks[1][2] & (1 << 13)


def test_programming_alarm_preserves_running_counter_and_phase(tmp_path):
    image = direct(tmp_path, '''
 R(POW+0x6c)=0x5afe0064; R(POW+0x88)=0x5afe0002;
 for(unsigned i=0;i<20;i++) __asm volatile("nop");
 R(0x20081000)=R(POW+0x74);
 R(POW+0x78)=0x5afe0000; R(POW+0x7c)=0x5afe0000;
 R(POW+0x80)=0x5afe0000; R(POW+0x84)=0x5afeffff;
 R(POW+0x2088)=0x5afe0010;
 R(0x20081004)=R(POW+0x74);
''')
    with Engine(board='pico2', clock_hz=1000) as engine:
        engine.load(image)
        assert finish(engine) == Stop.BREAKPOINT
        before, after = struct.unpack('<2I', engine.peek(0x20081000, 8))
        assert before > 120 and after > before


@pytest.mark.parametrize('body,match', [
    ('R(0x40018008)=1;', 'PSM reset selection'),
    ('R(0x40018004)=1;', 'forced power'),
    ('R(POW+0x38)=0x5afe0080;', 'power-domain'),
    ('R(POW+0x88)=0x5afe0402;', 'GPIO clocks'),
    ('R(POW+0x58)=0x5afe0010;', 'calibration'),
    ('R(POW+0x88)=0x5afe0202;', 'enabled XOSC'),
    ('R(POW+0x88)=0x5afe0002; R(POW+0x6c)=0x5afe0001;', 'stop timer'),
    ('R(0x40018008)=0x1fffff3; R(WD+28)=0xb007c0d3; R(WD)=0x80000000;', 'PC/SP reboot'),
])
def test_unsupported_power_and_reboot_modes_are_explicit(tmp_path, body, match):
    image = direct(tmp_path, body)
    with Engine(board='pico2') as engine:
        engine.load(image)
        with pytest.raises(SimulationError, match=match): finish(engine)


@pytest.fixture(scope='module', params=['system', 'watchdog', 'reboot'])
def sdk_image(sdk, tmp_path_factory, request):
    root = tmp_path_factory.mktemp('sdk-'+request.param)
    source, image = root/'main.c', root/'firmware.elf'
    name = 'watchdog' if request.param == 'reboot' else request.param
    text = (ROOT/f'firmware/rp2350_phase4/{name}.c').read_text()
    if request.param == 'reboot': text = text.replace('watchdog_enable(2, false);', 'watchdog_reboot(0, 0, 2);')
    source.write_text(text)
    SdkFirmwareBuild(source, image, target='pico2', options={'sdk_path': str(sdk)}).finish()
    return image, request.param


def test_sdk_powman_time_watchdog_feed_and_restart(sdk_image):
    image, name = sdk_image; traces = []
    for budget in (17, 4096):
        with Engine(board='pico2') as engine:
            engine.load(image, startup='sdk')
            assert finish(engine, budget) == Stop.BREAKPOINT
            if name == 'system':
                before, after = struct.unpack('<2I', engine.peek(object_address(image, 'remaining'), 8))
                assert 0 < before < after <= 20000
                assert u32(engine, object_address(image, 'alarm_count')) == 1
                assert struct.unpack('<Q', engine.peek(object_address(image, 'alarm_time'), 8))[0] >= 0x100000002
            else:
                assert u32(engine, object_address(image, 'watchdog_reset')) == 1
                assert u32(engine, object_address(image, 'enable_reset')) == (0 if name == 'reboot' else 1)
                assert u32(engine, object_address(image, 'zeroed_bss')) == 0
                assert u32(engine, 0x400d800c) == 0xcafe
            traces.append((engine.snapshot(), engine.events()))
    assert traces[0] == traces[1]
