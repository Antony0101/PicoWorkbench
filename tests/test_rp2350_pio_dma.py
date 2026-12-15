"""RP2350 PIO v1 and 16-channel DMA oracles from pinned DS-4 / SDK 2.2.0."""
import struct
from contextlib import closing

import pytest
from rp2040_sim.engine import Engine, SimulationError, Stop
from rp2040_sim.build import ROOT, SdkFirmwareBuild
from rp2040_sim.project import Project, Component
from rp2040_sim.controller import Simulation
from test_rp2350_cpu import compile_fixture, u32
from test_rp2350_sdk import sdk, object_address

DMA = 0x50000000
SRC, DST = 0x20080000, 0x20080100


def direct(tmp_path, body, handler='', tail='for(;;){}'):
    return compile_fixture(tmp_path, '''
void irq(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,
 [26]=(u32)irq,[27]=(u32)irq,[28]=(u32)irq,[29]=(u32)irq,
 [31]=(u32)irq,[32]=(u32)irq,[33]=(u32)irq,[34]=(u32)irq,[35]=(u32)irq,[36]=(u32)irq};
void irq(void){ HANDLER }
void reset_handler(void){ BODY __asm volatile("bkpt #0"); TAIL }
'''.replace('HANDLER', handler).replace('BODY', body).replace('TAIL', tail))


def finish(engine, budget=257, deadline=100_000_000):
    for _ in range(100000):
        reason = engine.run(deadline, budget)
        if reason != Stop.BUDGET: return reason
    pytest.fail('PIO/DMA fixture exceeded bounded execution')


def control(channel, size=4, dreq=63, read=True, write=True, extra=0, chain=None):
    return 1 | ({1:0, 2:1, 4:2}[size] << 2) | (int(read)<<4) | (int(write)<<6) | \
        ((channel if chain is None else chain)<<13) | (dreq<<17) | extra


def configure(channel, src=SRC, dst=DST, count=8, ctrl=None):
    base = DMA+64*channel
    return f'R({base}u)={src}u; R({base+4}u)={dst}u; R({base+8}u)={count}u; R({base+16}u)={control(channel) if ctrl is None else ctrl}u;'


@pytest.mark.parametrize('channel', [0, 12, 13, 14, 15])
@pytest.mark.parametrize('size', [1, 2, 4])
def test_last_channels_copy_upper_sram_width_and_raw_control(tmp_path, channel, size):
    image = direct(tmp_path, f'''
 for(unsigned i=0;i<32;i++) ((volatile unsigned char*){SRC}u)[i]=i;
 {configure(channel, ctrl=control(channel, size, extra=1<<24))}
 R(0x50000450)=1u<<{channel};
 while(R({DMA+64*channel+12}u)&(1u<<26)){{}}
''')
    with Engine(board='pico2') as engine:
        engine.load(image); assert finish(engine) == Stop.BREAKPOINT
        assert engine.peek(DST, 8*size) == b''.join(bytes(range(i,i+size))[::-1] for i in range(0,8*size,size))
        state = engine.dma(); c = state.channels[channel]
        assert state.available and len(state.channels) == 16 and len(state.ints) == 4
        assert not c.busy and not c.remaining and c.ctrl & (1<<24)
        assert (c.read_addr,c.write_addr,c.reload) == (SRC+8*size,DST+8*size,8)
        assert state.intr == 1<<channel


@pytest.mark.parametrize('line', range(4))
def test_four_dma_interrupt_outputs_and_abort_reset(tmp_path, line):
    channel = 12+line
    image = direct(tmp_path, f'''
 R({SRC}u)=0x12345678;
 {configure(channel, count=1)}
 R({DMA+0x404+line*16}u)=1u<<{channel}; R(0xe000e100)=1u<<{10+line};
 R(0x50000450)=1u<<{channel};
 while(!R(0x20081000)) __asm volatile("wfi");
 R(0x40022000)=4; R(0x50000404)=65535; R(0x40023000)=4;
''', f'R(0x20081000)=R(0x50000400); R(0x50000400)=1u<<{channel};')
    for budget in (1,4096):
        with Engine(board='pico2') as engine:
            engine.load(image); assert finish(engine,budget) == Stop.BREAKPOINT
            assert u32(engine,DST) == 0x12345678 and u32(engine,0x20081000) == 1<<channel
            assert engine.dma().intr == 0 and engine.dma().inte == (0,)*4
            assert u32(engine,0x50000468) == 16


