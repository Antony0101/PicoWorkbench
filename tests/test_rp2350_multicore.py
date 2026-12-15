"""Two M33 cores: pinned SDK launch, local state and shared SIO oracles."""
import struct
from pathlib import Path
import pytest
from rp2040_sim.engine import Engine, Stop, SimulationError
from rp2040_sim.build import SdkFirmwareBuild, ROOT
from test_rp2350_cpu import compile_fixture, u32
from test_rp2350_sdk import sdk, object_address

HELPERS = r'''
void core1(void); void fifo_irq(void); void bell_irq(void); void tick_irq(void); void gpio_irq(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[15]=(u32)tick_irq,
 [37]=(u32)gpio_irq,[41]=(u32)fifo_irq,[42]=(u32)bell_irq};
static void push(u32 value) {while(!(R(0xd0000050)&2)){} R(0xd0000054)=value; __asm volatile("sev");}
static u32 pop(void) {while(!(R(0xd0000050)&1)) __asm volatile("wfe"); return R(0xd0000058);}
static void launch(void) {
 const u32 cmd[6]={0,0,1,0x10000000,0x20080000,(u32)core1};
 for(unsigned i=0;i<6;i++){push(cmd[i]); (void)pop();}
}
void fifo_irq(void){while(R(0xd0000050)&1) { R(0x20081000+4*R(0xd0000000))=pop(); }}
void bell_irq(void){u32 id=R(0xd0000000);R(0x20081010+4*id)++; R(0xd000018c)=255;}
void tick_irq(void){R(0x20081020+4*R(0xd0000000))++; R(0xe000e010)=0;}
void gpio_irq(void){u32 id=R(0xd0000000);R(0x20081030+4*id)++;R(0x40028000+0x260+0x48*id)=0;}
'''

def direct(tmp_path, source):
    return compile_fixture(tmp_path, HELPERS+source)

def finish(engine, budget=257, deadline=20_000_000):
    for _ in range(100000):
        reason=engine.run(deadline,budget)
        if reason != Stop.BUDGET: return reason
    pytest.fail('Two-core firmware exceeded bounded execution')

@pytest.mark.parametrize('budget',[1,7,4096])
def test_launch_mailboxes_cpuid_shared_sram_and_return(tmp_path,budget):
    elf=direct(tmp_path,r'''
void core1(void){R(0x20081104)=R(0xd0000000); u32 n=pop();push(n+1);}
void reset_handler(void){R(0x20081100)=R(0xd0000000); launch(); push(41); R(0x20081108)=pop();
 while(R(0x20081104)!=1){} __asm volatile("bkpt #0");for(;;){}}
''')
    with Engine(board='pico2') as engine:
        engine.load(elf); assert finish(engine,budget)==Stop.BREAKPOINT
        assert struct.unpack('<3I',engine.peek(0x20081100,12))==(0,1,42)
        state=engine.cores(); assert state.boot_stage==6 and not state.proc1_off
        assert all(c.available and c.launched for c in state.core)
        assert state.core[1].instructions>0
        assert engine.snapshot().instructions==sum(c.instructions for c in state.core)
        for _ in range(10): engine.run(budget=1)
        assert engine.cores().core[1].sleeping==3

@pytest.mark.parametrize('budget',[1,4096])
def test_fifo_irq25_and_all_eight_doorbells_are_local(tmp_path,budget):
    elf=direct(tmp_path,r'''
void core1(void){
 R(0xe000e100)=(1u<<25)|(1u<<26);
 R(0xd0000180)=255;
 while(R(0x20081004)!=123) __asm volatile("wfi");
 push(456); R(0x20081100)=R(0xd0000188); R(0xd0000180)=128;
 while(!R(0x20081014)) __asm volatile("wfi");
 R(0x20081104)=R(0xd0000188); for(;;)__asm volatile("wfe");
}
void reset_handler(void){launch();
 R(0xe000e280)=1u<<25; R(0xe000e100)=(1u<<25)|(1u<<26);
 while(!R(0x20081010)) __asm volatile("wfi");
 push(123); while(R(0x20081000)!=456) __asm volatile("wfi");
 while(R(0x20081010)!=2) __asm volatile("wfi");
 R(0xd0000180)=255;
 while(!R(0x20081014)){} __asm volatile("bkpt #0"); for(;;){}}
''')
    with Engine(board='pico2') as engine:
        engine.load(elf); assert finish(engine,budget)==Stop.BREAKPOINT
        assert struct.unpack('<2I',engine.peek(0x20081000,8))==(456,123)
        assert u32(engine,0x20081010)==2 and u32(engine,0x20081014)==1
        state=engine.cores()
        assert state.core[0].nvic_enable == state.core[1].nvic_enable == (1<<25)|(1<<26)
        assert state.doorbells[0]==0

