"""Secure RP2350 eight-region PMSAv8 permissions and MemManage recovery."""
import struct
from pathlib import Path
import pytest
from rp2040_sim.engine import Engine, SimulationError, Stop
from test_rp2350_cpu import compile_fixture, u32

def finish(engine, budget=10000):
    for _ in range(100000):
        reason=engine.run(budget=budget)
        if reason!=Stop.BUDGET:return reason
    pytest.fail('MPU firmware exceeded its instruction bound')


BASE=0xe000ed90
PREFIX=r'''
void mem_handler(void);void hard_handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[3]=(u32)hard_handler,[4]=(u32)mem_handler};
static void region(u32 index,u32 base,u32 limit){
 R(0xe000ed98)=index;R(0xe000ed9c)=base;R(0xe000eda0)=limit;}
'''
HANDLERS=r'''
.global mem_handler
.type mem_handler,%function
.thumb_func
mem_handler:
 b recover
.global hard_handler
.type hard_handler,%function
.thumb_func
hard_handler:
 b recover
.thumb_func
recover:
 ldr r0,=0x20081000
 mrs r1,ipsr
 str r1,[r0]
 ldr r2,=0xe000ed28
 ldr r1,[r2]
 str r1,[r0,#4]
 ldr r1,[r2,#4]
 str r1,[r0,#8]
 ldr r1,[r2,#12]
 str r1,[r0,#12]
 ldr r1,=0xe000ed24
 ldr r1,[r1]
 str r1,[r0,#16]
 ldr r1,=0xe000ed94
 movs r2,#0
 str r2,[r1]
 bx lr
'''


def image(tmp_path,body,handlers=HANDLERS):
    return compile_fixture(tmp_path,PREFIX+'void reset_handler(void){'+body+'__asm volatile("bkpt #0");for(;;){}}',handlers)

@pytest.mark.parametrize('enabled',[True,False])
def test_read_only_write_memmanage_or_hardfault_recovers_without_early_store(tmp_path,enabled):
    handlers=HANDLERS.replace(' ldr r1,=0xe000ed94',' ldr r2,=0x20080000\n ldr r1,[r2]\n str r1,[r0,#20]\n ldr r1,=0xe000ed94')
    elf=image(tmp_path,f'''
 R(0x20080000)=0x11223344;
 R(0xe000ed24)={1<<16 if enabled else 0}u;
 R(0xe000edc0)=0xff;region(7,0x20080005,0x20080001);
 R(0xe000ed94)=5;__asm volatile("dsb;isb");
 R(0x20080000)=0xaabbccdd;R(0x20081020)=R(0x20080000);
''',handlers)
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        values=struct.unpack('<5I',engine.peek(0x20081000,20))
        assert values[0]==(4 if enabled else 3)
        assert values[1]&0xff==0x82 and bool(values[2]&(1<<30))==(not enabled)
        assert values[3]==0x20080000
        assert bool(values[4]&1)==enabled
        assert u32(engine,0x20081014)==0x11223344
        assert u32(engine,0x20081020)==0xaabbccdd
        assert u32(engine,BASE)==0x800


def test_register_reset_aliases_last_region_and_cold_reset(tmp_path):
    body='R(0xe000edc0)=0xff44aa00;R(0xe000edc4)=0x11223344;'
    for group in (0,4):
        body+=f'R(0xe000ed98)={group};'
        for slot in range(4):
            i=group+slot
            body+=f'R({0xe000ed9c+8*slot}u)={0x20000000+i*32+5}u;R({0xe000eda0+8*slot}u)={0x20000000+i*32+0x11}u;'
    body+='R(0xe000ed98)=15;'
    elf=image(tmp_path,body)
    with Engine(board='pico2') as engine:
        engine.load(elf)
        initial=engine.mpu(1)
        assert initial.available and not initial.enabled and len(initial.regions)==8
        assert all(not r.rbar and not r.rlar for r in initial.regions)
        assert finish(engine)==Stop.BREAKPOINT
        state=engine.mpu()
        assert state.rnr==7 and state.mair==(0xff44aa00,0x11223344)
        assert [(r.rbar,r.rlar) for r in state.regions]==[(0x20000000+i*32+5,0x20000000+i*32+1) for i in range(8)]
        assert engine.mpu(1)==initial
        engine.reset()
        assert engine.mpu(0)==engine.mpu(1)==initial
    with Engine() as engine:
        assert not engine.mpu().available and not engine.mpu().regions
    with Engine(board='pico2') as engine:
        with pytest.raises(ValueError,match='MPU core'):engine.mpu(2)