@pytest.mark.parametrize('reverse,increment,expected', [(False,True,(0,1,2,3)),(True,True,(3,2,1,0)),(True,False,(0,2,4,6))])
def test_rp2350_reverse_and_stride_addressing(tmp_path, reverse, increment, expected):
    start = SRC+12 if reverse and increment else SRC
    ctrl = control(15, read=increment, extra=int(reverse)<<5)
    image = direct(tmp_path, f'for(unsigned i=0;i<8;i++) R({SRC}u+4*i)=i; '+configure(15,src=start,count=4,ctrl=ctrl)+
                   'R(0x50000450)=32768; while(R(0x500003cc)&(1u<<26)){}')
    with Engine(board='pico2') as engine:
        engine.load(image); assert finish(engine) == Stop.BREAKPOINT
        assert struct.unpack('<4I',engine.peek(DST,16)) == expected


@pytest.mark.parametrize('block',range(3))
@pytest.mark.parametrize('window',[0,16])
def test_pio_all_blocks_gpio_window_waveform_and_sleep(tmp_path, block, window):
    p=0x50200000+block*0x100000; pin=25-window
    image=direct(tmp_path,f'''
 R(0x400280cc)={6+block}; R(0x40038068)=0x58;
 R({p+0x168}u)={window};
 R({p+0x48}u)=0xe301; R({p+0x4c}u)=0xe100;
 R({p+0xcc}u)=1u<<12; R({p+0xdc}u)=(1u<<26)|({pin}u<<5);
 R({p+0xd8}u)=0xe081; R({p+0xc8}u)=0x28000; R({p}u)=0x101;
''',tail='for(;;)__asm volatile("wfi");')
    traces=[]
    for budget in (1,4096):
        with Engine(board='pico2') as engine:
            engine.load(image); assert finish(engine)==Stop.BREAKPOINT;engine.events()
            end=engine.snapshot().time_ns+200_000
            assert finish(engine,budget,end)==Stop.DEADLINE
            edges=[e for e in engine.events() if e.kind==1 and e.source==25 and e.value in (0,1)]
            assert len(edges)>20
            assert all(b.time_ns-a.time_ns==(10000 if a.value else 5000) for a,b in zip(edges,edges[1:]))
            state=engine.pio(block)
            assert state.available and state.gpio_base==window and state.pio_version==1
            assert u32(engine,p+0x44)==0x10200404
            traces.append(edges)
    assert traces[0]==traces[1]


@pytest.mark.parametrize('block',range(3))
@pytest.mark.parametrize('line',[0,1])
def test_pio_irq7_routes_on_both_outputs(tmp_path,block,line):
    p=0x50200000+block*0x100000; irq=15+2*block+line
    image=direct(tmp_path,f'''
 R({p+0x170+12*line}u)=1u<<15; R(0xe000e100)=1u<<{irq};
 R({p+0xd8}u)=0xc007;
 while(!R(0x20081000)) __asm volatile("wfi");
''',f'R(0x20081000)=R({p+0x30}u); R({p+0x30}u)=128;')
    with Engine(board='pico2') as engine:
        engine.load(image);assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,0x20081000)==128 and engine.pio(block).irq==0