@pytest.mark.parametrize('lock',[0,31])
def test_spinlock_mutual_exclusion_and_debug_peeks_do_not_claim(tmp_path,lock):
    elf=direct(tmp_path,r'''
static void work(void){for(unsigned i=0;i<100;i++){
 while(!R(LOCK)){} u32 value=R(0x20081100); __asm volatile("nop; nop; nop");
 R(0x20081100)=value+1; R(LOCK)=0;}}
void core1(void){work(); push(1);}
void reset_handler(void){launch();work();(void)pop();__asm volatile("bkpt #0");for(;;){}}
'''.replace('LOCK',str(0xd0000100+4*lock)+'u'))
    with Engine(board='pico2') as engine:
        engine.load(elf)
        for _ in range(5): assert u32(engine,0xd0000100+4*lock)==1<<lock
        assert engine.cores().spinlocks==0
        assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,0x20081100)==200 and engine.cores().spinlocks==0

@pytest.mark.parametrize('budget',[1,4096])
def test_proc1_reset_and_sdk_handshake_relaunch_preserve_shared_state(tmp_path,budget):
    elf=direct(tmp_path,r'''
void core1(void){R(0x20081100)++;push(R(0x20081100));for(;;)__asm volatile("wfe");}
void reset_handler(void){
 R(0xd000017c); /* lock 31 intentionally held across PROC1 reset */
 for(unsigned n=1;n<=3;n++){
  launch(); if(pop()!=n) {R(0x20081104)=99;break;}
  R(0x40018004)=1u<<24; while(!(R(0x40018004)&(1u<<24))){}
  R(0x40018004)=0; (void)pop();
 }
 R(0x20081108)=R(0xd000005c); __asm volatile("bkpt #0");for(;;){}}
''')
    with Engine(board='pico2') as engine:
        engine.load(elf); assert finish(engine,budget)==Stop.BREAKPOINT
        assert struct.unpack('<3I',engine.peek(0x20081100,12))==(3,0,1<<31)
        state=engine.cores(); assert not state.core[1].launched
        assert state.spinlock_owner[31]==1 and state.boot_stage==0

@pytest.mark.parametrize('bad', ['0x10000004,0x20080000,(u32)core1','0x10000000,0x20090000,(u32)core1',
                                '0x10000000,0x20080000,0x10000100','0x10000000,0x20080002,(u32)core1'])
def test_invalid_launch_stops_before_core1_execution(tmp_path,bad):
    elf=direct(tmp_path,r'''
void core1(void){R(0x20081100)=99;}
void reset_handler(void){const u32 words[6]={0,0,1,BAD};for(unsigned i=0;i<6;i++){push(words[i]);(void)pop();}for(;;){}}
'''.replace('BAD',bad))
    with Engine(board='pico2') as engine:
        engine.load(elf)
        with pytest.raises(SimulationError,match='Invalid core 1 launch'): finish(engine)
        assert u32(engine,0x20081100)==0 and not engine.cores().core[1].launched

@pytest.mark.parametrize('external',[False,True])
def test_independent_systick_reference_generators_and_gpio_irq_ownership(tmp_path,external):
    elf=direct(tmp_path,r'''
static void setup(void){u32 id=R(0xd0000000);
 R(0x40108004+12*id)=12; R(0x40108000+12*id)=1;
 R(0xe000e014)=19+id*20; R(0xe000e018)=0;
 R(0xe000e100)=1u<<21; R(0x40028000+0x260+0x48*id)=1;
 R(0xe000e010)=CTRL;
 while(!R(0x20081020+4*id)) __asm volatile("wfi");}
void core1(void){setup();push(1);for(;;)__asm volatile("wfe");}
void reset_handler(void){launch();setup();(void)pop();__asm volatile("bkpt #0");for(;;){}}
'''.replace('CTRL','3' if external else '7'))
    with Engine(board='pico2',clock_hz=150_000_000) as engine:
        engine.load(elf); assert finish(engine)==Stop.BREAKPOINT
        assert struct.unpack('<2I',engine.peek(0x20081020,8))==(1,1)
        assert struct.unpack('<2I',engine.peek(0x20081030,8))==(1,1)
        assert engine.cores().core[0].systick_load==19 and engine.cores().core[1].systick_load==39