@pytest.mark.parametrize('ap',[0,1,2,3])
@pytest.mark.parametrize('offset',[0,28,32])
def test_access_permissions_and_32_byte_inclusive_limits(tmp_path,ap,offset):
    elf=image(tmp_path,f'''
 R(0x20080000+{offset})=0x11;R(0xe000ed24)=1u<<16;
 R(0xe000edc0)=0xff;region(7,0x20080001|({ap}u<<1),0x20080001);
 R(0xe000ed94)=5;R(0x20081030)=R(0x20080000+{offset});
 R(0x20080000+{offset})=0x22;
''')
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,0x20081030)==0x11 and u32(engine,0x20080000+offset)==0x22
        denied=ap>=2 and offset<32
        assert engine.mpu().cfsr==(0x82 if denied else 0)
        assert engine.mpu().mmfar==(0x20080000+offset if denied else 0)


@pytest.mark.parametrize('kind',['disabled','overlap','disabled-overlap','empty'])
def test_disabled_regions_overlap_and_background_fallback(tmp_path,kind):
    body='R(0xe000ed24)=1u<<16;R(0xe000edc0)=0xff;region(0,0x20080001,0x20080001);'
    if 'overlap' in kind:body+=f'region(7,0x20080001,{0x20080000 if kind=="disabled-overlap" else 0x20080001}u);'
    if kind=='empty':body+='region(0,0x20080101,0x20080001);'
    body+=f'R(0xe000ed94)={0 if kind=="disabled" else 5};R(0x20080000)=42;'
    with Engine(board='pico2') as engine:
        engine.load(image(tmp_path,body));assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,0x20080000)==42
        assert engine.mpu().cfsr==(0x82 if kind=='overlap' else 0)


NO_BACKGROUND='''R(0xe000edc0)=0xff;
 region(0,0x10000004,0x103fffe1);region(1,0x20081001,0x20081fe1);'''


def test_no_background_read_fault_and_debugger_read_bypass(tmp_path):
    elf=image(tmp_path,'R(0x20080000)=0x12345678;R(0xe000ed24)=1u<<16;'+NO_BACKGROUND+
              'R(0xe000ed94)=1;R(0x20081020)=R(0x20080000);')
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        assert engine.mpu().mmfar==0x20080000 and engine.mpu().cfsr==0x82
        assert u32(engine,0x20081020)==0x12345678
        assert u32(engine,0x20080000)==0x12345678


@pytest.mark.parametrize('first',['nop','sev','it eq','bkpt #0'])
def test_execute_never_is_checked_before_native_and_manual_instructions(tmp_path,first):
    prefix=PREFIX+'void ram_entry(void);'
    body='''R(0xe000ed24)=1u<<16;R(0xe000edc0)=0xff;
 region(7,((u32)ram_entry&~31u)|1,((u32)ram_entry&~31u)|1);
 R(0xe000ed94)=5;ram_entry();__asm volatile("bkpt #0");for(;;){}'''
    asm='''.section .ramtext,"ax",%progbits
.balign 32
.global ram_entry
.type ram_entry,%function
.thumb_func
ram_entry:
 FIRST
 movs r0,#42
 bx lr
.text
'''.replace('FIRST',first)
    # IT EQ needs its following instruction marked conditional.
    if first=='it eq':asm=asm.replace(' movs r0,#42',' moveq r0,#42')
    handlers=HANDLERS.replace(' ldr r1,=0xe000ed94',' mrs r2,msp\n ldr r1,[r2,#24]\n str r1,[r0,#24]\n ldr r1,=0xe000ed94')
    elf=compile_fixture(tmp_path,prefix+'void reset_handler(void){'+body+'}',asm+handlers)
    from rp2040_sim.symbols import Symbols
    entry=Symbols(elf.read_bytes()).names['ram_entry']&~1
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,0x20081000)==4
        assert engine.mpu().cfsr==1 and engine.mpu().mmfar==0
        assert u32(engine,0x20081018)==entry


