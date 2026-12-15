"""Independent RP2350 PL022 register, IRQ and real SDK loopback oracles."""
from contextlib import closing
from dataclasses import replace
from io import BytesIO
import struct

from elftools.elf.elffile import ELFFile
import pytest
from rp2040_sim.engine import Engine, Stop, SimulationError
from rp2040_sim.controller import Simulation
from rp2040_sim.project import Project, Component
from rp2040_sim.build import ROOT, SdkFirmwareBuild
from test_rp2350_cpu import compile_fixture, finish, u32
from test_rp2350_sdk import sdk


def direct(tmp_path,index,body,irq=''):
    base=0x40080000+index*0x8000
    return compile_fixture(tmp_path, '''
void irq(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={[0]=0x20082000,[1]=(u32)reset_handler,[IRQ]=(u32)irq};
void irq(void) { HANDLER }
void reset_handler(void) {
 BODY
 __asm volatile("bkpt #0"); for (;;) {}
}
'''.replace('HANDLER',irq).replace('BODY',body).replace('IRQ',str(47+index)).replace('BASE',hex(base)+'u'))


@pytest.mark.parametrize('index',[0,1])
def test_external_pause_reply_and_reset(tmp_path,index):
    image=direct(tmp_path,index,'''
 R(BASE)=7; R(BASE+0x10)=2; R(BASE+4)=2;
 R(BASE+8)=0xa5; R(0x20081000)=R(BASE+8);
 R(0x40022000)=1u<<RESET;
 R(BASE+4)=2; /* reset-held write must have no effect */
 R(0x40023000)=1u<<RESET;
 R(0x20081004)=R(BASE+4); R(0x20081008)=R(BASE+0x0c);
'''.replace('RESET',str(18+index)))
    with Engine(board='pico2') as engine:
        engine.load(image)
        assert engine.run(budget=10000)==Stop.DEVICE_REQUEST
        before=engine.snapshot()
        assert engine.run(budget=10000)==Stop.DEVICE_REQUEST
        assert engine.snapshot()==before
        req=engine.device_request()
        assert (req.bus,req.controller,req.value)==(1,index,0xa5)
        assert u32(engine,0x4008000c+index*0x8000)==0x13  # shifter busy, TX FIFO empty
        with pytest.raises(SimulationError):engine.complete_device(replace(req,id=req.id+1),0x5a,True)
        engine.complete_device(req,0x5a,True)
        base=0x40080000+index*0x8000
        assert u32(engine,base+8)==0x5a
        assert u32(engine,base+0x0c)==7  # debugger peek didn't pop
        assert finish(engine)==Stop.BREAKPOINT
        assert struct.unpack('<3I',engine.peek(0x20081000,12))==(0x5a,0,3)
        assert u32(engine,base+0x18)==8
        engine.reset()
        assert engine.run(budget=10000)==Stop.DEVICE_REQUEST
        assert engine.device_request().id!=req.id


@pytest.mark.parametrize('index',[0,1])
def test_rx_threshold_overrun_tx_interrupt_and_reset(tmp_path,index):
    enable='R(0xe000e100)=1u<<31;' if not index else 'R(0xe000e104)=1;'
    image=direct(tmp_path,index,'''
 R(BASE)=7; R(BASE+0x10)=2; R(BASE+4)=3; /* internal loopback */
 ENABLE
 for(unsigned i=0;i<9;i++) R(BASE+8)=0xa0+i;
 R(0x20081000)=R(BASE+0x18); R(0x20081004)=R(BASE+0x0c);
 R(BASE+0x14)=5; /* RX threshold + overrun IRQ */
 __asm volatile("nop");
 for(unsigned i=0;i<8;i++) R(0x20081100+4*i)=R(BASE+8);
 R(0x2008100c)=R(BASE+0x18);
 R(BASE+0x14)=8; __asm volatile("nop");
'''.replace('ENABLE',enable),'''
 R(0x20081008)=R(0x20081008)+1;
 R(BASE+0x20)=1; R(BASE+0x14)=0;
''')
    with Engine(board='pico2') as engine:
        engine.load(image)
        assert finish(engine)==Stop.BREAKPOINT
        assert struct.unpack('<4I',engine.peek(0x20081000,16))==(13,15,2,8)
        assert struct.unpack('<8I',engine.peek(0x20081100,32))==tuple(range(0xa0,0xa8))
        assert bytes(u32(engine,0x40080000+index*0x8000+0xfe0+i*4) for i in range(8))==bytes([0x22,0x10,0x34,0,0x0d,0xf0,5,0xb1])