def test_each_core_keeps_fpu_stack_limits_masks_and_high_irq_bank(tmp_path):
    elf=direct(tmp_path,r'''
static void setup(void){u32 id=R(0xd0000000),v;
 R(0xe000ed88)=0xf00000;
 v=0x20070000+id*0x100;__asm volatile("msr msplim,%0"::"r"(v));
 v=0x20060000+id*0x100;__asm volatile("msr psplim,%0"::"r"(v));
 v=0x3f800000+id*0x800000;__asm volatile("vmov s0,%0; vmov s31,%0"::"r"(v));
 v=0x40+id*0x20;__asm volatile("msr basepri,%0"::"r"(v));
 v=1;__asm volatile("msr primask,%0; msr faultmask,%0"::"r"(v));
 R(0xe000e104)=1u<<19;R(0xe000e204)=1u<<19;}
void core1(void){setup();push(1);for(;;)__asm volatile("wfe");}
void reset_handler(void){launch();setup();(void)pop();__asm volatile("bkpt #0");for(;;){}}
''')
    with Engine(board='pico2') as engine:
        engine.load(elf); assert finish(engine)==Stop.BREAKPOINT
        for i,c in enumerate(engine.cores().core):
            assert c.msplim==0x20070000+256*i and c.psplim==0x20060000+256*i
            assert c.fp_registers[0]==c.fp_registers[31]==0x3f800000+i*0x800000
            assert c.basepri==0x40+i*0x20 and c.primask==c.faultmask==1
            assert c.irq_banks[1][0]==c.irq_banks[1][1]==1<<19

@pytest.fixture(scope='module')
def sdk_multicore(tmp_path_factory,sdk):
    root=tmp_path_factory.mktemp('rp2350-multicore-sdk')
    source=root/'main.c';source.write_text((ROOT/'firmware/rp2350_phase6/multicore.c').read_text())
    image=root/'firmware.elf'
    SdkFirmwareBuild(source,image,target='pico2',options={'sdk_path':str(sdk)}).finish()
    return image


def test_sdk_two_core_demo_counts_led_and_budget_determinism(sdk_multicore):
    results=[]
    for budget in (7,4096):
        with Engine(board='pico2',clock_hz=150_000_000) as engine:
            engine.load(sdk_multicore,startup='sdk');events=[]
            for _ in range(100000):
                reason=engine.run(3_000_000_000,budget);events.extend(engine.events())
                if reason != Stop.BUDGET: break
            assert reason==Stop.BREAKPOINT
            for name in ('sent','processed','replies'): assert u32(engine,object_address(sdk_multicore,name))==8
            assert engine.peek(object_address(sdk_multicore,'core_ids'),8)==struct.pack('<2I',0,1)
            uart=bytes(e.value for e in events if int(e.kind)==2)
            assert uart==b''.join(f'Core 1 count: {i:08x}\r\n'.encode() for i in range(1,9))
            gpio=[(e.time_ns,e.value) for e in events if int(e.kind)==1 and e.source==25]
            assert [v for _,v in gpio][-8:]==[1,0]*4
            assert all(c.available and c.launched for c in engine.cores().core)
            results.append((engine.snapshot(),engine.cores(),events))
    assert results[0]==results[1]