@pytest.mark.parametrize('masked',['disabled','primask','basepri'])
def test_memmanage_escalation_respects_enable_and_masks(tmp_path,masked):
    setup='R(0xe000ed24)=1u<<16;'
    if masked=='disabled':setup=''
    if masked=='primask':setup+='__asm volatile("cpsid i");'
    if masked=='basepri':setup+='R(0xe000ed18)=0x80;__asm volatile("msr basepri,%0"::"r"(0x40));'
    elf=image(tmp_path,setup+'R(0xe000edc0)=0xff;region(7,0x20080005,0x20080001);R(0xe000ed94)=5;R(0x20080000)=42;')
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,0x20081000)==3 and engine.mpu().hfsr&(1<<30)


@pytest.mark.parametrize('enabled',[False,True])
def test_hardfault_negative_priority_bypass_and_hfnmiena(tmp_path,enabled):
    special=HANDLERS.replace(' ldr r1,=0xe000ed94',' ldr r2,=0x20080000\n movs r1,#0x55\n str r1,[r2]\n ldr r1,=0xe000ed94')
    elf=image(tmp_path,f'R(0x20080000)=0x11;R(0xe000edc0)=0xff;region(7,0x20080005,0x20080001);R(0xe000ed94)={7 if enabled else 5};R(0x20080000)=0x22;',special)
    with Engine(board='pico2') as engine:
        engine.load(elf)
        if enabled:
            with pytest.raises(SimulationError,match='escalation lockup'):finish(engine)
            assert u32(engine,0x20080000)==0x11
        else:
            assert finish(engine)==Stop.BREAKPOINT
            assert u32(engine,0x20080000)==0x22 and u32(engine,0x20081000)==3


def test_faultmask_bypass_reenables_protection_when_mask_clears(tmp_path):
    elf=image(tmp_path,'''R(0xe000ed24)=1u<<16;R(0xe000edc0)=0xff;
 region(7,0x20080005,0x20080001);R(0xe000ed94)=5;
 __asm volatile("msr faultmask,%0"::"r"(1));R(0x20080000)=0x55;
 __asm volatile("msr faultmask,%0"::"r"(0));R(0x20081030)=R(0x20080000);
 R(0x20080000)=0x66;''')
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,0x20081030)==0x55 and engine.mpu().cfsr==0x82


def test_live_reconfiguration_flushes_permissions_and_fault_w1c(tmp_path):
    handlers=HANDLERS.replace(' ldr r1,=0xe000ed94',' ldr r2,=0x20080000\n ldr r1,[r2]\n str r1,[r0,#20]\n ldr r1,=0xe000ed94')
    elf=image(tmp_path,'''R(0xe000ed24)=1u<<16;R(0xe000edc0)=0xff;
 region(7,0x20080001,0x20080001);R(0xe000ed94)=5;R(0x20080000)=1;
 R(0xe000ed9c)=0x20080005;R(0x20080000)=2;
 R(0xe000ed9c)=0x20080001;R(0xe000ed94)=5;R(0x20080000)=3;
 R(0xe000ed28)=0x80;R(0x20081024)=R(0xe000ed28);
 R(0xe000ed28)=2;R(0xe000ed34)=0x1234;''',handlers)
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,0x20081014)==1 and u32(engine,0x20080000)==3
        assert u32(engine,0x20081024)==2
        assert engine.mpu().cfsr==0 and engine.mpu().mmfar==0x1234 and engine.mpu().enabled


def test_denied_uart_write_has_no_early_mmio_side_effect(tmp_path):
    handlers=HANDLERS.replace(' bx lr',' ldr r1,=0x40070000\n movs r2,#66\n str r2,[r1]\n bx lr')
    elf=image(tmp_path,'''R(0x40070030)=0x101;R(0xe000ed24)=1u<<16;
 R(0xe000edc0)=0xff;region(7,0x40070005,0x40070001);
 R(0xe000ed94)=5;R(0x40070000)=65;''',handlers)
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        assert bytes(e.value for e in engine.events() if e.kind==2)==b'BA'
        assert engine.mpu().mmfar==0x40070000


def test_denied_spinlock_read_does_not_claim_lock(tmp_path):
    handlers=HANDLERS.replace(' bx lr',' ldr r1,=0xd000005c\n ldr r1,[r1]\n str r1,[r0,#20]\n bx lr')
    elf=image(tmp_path,'R(0xe000ed24)=1u<<16;'+NO_BACKGROUND+'R(0xe000ed94)=1;R(0x20081020)=R(0xd0000100);',handlers)
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        assert engine.mpu().mmfar==0xd0000100
        assert u32(engine,0x20081014)==0 and u32(engine,0x20081020)==1
        assert engine.cores().spinlocks==1


