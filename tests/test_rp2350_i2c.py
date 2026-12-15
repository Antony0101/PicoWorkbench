"""RP2350A I2C master register/IRQ and SDK/device integration oracles."""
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


def program(tmp_path,index=0):
    base=0x40090000+index*0x8000
    return compile_fixture(tmp_path,'''\nvoid irq(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={[0]=0x20082000,[1]=(u32)reset_handler,[IRQ]=(u32)irq};
void irq(void) { R(0x20081008)=R(0x20081008)+1; R(BASE+0x30)=0; }
void reset_handler(void) {
 R(BASE+0x30)=0;
 R(BASE+4)=0x48; R(BASE+0x6c)=1;
 R(0xe000e104)=1u<<SHIFT;
 R(BASE+0x10)=0x700;
 R(0x20081000)=R(BASE+0x10);
 R(0x20081004)=R(BASE+0x80);
 R(BASE+0x30)=0x240;
 __asm volatile("nop");
 R(0x2008100c)=R(BASE+0x60);
 R(0x20081010)=R(BASE+0x54);
 R(0x40022000)=1u<<RESET;
 R(0x40023000)=1u<<RESET;
 R(0x20081014)=R(BASE+0x6c);
 R(0x20081018)=R(BASE+4);
 __asm volatile("bkpt #0"); for (;;) {}
}
'''.replace('IRQ',str(52+index)).replace('BASE',hex(base)+'u').replace('SHIFT',str(4+index)).replace('RESET',str(4+index)))


@pytest.mark.parametrize('index',[0,1])
@pytest.mark.parametrize('ack',[True,False])
def test_requests_peeks_nack_irq_and_reset(tmp_path,index,ack):
    image=program(tmp_path,index)
    with Engine(board='pico2') as engine:
        engine.load(image)
        assert engine.run(budget=10000)==Stop.DEVICE_REQUEST
        before=engine.snapshot()
        assert engine.run(budget=10000)==Stop.DEVICE_REQUEST
        assert engine.snapshot()==before
        req=engine.device_request()
        assert (req.controller,req.target,req.flags)==(index,0x48,7)
        with pytest.raises(SimulationError): engine.complete_device(replace(req,id=req.id+1),0x42,ack)
        engine.complete_device(req,0x42,ack)
        base=0x40090000+index*0x8000
        assert u32(engine,base+0x78)==(1 if ack else 0)
        assert u32(engine,base+0x10)==(0x42 if ack else 0)
        assert u32(engine,base+0x78)==(1 if ack else 0)  # peek doesn't pop
        assert u32(engine,base+0x60)==1  # peek doesn't clear STOP
        assert finish(engine)==Stop.BREAKPOINT
        assert struct.unpack('<7I',engine.peek(0x20081000,28))==(0x42 if ack else 0,0 if ack else 1,1,1,0 if ack else 1,0,0x55)
        assert u32(engine,base+0x30)==0x8ff
        engine.reset()
        assert engine.run(budget=10000)==Stop.DEVICE_REQUEST
        assert engine.device_request().id!=req.id


@pytest.fixture(scope='module', params=[0,1])
def sdk_image(sdk,tmp_path_factory,request):
    root=tmp_path_factory.mktemp('pico2-i2c')
    output=root/'sensor.elf'
    source=root/'sensor.c'
    text=(ROOT/'firmware/rp2350_phase4/i2c.c').read_text()
    if request.param:
        text=text.replace('i2c0','i2c1').replace('(4,','(6,').replace('(5,','(7,').replace('(4)','(6)').replace('(5)','(7)')
    source.write_text(text)
    SdkFirmwareBuild(source,output,target='pico2',options={'sdk_path':str(sdk)}).finish()
    return output,request.param


def project(index=0):
    return Project(board='pico2',startup='sdk',builtin='',components=[Component('sensor','i2c_sensor')],
                   wires=[(f'pico:GP{4+index*2}','sensor:sda'),(f'pico:GP{5+index*2}','sensor:scl')])


def address(image,name):
    return ELFFile(BytesIO(image.read_bytes())).get_section_by_name('.symtab').get_symbol_by_name(name)[0]['st_value']


@pytest.mark.parametrize('connected',[True,False])
def test_sdk_sensor_read_write_routing_and_budget_determinism(sdk_image,tmp_path,connected):
    sdk_image,index=sdk_image
    p=project(index)
    if not connected:p.wires=[]
    traces=[]
    for budget in (17,4096):
        with closing(Simulation(p)) as sim:
            sim.load(sdk_image)
            for _ in range(10000):
                reason=sim.run(100_000_000,budget)
                if reason!=Stop.BUDGET:break
            assert reason==Stop.BREAKPOINT
            assert struct.unpack('<i',sim.engine.peek(address(sdk_image,'written'),4))[0]==(2 if connected else -1)
            assert struct.unpack('<i',sim.engine.peek(address(sdk_image,'read_count'),4))[0]==(2 if connected else -1)
            assert sim.engine.peek(address(sdk_image,'sensor_values'),2)==(b'\x42\x19' if connected else b'\0\0')
            assert sim.devices['sensor'].registers[2] == (0x9c if connected else 0)
            traces.append(sim.engine.events())
    assert traces[0]==traces[1]


@pytest.mark.parametrize('isolated',[False,True])
def test_oled_routing_requires_pad_isolation_removed(tmp_path,isolated):
    image=compile_fixture(tmp_path,'''
__attribute__((section(".vectors"),used)) const u32 vectors[]={0x20082000,(u32)reset_handler};
void reset_handler(void) {
 R(0x40028024)=3; R(0x4002802c)=3;
 R(0x40038014)=PAD; R(0x40038018)=PAD;
 R(0x40090004)=0x3c; R(0x4009006c)=1;
 R(0x40090010)=0x40; R(0x40090010)=0x2a5;
 __asm volatile("bkpt #0"); for (;;) {}
}
'''.replace('PAD', '0x158' if isolated else '0x58'))
    p=Project(board='pico2',builtin='',components=[Component('oled','ssd1306')],
        wires=[('pico:GP4','oled:sda'),('pico:GP5','oled:scl')])
    with closing(Simulation(p)) as sim:
        sim.load(image)
        assert sim.run(10_000_000,10000)==Stop.BREAKPOINT
        assert sim.devices['oled'].ram[0]==(0 if isolated else 0xa5)