@pytest.mark.parametrize('body,message',[
    ('R(BASE+4)=6;', 'slave'),
    ('R(BASE+0x14)=2;', 'receive-timeout'),
    ('R(BASE)=15; R(BASE+0x10)=2; R(BASE+4)=2; R(BASE+8)=1;', '8-bit Motorola'),
    ('R(BASE)=0x17; R(BASE+0x10)=2; R(BASE+4)=2; R(BASE+8)=1;', '8-bit Motorola'),
    ('R(BASE)=7; R(BASE+4)=2; R(BASE+8)=1;', 'prescaler'),
])
def test_unsupported_modes_stop_explicitly(tmp_path,body,message):
    image=direct(tmp_path,0,body)
    with Engine(board='pico2') as engine:
        engine.load(image)
        with pytest.raises(SimulationError,match=message):finish(engine)


@pytest.fixture(scope='module',params=[(0,False),(1,False),(0,True),(1,True)])
def sdk_image(sdk,tmp_path_factory,request):
    root=tmp_path_factory.mktemp('pico2-spi')
    index,internal=request.param
    text=(ROOT/'firmware/rp2350_phase4/spi.c').read_text()
    if index:
        text=text.replace('#define SPI_PORT spi0','#define SPI_PORT spi1')
        for pin in (16,17,18,19): text=text.replace(' '+str(pin)+'\n',' '+str(pin-8)+'\n')
    if internal:text=text.replace('spi_init(SPI_PORT, 1000000);','spi_init(SPI_PORT, 1000000);\n hw_set_bits(&spi_get_hw(SPI_PORT)->cr1, SPI_SSPCR1_LBM_BITS);')
    source=root/'main.c';output=root/'firmware.elf'
    source.write_text(text)
    SdkFirmwareBuild(source,output,target='pico2',options={'sdk_path':str(sdk)}).finish()
    return output,index,internal


def address(image,name):
    return ELFFile(BytesIO(image.read_bytes())).get_section_by_name('.symtab').get_symbol_by_name(name)[0]['st_value']


def circuit(index=0):
    pins=(16,17,18,19) if not index else (8,9,10,11)
    return Project(board='pico2',startup='sdk',builtin='',components=[Component('loopback','spi_loopback')],
        wires=[(f'pico:GP{pin}',f'loopback:{name}') for pin,name in zip(pins,('miso','cs','sck','mosi'))])


def test_sdk_all_modes_and_transfer_apis(sdk_image):
    image,index,internal=sdk_image
    traces=[]
    for budget in (17,4096):
        p=Project(board='pico2',startup='sdk',builtin='') if internal else circuit(index)
        with closing(Simulation(p)) as sim:
            sim.load(image)
            for _ in range(20000):
                reason=sim.run(200_000_000,budget)
                if reason!=Stop.BUDGET:break
            assert reason==Stop.BREAKPOINT
            assert sim.engine.peek(address(image,'received'),64)==bytes(range(0xa0,0xb0))*4
            assert sim.engine.peek(address(image,'read_values'),64)==b'\x3c'*64
            assert struct.unpack('<12i',sim.engine.peek(address(image,'counts'),48))==(16,)*12
            assert struct.unpack('<4I',sim.engine.peek(address(image,'status'),16))==(8,)*4
            if not internal:assert sim.devices['loopback'].transactions==192
            traces.append(sim.engine.events())
    assert traces[0]==traces[1]


@pytest.mark.parametrize('failure',['none','missing_cs','cs_high','miso_ie','mosi_od','isolation','wrong_mux','wrong_controller'])
def test_external_pin_roles_and_selection(tmp_path,failure):
    image=direct(tmp_path,0,'''
 R(0x40028084)=1; R(0x4002808c)=5; R(0x40028094)=1; R(0x4002809c)=1;
 R(0x40038044)=0xd8; /* RX input with output disabled is valid */
 R(0x40038048)=0x18; R(0x4003804c)=0x18; R(0x40038050)=0x18;
 R(0xd0000038)=1u<<17; R(0xd0000020)=1u<<17;
 BAD
 R(BASE)=7; R(BASE+0x10)=2; R(BASE+4)=2; R(BASE+8)=0x5a;
'''.replace('BAD',{'cs_high':'R(0xd0000018)=1u<<17;', 'miso_ie':'R(0x40038044)=0x18;',
 'mosi_od':'R(0x40038050)=0x98;', 'isolation':'R(0x40038044)=0x1d8;',
 'wrong_mux':'R(0x40028084)=5;'}.get(failure,'')))
    p=circuit(1 if failure=='wrong_controller' else 0);p.startup='direct'
    if failure=='missing_cs':p.wires=[w for w in p.wires if w[1]!='loopback:cs']
    with closing(Simulation(p)) as sim:
        sim.load(image)
        if failure=='none':
            assert sim.run(20_000_000,10000)==Stop.BREAKPOINT
            assert sim.devices['loopback'].last==0x5a
        else:
            with pytest.raises(SimulationError,match='no selected external device'):sim.run(20_000_000,10000)