def test_pio_v1_cross_irq_mov_status_random_fifo_and_input_mask(tmp_path):
    p=0x50400000
    image=direct(tmp_path,f'''
 R({p+0xd8}u)=0xc01f; /* NEXT sets PIO0 IRQ7, not REL */
 R({p+0xcc}u)=0x1f000|(2u<<5)|0x17; /* STATUS from NEXT PIO IRQ7 */
 R({p+0xd8}u)=0xa025; /* MOV X, STATUS */
 R(0x20081000)=R({p+0x30}u);
 R({p+0xd8}u)=0x20df; /* WAIT 1 NEXT IRQ7 consumes it */
 R({p+0xd0}u)=0xcc000; /* PUT+GET, both CPU ports disconnected */
 R({p+0xd8}u)=0xe023; R({p+0xd8}u)=0xa0c1; /* ISR=3 */
 R({p+0xd8}u)=0x801b; /* MOV RXFIFO[3], ISR */
 R({p+0xd8}u)=0x809b; /* MOV OSR, RXFIFO[3] */
 R({p+0xd0}u)=0xc4000; /* GET only lets CPU write random RX */
 R({p+0x128}u)=0x12345678; R({p+0xd8}u)=0x8098;
''')
    with Engine(board='pico2') as engine:
        engine.load(image);assert finish(engine)==Stop.BREAKPOINT
        assert engine.pio(0).irq==engine.pio(2).irq==0
        assert engine.pio(2).sm[0].osr==0x12345678
        assert not engine.pio(2).sm[0].rx


def test_pio2_dma_tx_rx_high_channels_and_fifo_stalls(tmp_path):
    p=0x50400000;sm=p+0xc8+3*24
    image=direct(tmp_path,f'''
 for(unsigned i=0;i<8;i++) R({SRC}u+4*i)=0xa0+i;
 R({p+0x48}u)=0x80a0; R({p+0x4c}u)=0xa0c7; R({p+0x50}u)=0x8020;
 R({sm+4}u)=2u<<12;
 {configure(13,dst=p+0x1c,ctrl=control(13,dreq=19,write=False))}
 {configure(15,src=p+0x2c,ctrl=control(15,dreq=23,read=False,extra=2))}
 R(0x50000450)=0xa000; R({p}u)=0x808;
 while(R(0x500003cc)&(1u<<26)){{}}
''')
    traces=[]
    for budget in (1,4096):
        with Engine(board='pico2') as engine:
            engine.load(image);assert finish(engine,budget)==Stop.BREAKPOINT
            assert struct.unpack('<8I',engine.peek(DST,32))==tuple(range(0xa0,0xa8))
            assert engine.dma().intr==0xa000 and not engine.dma().channels[15].busy
            assert engine.pio(2).sm[3].stalled==2
            traces.append((engine.snapshot(),engine.pio(2),engine.dma()))
    assert traces[0]==traces[1]


def test_adc_dma_dreq48_and_irq3_wake(tmp_path):
    from test_rp2350_adc import PINS
    image=direct(tmp_path,PINS+f'''
 R(0x400a0008)=0x01000009; R(0x400a0010)=47999u<<8;
 {configure(15,src=0x400a000c,ctrl=control(15,dreq=48,read=False))}
 R(0x50000434)=32768; R(0xe000e100)=1u<<13; R(0x50000450)=32768;
 R(0x400a0000)=9;
 while(!R(0x20081000)) __asm volatile("wfi");
''','R(0x50000400)=32768; R(0x400a3000)=8; R(0x20081000)=1;')
    with Engine(board='pico2') as engine:
        engine.load(image);engine.adc(0,1234,0)
        assert finish(engine)==Stop.BREAKPOINT
        assert struct.unpack('<8I',engine.peek(DST,32))==(1234,)*8
        assert engine.snapshot().time_ns>=7_000_000


@pytest.mark.parametrize('body,match',[
    ('R(0x500003c8)=0x20000001;', 'transfer-count mode'),
    (configure(15,ctrl=control(15,dreq=54))+'R(0x50000450)=32768;', 'DREQ'),
    ('R(0x500004bc)=0;', 'Secure privileged'),
    ('R(0x50000500)=1;', 'protection'),
    ('R(0x50400168)=32;', 'GPIOBASE'),
    ('R(0x504000d0)=0; R(0x504000d8)=0x8098;', 'instruction'),
    ('R(0x50000430)=1;', 'RP2350'),
])
def test_reserved_modes_do_not_fall_back_to_rp2040(tmp_path,body,match):
    image=direct(tmp_path,body)
    with Engine(board='pico2') as engine:
        engine.load(image)
        with pytest.raises(SimulationError,match=match):finish(engine)