@pytest.mark.parametrize('body,match',[
 ('R(0xe000ed94)=2;', 'MPU_CTRL'),('R(0xe000ed94)=8;','MPU_CTRL'),
 ('R(0xe000ed9c)=8;','shareability'),('R(0xe000ed0c)=0x05fa0100;','AIRCR'),
 ('R(0xe000eD24)=1u<<20;','security'),
])
def test_reserved_and_unimplemented_security_configurations_are_explicit(tmp_path,body,match):
    with Engine(board='pico2') as engine:
        engine.load(image(tmp_path,body))
        with pytest.raises(SimulationError,match=match):finish(engine)

LAUNCH=r'''
void core1(void);
static void push(u32 word){while(!(R(0xd0000050)&2)){}R(0xd0000054)=word;__asm volatile("sev");}
static u32 pop(void){while(!(R(0xd0000050)&1))__asm volatile("wfe");return R(0xd0000058);}
static void launch(void){const u32 cmd[6]={0,0,1,0x10000000,0x20080000,(u32)core1};
 for(unsigned i=0;i<6;i++){push(cmd[i]);(void)pop();}}
'''


@pytest.mark.parametrize('budget',[1,7,4096])
def test_two_cores_keep_distinct_mpu_regions_and_fault_state(tmp_path,budget):
    elf=compile_fixture(tmp_path,PREFIX+LAUNCH+r'''
void core1(void){R(0xe000ed24)=1u<<16;R(0xe000edc0)=0x44;
 region(7,0x20080005,0x20080001);R(0xe000ed94)=5;
 R(0x20080000)=0x22;R(0xe000ed94)=5;push(1);for(;;)__asm volatile("wfe");}
void reset_handler(void){R(0xe000edc0)=0xff;
 region(3,0x20080001,0x20080001);R(0xe000ed94)=5;
 launch();(void)pop();R(0x20080000)=0x55;__asm volatile("bkpt #0");for(;;){}}
''',HANDLERS)
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine,budget)==Stop.BREAKPOINT
        c0,c1=engine.mpu(0),engine.mpu(1)
        assert c0.enabled and c1.enabled and (c0.rnr,c1.rnr)==(3,7)
        assert (c0.mair,c1.mair)==((0xff,0),(0x44,0))
        assert c0.cfsr==0 and c1.cfsr==0x82 and c1.mmfar==0x20080000
        assert not c0.regions[3].read_only and c1.regions[7].read_only
        assert u32(engine,0x20080000)==0x55
        assert engine.cores().core[1].mpu==c1


def test_core1_reset_clears_only_its_mpu(tmp_path):
    elf=compile_fixture(tmp_path,PREFIX+LAUNCH+r'''
void core1(void){R(0xe000edc0)=0x44;region(7,0x20080005,0x20080001);
 R(0xe000ed94)=5;push(1);for(;;)__asm volatile("wfe");}
void reset_handler(void){R(0xe000edc0)=0xff;region(3,0x20080001,0x20080001);
 R(0xe000ed94)=5;launch();(void)pop();R(0x40018004)=1u<<24;
 __asm volatile("nop;bkpt #0");for(;;){}}
''',HANDLERS)
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        assert engine.mpu(0).enabled and engine.mpu(0).regions[3].enabled
        assert not engine.mpu(1).enabled and engine.mpu(1).mair==(0,0)
        assert all(not r.rbar and not r.rlar for r in engine.mpu(1).regions)


def test_dma_can_write_cpu_protected_sram_and_debugger_can_read_it(tmp_path):
    handlers=HANDLERS.replace(' ldr r1,=0xe000ed94',' ldr r2,=0x20080000\n ldr r1,[r2]\n str r1,[r0,#20]\n ldr r1,=0xe000ed94')
    elf=image(tmp_path,'''R(0xe000ed24)=1u<<16;R(0xe000edc0)=0xff;
 R(0x20080200)=0xcafe;region(7,0x20080005,0x20080001);R(0xe000ed94)=5;
 R(0x500003c0)=0x20080200;R(0x500003c4)=0x20080000;R(0x500003c8)=1;
 R(0x500003d0)=1|(2u<<2)|(15u<<13)|(63u<<17);R(0x50000450)=32768;
 while(R(0x500003cc)&(1u<<26)){}R(0x20080000)=0x55;''',handlers)
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,0x20081014)==0xcafe and u32(engine,0x20080000)==0x55
        assert engine.mpu().cfsr==0x82 and engine.dma().intr==32768