@pytest.mark.parametrize('writer',['core1','dma'])
def test_exclusive_monitor_rejects_intervening_aba_writes(tmp_path,writer):
    dma=r'''
 R(0x20081200)=0; R(0x500003c0)=0x20081200;R(0x500003c4)=0x20081100;
 R(0x500003c8)=1;R(0x500003d0)=1|(2u<<2)|(15u<<13)|(63u<<17);
 R(0x50000450)=1u<<15;while(R(0x500003cc)&(1u<<26)){}
'''
    elf=direct(tmp_path,r'''
void core1(void){while(!R(0x20081104)){} R(0x20081100)=1; WRITE
 R(0x20081108)=1;__asm volatile("sev");for(;;)__asm volatile("wfe");}
void reset_handler(void){launch();u32 value,status;
 __asm volatile("ldrex %0,[%1]":"=r"(value):"r"(0x20081100):"memory");
 R(0x20081104)=1;while(!R(0x20081108)) __asm volatile("wfe");
 __asm volatile("strex %0,%1,[%2]":"=&r"(status):"r"(5),"r"(0x20081100):"memory");
 R(0x2008110c)=status;
 __asm volatile("ldrex %0,[%1]":"=r"(value):"r"(0x20081100):"memory");
 __asm volatile("strex %0,%1,[%2]":"=&r"(status):"r"(7),"r"(0x20081100):"memory");
 R(0x20081110)=status;__asm volatile("bkpt #0");for(;;){}}
'''.replace('WRITE',dma if writer=='dma' else 'R(0x20081100)=0;'))
    with Engine(board='pico2') as engine:
        engine.load(elf); assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,0x20081100)==7
        assert struct.unpack('<2I',engine.peek(0x2008110c,8))==(1,0)


def test_breakpoint_core1_and_single_step_preserve_scheduler_state(tmp_path):
    elf=direct(tmp_path,r'''
void core1(void){R(0x20081100)=1;__asm volatile("bkpt #0");R(0x20081100)=2;for(;;)__asm volatile("wfe");}
void reset_handler(void){launch();for(;;)__asm volatile("wfe");}
''')
    with Engine(board='pico2') as engine:
        engine.load(elf); assert finish(engine)==Stop.BREAKPOINT
        before=engine.cores(); assert before.active_core==1 and u32(engine,0x20081100)==1
        old=engine.snapshot(); assert old.registers==before.core[0].registers
        assert u32(engine,0xd0000000)==0 and engine.cores().active_core==1
        engine.step(); assert engine.snapshot().instructions==old.instructions+1
        for _ in range(20):engine.run(budget=10)
        assert u32(engine,0x20081100)==2


def test_core1_stack_limit_fault_is_local_and_returns(tmp_path):
    source=HELPERS.replace('[15]=(u32)tick_irq,','[15]=(u32)tick_irq,[6]=(u32)usage_irq,').replace('void core1(void);','void core1(void);void usage_irq(void);')+r'''
void reset_handler(void){launch();for(;;)__asm volatile("wfe");}
'''
    elf=compile_fixture(tmp_path,source,r'''
.global core1
.type core1,%function
.thumb_func
core1:
 ldr r0,=0xe000ed24
 ldr r1,=0x40000
 str r1,[r0]
 mrs r0,msp
 sub r1,r0,#32
 msr msplim,r1
 push.w {r0-r12,lr}
 bkpt #0
 b .
.global usage_irq
.type usage_irq,%function
.thumb_func
usage_irq:
 ldr r0,=0x20081100
 mrs r1,ipsr
 str r1,[r0]
 ldr r2,=0xe000ed28
 ldr r1,[r2]
 str r1,[r0,#4]
 mrs r3,msp
 ldr r0,[r3,#24]
 adds r0,#4
 str r0,[r3,#24]
 bx lr
''')
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,0x20081100)==6 and u32(engine,0x20081104)&(1<<20)
        c0,c1=engine.cores().core
        assert c0.msplim==0 and c1.msplim==0x2007ffe0
        assert u32(engine,0xe000ed28)==0  # debug peeks retain core-0 PPB
        assert engine.cores().active_core==1


def test_two_core_project_recording_replays_across_budgets(sdk_multicore,tmp_path):
    from contextlib import closing
    from rp2040_sim.project import Project
    from rp2040_sim.controller import Simulation
    project=Project.load(ROOT/'examples/pico2-sdk-multicore.json')
    with closing(Simulation(project)) as sim:
        sim.load(sdk_multicore);events=[]
        for _ in range(100000):
            reason=sim.run(1_100_000_000,4096);events.extend(sim.engine.events())
            if reason!=Stop.BUDGET:break
        assert reason==Stop.DEADLINE
        assert u32(sim.engine,object_address(sdk_multicore,'replies'))==4
        state,cores=sim.engine.snapshot(),sim.engine.cores()
        recording=tmp_path/'multicore-replay.json';sim.export_recording(recording)
        assert sim.replay(recording,1_100_000_000,budget=7)==events
        assert sim.engine.snapshot()==state and sim.engine.cores()==cores