def test_sdk_pio2_dma13_dma15_irq3_and_gpio(sdk,tmp_path):
    source,image=tmp_path/'main.c',tmp_path/'firmware.elf'
    source.write_text((ROOT/'firmware/rp2350_phase5/pio_dma.c').read_text())
    SdkFirmwareBuild(source,image,target='pico2',options={'sdk_path':str(sdk)}).finish()
    traces=[]
    for budget in (17,4096):
        with Engine(board='pico2') as engine:
            engine.load(image,startup='sdk');assert finish(engine,budget)==Stop.BREAKPOINT
            assert struct.unpack('<8I',engine.peek(object_address(image,'received'),32))==(0,1,0,1,1,0,0,1)
            assert u32(engine,object_address(image,'completed'))==1
            assert not engine.dma().channels[15].busy
            events=engine.events()
            assert [e.value for e in events if e.kind==1 and e.source==25][-5:]==[1,0,1,0,1]
            traces.append((engine.snapshot(),events))
    assert traces[0]==traces[1]


@pytest.mark.parametrize('write_ring',[False,True])
def test_native_ring_fields_and_chaining_to_channel15(tmp_path,write_ring):
    ctrl=control(14,extra=(4<<8)|(int(write_ring)<<12),chain=15)
    image=direct(tmp_path,f'''
 for(unsigned i=0;i<16;i++) R({SRC}u+4*i)=i;
 {configure(15,src=SRC+48,dst=DST+48,count=2)}
 {configure(14,count=10,ctrl=ctrl)}
 R(0x50000450)=1u<<14;
 while(!(R(0x50000400)&32768)){{}}
''')
    with Engine(board='pico2') as engine:
        engine.load(image);assert finish(engine)==Stop.BREAKPOINT
        if write_ring:assert struct.unpack('<4I',engine.peek(DST,16))==(8,9,6,7)
        else:assert struct.unpack('<10I',engine.peek(DST,40))==(0,1,2,3,0,1,2,3,0,1)
        assert struct.unpack('<2I',engine.peek(DST+48,8))==(12,13)
        assert engine.dma().intr==0xc000


@pytest.mark.parametrize('src,dst,error',[(0x20082000,DST,1<<30),(SRC,0x20082000,1<<29),
    (0xd0000000,DST,1<<30),(SRC,0xe000e100,1<<29),(SRC,0x10000000,1<<29),(0x10400000,DST,1<<30)])
def test_dma_bus_errors_stop_channel_and_preserve_cpu(tmp_path,src,dst,error):
    image=direct(tmp_path,configure(15,src=src,dst=dst,count=1)+'R(0x50000450)=32768; while(R(0x500003cc)&(1u<<26)){}')
    with Engine(board='pico2') as engine:
        engine.load(image);assert finish(engine)==Stop.BREAKPOINT
        c=engine.dma().channels[15]
        assert not c.busy and c.ctrl & error and c.ctrl & (1<<31)
        assert engine.dma().intr==32768


@pytest.mark.parametrize('mode',[1,15])
def test_repeat_endless_pause_and_abort(tmp_path,mode):
    image=direct(tmp_path,f'R({SRC}u)=123; '+configure(15,count=(mode<<28)|1,ctrl=control(15,read=False,write=False))+
        'R(0x50000450)=32768; for(unsigned i=0;i<20;i++) __asm volatile("nop"); R(0x500003d0)&=~1u;',
        tail='R(0x50000464)=32768; __asm volatile("bkpt #0"); for(;;){}')
    with Engine(board='pico2') as engine:
        engine.load(image);assert finish(engine)==Stop.BREAKPOINT
        assert engine.dma().channels[15].busy and not engine.dma().channels[15].ctrl & 1
        assert u32(engine,DST)==123
        assert finish(engine)==Stop.BREAKPOINT
        assert not engine.dma().channels[15].busy and u32(engine,0x50000464)==0