@pytest.mark.parametrize('operation',['stack','unstack'])
def test_derived_stack_permission_faults_stop_with_precise_status(tmp_path,operation):
    if operation=='stack':
        # RO region covers the active exception frame but not main's own stack.
        # Assembly keeps SP fixed so the fault is specifically exception entry.
        source=PREFIX+'void reset_handler(void);'
        asm='''
.global reset_handler
.type reset_handler,%function
.thumb_func
reset_handler:
 ldr r0,=0xe000ed24
 ldr r1,=0x10000
 str r1,[r0]
 ldr r0,=0xe000ed98
 movs r1,#7
 str r1,[r0]
 ldr r1,=0x20081fe5
 str r1,[r0,#4]
 ldr r1,=0x20081fe1
 str r1,[r0,#8]
 ldr r0,=0xe000ed94
 movs r1,#5
 str r1,[r0]
 udf #0
 b .
'''
        # UDF goes to HardFault with MPU bypass, so enable UsageFault to use
        # its normal positive-priority stack protection instead.
        asm=asm.replace('=0x10000','=0x40000')
        elf=compile_fixture(tmp_path,source,asm+HANDLERS)
        match='MSTKERR';flag=1<<4
    else:
        # Change to read-no-access background at the end of the handler: code
        # remains mapped, PPB is exempt, but the active stack is no longer mapped.
        handler=HANDLERS.replace(' movs r2,#0\n str r2,[r1]\n bx lr', ''' movs r2,#0
 str r2,[r1]
 ldr r0,=0xe000ed98
 movs r2,#0
 str r2,[r0]
 ldr r2,=0x10000004
 str r2,[r0,#4]
 ldr r2,=0x103fffe1
 str r2,[r0,#8]
 movs r2,#7
 str r2,[r0]
 movs r2,#0
 str r2,[r0,#8]
 movs r2,#1
 str r2,[r1]
 bx lr''')
        elf=image(tmp_path,'R(0xe000ed24)=1u<<16;R(0xe000edc0)=0xff;region(7,0x20080005,0x20080001);R(0xe000ed94)=5;R(0x20080000)=42;',handler)
        match='MUNSTKERR';flag=1<<3
    with Engine(board='pico2') as engine:
        engine.load(elf)
        with pytest.raises(SimulationError,match=match):finish(engine)
        assert engine.mpu().cfsr&flag

from test_rp2350_sdk import sdk, object_address


@pytest.mark.parametrize('startup',['direct','sdk'])
def test_bundled_mpu_demo_reports_original_word_and_recovers(tmp_path,sdk,startup):
    from rp2040_sim.build import SdkFirmwareBuild,ROOT,build
    from rp2040_sim.targets import get_target,starter_linker
    source=tmp_path/'main.c';elf=tmp_path/'mpu.elf'
    source.write_text((ROOT/'firmware/rp2350_phase7/mpu.c').read_text())
    if startup=='sdk':SdkFirmwareBuild(source,elf,target='pico2',options={'sdk_path':str(sdk)}).finish()
    else:
        linker=tmp_path/'direct.ld';linker.write_text(starter_linker('pico2'))
        build(source,elf,linker,target=get_target('pico2'))
    snapshots=[]
    for budget in (7,4096):
        with Engine(board='pico2',clock_hz=150_000_000) as engine:
            engine.load(elf,startup=startup);assert finish(engine,budget)==Stop.BREAKPOINT
            for name,value in (('fault_exception',4),('fault_cfsr',0x82),('before_store',0x11223344),('after_store',0xaabbccdd)):
                assert u32(engine,object_address(elf,name))==value
            address=object_address(elf,'protected_words')
            assert u32(engine,object_address(elf,'fault_address'))==address
            state=engine.mpu();assert state.enabled and state.regions[7].read_only and state.regions[7].base==address
            assert engine.snapshot().gpio_out&(1<<25)
            events=engine.events();text=bytes(e.value for e in events if e.kind==2)
            assert (b'CFSR=00000082 before=11223344 after=aabbccdd' in text) if startup=='sdk' else text==b'MPU MemManage recovered\n'
            snapshots.append((engine.snapshot(),engine.cores(),events))
    assert snapshots[0]==snapshots[1]