def test_exception_entry_clears_each_cores_local_exclusive_monitor(tmp_path):
    elf=direct(tmp_path,r'''
static void work(void){u32 value,status;
 R(0xe000e100)=1u<<26;
 __asm volatile("ldrex %0,[%1]":"=r"(value):"r"(0x20081100):"memory");
 R(0xd0000188)=1; /* local doorbell handler interrupts this reservation */
 __asm volatile("strex %0,%1,[%2]":"=&r"(status):"r"(5),"r"(0x20081100):"memory");
 R(0x20081110+4*R(0xd0000000))=status;}
void core1(void){work();push(1);for(;;)__asm volatile("wfe");}
void reset_handler(void){launch();work();(void)pop();__asm volatile("bkpt #0");for(;;){}}
''')
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        assert struct.unpack('<2I',engine.peek(0x20081110,8))==(1,1)
        assert u32(engine,0x20081100)==0


def test_sdk_custom_stack_reset_relaunch_and_fpu_runtime(sdk,tmp_path):
    source=tmp_path/'reset.c';image=tmp_path/'reset.elf'
    source.write_text(r'''
#include "pico/stdlib.h"
#include "pico/multicore.h"
static uint32_t custom_stack[512];
volatile uint32_t rounds, ids[3], values[3];
static void worker(void){
 uint32_t n=rounds;ids[n]=get_core_num();
 volatile float a=(float)(n+1),b=2.0f,result=a*b;
 values[n]=*(volatile uint32_t*)&result;
 multicore_fifo_push_blocking(n+10);
 for(;;)__wfe();
}
int main(void){
 for(uint32_t n=0;n<3;n++){
  if(n)multicore_reset_core1();rounds=n;
  multicore_launch_core1_with_stack(worker,custom_stack,sizeof(custom_stack));
  if(multicore_fifo_pop_blocking()!=n+10) __breakpoint();
 }
 __breakpoint();for(;;)__wfi();
}
''')
    SdkFirmwareBuild(source,image,target='pico2',options={'sdk_path':str(sdk)}).finish()
    with Engine(board='pico2',clock_hz=150_000_000) as engine:
        engine.load(image,startup='sdk');assert finish(engine)==Stop.BREAKPOINT
        assert engine.peek(object_address(image,'ids'),12)==struct.pack('<3I',1,1,1)
        assert engine.peek(object_address(image,'values'),12)==struct.pack('<3f',2.0,4.0,6.0)
        c0,c1=engine.cores().core
        assert c0.control&4==0 and c1.control&4


def test_bundled_direct_two_core_port_has_native_timer_fifo_and_doorbell_irqs(tmp_path):
    from rp2040_sim.build import build
    from rp2040_sim.targets import starter_linker,get_target
    source=tmp_path/'main.c';linker=tmp_path/'direct.ld';image=tmp_path/'direct.elf'
    source.write_text((ROOT/'firmware/rp2350_phase6/direct.c').read_text())
    linker.write_text(starter_linker('pico2'));build(source,image,linker,target=get_target('pico2'))
    results=[]
    for budget in (1,4096):
        with Engine(board='pico2') as engine:
            engine.load(image);events=[]
            for _ in range(100000):
                reason=engine.run(3_000_000_000,budget);events.extend(engine.events())
                if reason!=Stop.BUDGET:break
            assert reason==Stop.BREAKPOINT
            assert bytes(e.value for e in events if e.kind==2)==b''.join(f'Core 1 count: {i:08x}\n'.encode() for i in range(1,9))
            for name in ('sent','processed','replies'): assert u32(engine,object_address(image,name))==8
            assert engine.peek(object_address(image,'core_ids'),8)==struct.pack('<2I',0,1)
            assert engine.cores().core[0].nvic_enable==(1<<25)|(1<<26)|1
            assert [e.value for e in events if e.kind==1 and e.source==25 and e.value<=1][-8:]==[1,0]*4
            results.append((engine.snapshot(),engine.cores(),events))
    assert results[0]==results[1]