@pytest.mark.parametrize('external',[False,True])
def test_spi_dma_dreqs_and_external_request_ownership(tmp_path,external):
    pins='''R(0x40028084)=1; R(0x4002808c)=5; R(0x40028094)=1; R(0x4002809c)=1;
 R(0x40038044)=0x58;R(0x40038048)=0x58;R(0x4003804c)=0x58;R(0x40038050)=0x58;
 R(0xd0000038)=1u<<17;'''
    image=direct(tmp_path,pins+f'''
 for(unsigned i=0;i<8;i++) R({SRC}u+4*i)=0xa0+i;
 R(0x40080000)=7; R(0x40080010)=2; R(0x40080024)=3; R(0x40080004)={2 if external else 3};
 {configure(13,dst=0x40080008,ctrl=control(13,dreq=24,write=False))}
 {configure(15,src=0x40080008,ctrl=control(15,dreq=25,read=False,extra=2))}
 R(0x50000450)=0xa000; while(R(0x500003cc)&(1u<<26)){{}}
''')
    project=Project(board='pico2',builtin='',components=[Component('loopback','spi_loopback')],
        wires=[(f'pico:GP{p}',f'loopback:{n}') for p,n in zip((16,17,18,19),('miso','cs','sck','mosi'))])
    with closing(Simulation(project)) as sim:
        sim.load(image)
        for _ in range(10000):
            reason=sim.run(10_000_000,17)
            if reason!=Stop.BUDGET:break
        assert reason==Stop.BREAKPOINT
        assert struct.unpack('<8I',sim.engine.peek(DST,32))==tuple(range(0xa0,0xa8))
        if external:assert sim.devices['loopback'].transactions==8

@pytest.mark.parametrize('block',range(3))
def test_pio_v1_input_count_wait_jmp_pin_and_cross_enable(tmp_path,block):
    p=0x50200000+block*0x100000
    image=direct(tmp_path,f'''
 R(0x400280cc)=5;R(0x40038068)=0x58;R(0xd0000030)=1u<<25;R(0xd0000010)=1u<<25;
 R({p+0xcc}u)=24u<<24; R({p+0xd8}u)=0x20e1; /* WAIT 1 JMPPIN+1 */
 R({p+0xdc}u)=24u<<15;R({p+0xd0}u)=1;R({p+0xd8}u)=0xa0c0; /* MOV ISR,PINS masks GP25 */
 R({p+0xd8}u)=0x8020; R(0x20081000)=R({p+0x20}u);
 R({p+0xd0}u)=2;R({p+0xd8}u)=0xa0c0;R({p+0xd8}u)=0x8020;R(0x20081004)=R({p+0x20}u);
 R({p+0x48}u)=0x0000; /* all SMs safely loop at JMP 0 */
 R({p}u)=(1u<<24)|(8u<<16)|(4u<<20);
 R(0x20081008)=R({0x50200000+((block+2)%3)*0x100000}u);
 R(0x2008100c)=R({0x50200000+((block+1)%3)*0x100000}u);
 R({p}u)=(1u<<25)|(8u<<16)|(4u<<20);
''')
    with Engine(board='pico2') as engine:
        engine.load(image);assert finish(engine)==Stop.BREAKPOINT
        assert struct.unpack('<4I',engine.peek(0x20081000,16))==(0,2,8,4)
        assert all(not sm.enabled for b in range(3) for sm in engine.pio(b).sm)