def test_sdk_rom_shortcut_buffer_write_obeys_mpu(sdk,tmp_path):
    from rp2040_sim.build import SdkFirmwareBuild
    source=tmp_path/'sysinfo.c';elf=tmp_path/'sysinfo.elf'
    source.write_text(r'''
#include "pico/stdlib.h"
#include "pico/bootrom.h"
#include "hardware/exception.h"
#define R(a) (*(volatile unsigned *)(a))
uint32_t buffer[8] __attribute__((aligned(32)));
volatile unsigned fault_pc, original, faults, result, exclusive_status;
__attribute__((used,noinline)) void recover(unsigned *frame) {
 fault_pc=frame[6];original=buffer[0];faults++;R(0xe000ed94)=0;
}
__attribute__((naked)) void handler(void){__asm volatile("mrs r0,msp; b recover");}
int main(void){
 exception_set_exclusive_handler(MEMMANAGE_EXCEPTION,handler);R(0xe000ed24)=1u<<16;
 buffer[0]=0x1234;R(0xe000edc0)=0xff;R(0xe000ed98)=7;
 R(0xe000ed9c)=(unsigned)buffer|5;R(0xe000eda0)=(unsigned)buffer|1;
 R(0xe000ed94)=5;result=rom_get_sys_info(buffer,5,SYS_INFO_BOOT_INFO);
 buffer[0]=0x40;unsigned ignored,status;
 __asm volatile("ldrex %0,[%1]":"=r"(ignored):"r"(buffer):"memory");
 (void)rom_get_sys_info(buffer,5,SYS_INFO_BOOT_INFO);
 __asm volatile("strex %0,%1,[%2]":"=&r"(status):"r"(0x99),"r"(buffer):"memory");
 exclusive_status=status;
 __breakpoint();for(;;)__wfi();}
''')
    SdkFirmwareBuild(source,elf,target='pico2',options={'sdk_path':str(sdk)}).finish()
    with Engine(board='pico2',clock_hz=150_000_000) as engine:
        engine.load(elf,startup='sdk');assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,object_address(elf,'faults'))==1
        assert u32(engine,object_address(elf,'original'))==0x1234
        assert u32(engine,object_address(elf,'fault_pc'))==0x400
        assert u32(engine,object_address(elf,'result'))==5
        assert u32(engine,object_address(elf,'exclusive_status'))==1
        assert u32(engine,object_address(elf,'buffer'))==0x40
        assert engine.mpu().mmfar==object_address(elf,'buffer')


def test_watchdog_restart_clears_mpu_regions_and_fault_state(tmp_path):
    elf=image(tmp_path,'''if(!R(0x400d800c)){
 R(0x400d800c)=1;R(0xe000edc0)=0xff;region(7,0x20080005,0x20080001);
 R(0xe000ed94)=5;R(0x40018008)=0x1fffff3;R(0x400d8000)=0x80000000;
 for(;;)__asm volatile("wfi");}
 R(0x20081020)=R(0xe000ed94);R(0xe000ed98)=7;R(0x20081024)=R(0xe000ed9c);''')
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        assert engine.peek(0x20081020,8)==bytes(8)
        assert engine.mpu().mair==(0,0) and engine.mpu().cfsr==0
        assert not engine.mpu().enabled and not engine.mpu(1).enabled


def test_memmanage_recovery_preserves_eager_fp_context(tmp_path):
    elf=image(tmp_path,'''R(0xe000ed88)=0xf00000;
 __asm volatile("vmov.f32 s0,#1.0;vmov.f32 s1,#2.0;vadd.f32 s2,s0,s1");
 R(0xe000ed24)=1u<<16;R(0xe000edc0)=0xff;
 region(7,0x20080005,0x20080001);R(0xe000ed94)=5;R(0x20080000)=42;''')
    with Engine(board='pico2') as engine:
        engine.load(elf);assert finish(engine)==Stop.BREAKPOINT
        state=engine.cores().core[0]
        assert state.control&4 and state.fp_registers[2]==0x40400000
        assert state.mpu.cfsr==0x82 and u32(engine,0x20080000)==42