@pytest.mark.parametrize('dreq', [28,30,32,43,44,46])
def test_uart_pwm_i2c_native_dma_request_mapping(tmp_path,dreq):
    if dreq in (28,30):
        index=(dreq-28)//2;base=0x40070000+index*0x8000
        setup=f'R({base+0x30}u)=0x101;R({base+0x48}u)=2;R({SRC}u)=65;'
        # DMACR TXDMAE is bit 1.
        src,dst,count,width=SRC,base,1,1
    elif dreq in (44,46):
        index=(dreq-44)//2;base=0x40090000+index*0x8000
        # The external device request is acknowledged by the host oracle.
        setup=f'R({base}u)=0x65;R({base+4}u)=0x50;R({base+0x6c}u)=1;R({base+0x88}u)=2;R({SRC}u)=0x241;'
        src,dst,count,width=SRC,base+0x10,1,4
    else:
        slice=dreq-32;base=0x400a8000+20*slice
        setup=f'R({base+0x10}u)=3;R({base}u)=1;R({SRC}u)=0x1234;'
        src,dst,count,width=SRC,DST,3,4
    image=direct(tmp_path,setup+configure(15,src=src,dst=dst,count=count,
         ctrl=control(15,size=width,dreq=dreq,read=False,write=dreq in (32,43)))+
         'R(0x50000450)=32768;while(R(0x500003cc)&(1u<<26)){}')
    with Engine(board='pico2') as engine:
        engine.load(image)
        reason=finish(engine)
        if dreq in (44,46):
            assert reason==Stop.DEVICE_REQUEST
            request=engine.device_request()
            assert (request.bus,request.controller,request.target,request.value,request.flags)==(0,(dreq-44)//2,0x50,65,2)
            engine.complete_device(request,0,True)
            reason=finish(engine)
        assert reason==Stop.BREAKPOINT
        assert engine.dma().intr==32768
        if dreq in (32,43):assert struct.unpack('<3I',engine.peek(DST,12))==(0x1234,)*3
        elif dreq in (28,30):assert bytes(e.value for e in engine.events() if e.kind==2)==b'A'


def test_cross_block_masks_do_not_keep_disabled_pio_clock_events_running(tmp_path):
    image=direct(tmp_path,'R(0x50400000)=(1u<<25)|(8u<<16)|(4u<<20);',tail='for(;;)__asm volatile("wfi");')
    with Engine(board='pico2') as engine:
        engine.load(image);assert finish(engine)==Stop.BREAKPOINT
        assert engine.run(1_000_000_000,budget=100)==Stop.DEADLINE
        assert engine.snapshot().time_ns==1_000_000_000

@pytest.mark.parametrize('bus',['spi','i2c'])
def test_external_dma_host_request_is_delivered_while_cpu_sleeps(tmp_path,bus):
    pins='''R(0x40028084)=1;R(0x4002808c)=5;R(0x40028094)=1;R(0x4002809c)=1;
 R(0x40038044)=0x58;R(0x40038048)=0x58;R(0x4003804c)=0x58;R(0x40038050)=0x58;R(0xd0000038)=1u<<17;'''
    setup=pins+'R(0x40080000)=7;R(0x40080004)=2;R(0x40080010)=2;' if bus=='spi' else 'R(0x40090000)=0x65;R(0x40090004)=0x50;R(0x4009006c)=1;'
    image=direct(tmp_path,setup+f'R({SRC}u)=0x41;R(0x50000440)=0x000103e8;'+
                 configure(15,dst=0x40080008 if bus=='spi' else 0x40090010,count=1,
                           ctrl=control(15,dreq=59,read=False,write=False))+
                 'R(0x50000450)=32768;for(;;)__asm volatile("wfi");')
    with Engine(board='pico2') as engine:
        engine.load(image);assert finish(engine)==Stop.DEVICE_REQUEST
        request=engine.device_request()
        assert request.value==0x41 and request.bus==int(bus=='spi')
        assert request.time_ns==engine.snapshot().time_ns<10_000_000
        engine.complete_device(request,0x5a,True)
        assert finish(engine,deadline=20_000_000)==Stop.DEADLINE
        assert engine.dma().intr==32768
