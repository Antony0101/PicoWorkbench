"""Compiler-built Secure Thread privilege, SVC and MPU/PPB fault oracles."""
import pytest

from rp2040_sim.engine import Engine, SimulationError, Stop
from test_rp2350_cpu import compile_fixture, u32
from test_rp2350_mpu import finish, LAUNCH

PREFIX = r'''
void svc_handler(void);void recover(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[3]=(u32)recover,
 [4]=(u32)recover,[5]=(u32)recover,[6]=(u32)recover,[11]=(u32)svc_handler};
static void region(u32 n,u32 base,u32 limit){R(0xe000ed98)=n;R(0xe000ed9c)=base;R(0xe000eda0)=limit;}
static void user_mpu(void){
 R(0xe000edc0)=0xff;
 region(0,0x10000006,0x103fffe1); /* user RO executable */
 region(1,0x20000003,0x20081fe1); /* user RW XN */
 R(0xe000ed94)=5;
}
'''
# Handlers record fault/privilege state and promote Thread mode, retrying the
# denied instruction. No MPU disable is needed: privileged access can succeed.
HANDLERS = r'''
.global recover
.type recover,%function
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
 ldr r1,[r2,#16]
 str r1,[r0,#12]
 ldr r2,=0x20080000
 ldr r1,[r2]
 str r1,[r0,#16]
 mrs r1,control
 bic r1,r1,#1
 msr control,r1
 bx lr
.global svc_handler
.type svc_handler,%function
.thumb_func
svc_handler:
 ldr r0,=0x20081040
 mrs r1,ipsr
 str r1,[r0]
 mrs r1,control
 str r1,[r0,#4]
 movs r1,#0
 msr control,r1
 bx lr
'''


def image(tmp_path, body, handlers=HANDLERS):
    return compile_fixture(tmp_path, PREFIX + 'void reset_handler(void){' + body +
                           '__asm volatile("bkpt #0");for(;;){}}', handlers)


@pytest.mark.parametrize('use_psp', [False, True])
@pytest.mark.parametrize('budget', [1, 7, 4096])
def test_user_thread_svc_runs_privileged_and_can_promote_thread(tmp_path, use_psp, budget):
    # Assembly keeps the main stack balanced when selecting a separate PSP.
    source=PREFIX+'void reset_handler(void);'
    asm=r'''
.global reset_handler
.type reset_handler,%function
.thumb_func
reset_handler:
 ldr r0,=0x20080000
 msr psp,r0
 movs r0,#CONTROL
 msr control,r0
 isb
 mrs r0,control
 ldr r1,=0x20081020
 str r0,[r1]
 bkpt #0
 svc #42
 mrs r0,control
 ldr r1,=0x20081024
 str r0,[r1]
 bkpt #0
 b .
'''.replace('CONTROL', str(3 if use_psp else 1))
    with Engine(board='pico2') as engine:
        engine.load(compile_fixture(tmp_path,source,asm+HANDLERS))
        assert finish(engine,budget)==Stop.BREAKPOINT
        before=engine.cores().core[0]
        assert before.control==(3 if use_psp else 1)
        assert before.msp==0x20082000 and before.psp==0x20080000
        assert before.registers[13]==(before.psp if use_psp else before.msp)
        assert finish(engine,budget)==Stop.BREAKPOINT
        assert u32(engine,0x20081040)==11
        assert u32(engine,0x20081044)==1 # Handler mode, MSP, Thread nPRIV retained
        assert u32(engine,0x20081024)==(2 if use_psp else 0)
        state=engine.cores().core[0]
        assert not state.control&1 and state.msp==before.msp and state.psp==before.psp


@pytest.mark.parametrize('ap', [0,1,2,3])
@pytest.mark.parametrize('write', [False,True])
def test_unprivileged_mpu_ap_read_and_write_permissions(tmp_path,ap,write):
    # Split broad SRAM mapping to leave a 32-byte test region without overlap.
    setup=f'''R(0x20080000)=0x11;R(0xe000ed24)=1u<<16;
 R(0xe000edc0)=0xff;region(0,0x10000006,0x103fffe1);
 region(1,0x20081003,0x20081fe1);
 region(7,0x20080001|({ap}u<<1),0x20080001);
 R(0xe000ed94)=5;__asm volatile("msr control,%0;isb"::"r"(1):"memory");'''
    operation='R(0x20080000)=0x22;' if write else 'R(0x20081030)=R(0x20080000);'
    with Engine(board='pico2') as engine:
        if ap>=2 and write:
            # Both RO encodings also deny a privileged retry.
            handler=HANDLERS.replace(' mrs r1,control', ' ldr r2,=0xe000ed94\n movs r1,#0\n str r1,[r2]\n mrs r1,control',1)
        else:handler=HANDLERS
        engine.load(image(tmp_path,setup+operation,handler))
        assert finish(engine)==Stop.BREAKPOINT
        denied=not(ap&1) or (write and ap==3)
        assert engine.mpu().cfsr==(0x82 if denied else 0)
        assert engine.mpu().mmfar==(0x20080000 if denied else 0)
        assert u32(engine,0x20080000)==(0x22 if write else 0x11)
        if denied:assert u32(engine,0x20081010)==0x11
        assert bool(engine.cores().core[0].control&1)==(not denied)


@pytest.mark.parametrize('address,write', [(0xe000ed00,False),(0xe000ed94,True),
    (0xe000e100,True),(0xe000e010,False),(0xe000ed38,True),(0xe000ef00,True)])
@pytest.mark.parametrize('enabled', [False,True])
def test_unprivileged_ppb_busfault_has_precise_address_and_no_early_effect(tmp_path,address,write,enabled):
    setup=f'R(0xe000ed24)={1<<17 if enabled else 0};__asm volatile("msr control,%0;isb"::"r"(1):"memory");'
    operation=f'R({address}u)={1 if address==0xe000e100 else 0};' if write else f'R(0x20081030)=R({address}u);'
    handler=HANDLERS.replace(' ldr r2,=0x20080000', ''' ldr r2,=0xe000e100
 ldr r1,[r2]
 str r1,[r0,#24]
 ldr r2,=0xe000ed24
 ldr r1,[r2]
 str r1,[r0,#28]
 ldr r2,=0x20080000''')
    with Engine(board='pico2') as engine:
        engine.load(image(tmp_path,setup+operation,handler));assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,0x20081000)==(5 if enabled else 3)
        assert u32(engine,0x20081004)==0x8200 and u32(engine,0x2008100c)==address
        assert bool(u32(engine,0x20081008)&(1<<30))==(not enabled)
        assert bool(u32(engine,0x2008101c)&2)==enabled
        if address==0xe000ed00:assert u32(engine,0x20081030)==0x411fd210
        state=engine.faults();assert state.cfsr==0x8200
        assert state.bfar==(0 if address==0xe000ed38 else address)
        assert state.mmfar==0 and engine.cores().core[0].faults==state
        assert u32(engine,0x20081018)==0
        if address==0xe000e100:assert engine.cores().core[0].nvic_enable==1


def test_guest_special_register_reads_and_writes_obey_privilege(tmp_path):
    operations=''
    registers=['msp','psp','msplim','psplim','primask','basepri','faultmask']
    for i,name in enumerate(registers):
        operations+=f'__asm volatile("msr {name},%0"::"r"(0x20070000):"memory");'
        operations+=f'{{u32 v;__asm volatile("mrs %0,{name}":"=r"(v));R({0x20081080+4*i}u)=v;}}'
    operations+='__asm volatile("cpsid if;msr control,%0;isb"::"r"(0):"memory");'
    with Engine(board='pico2') as engine:
        engine.load(image(tmp_path,'__asm volatile("msr control,%0;isb"::"r"(1):"memory");'+operations))
        assert finish(engine)==Stop.BREAKPOINT
        assert engine.peek(0x20081080,4*len(registers))==bytes(4*len(registers))
        state=engine.cores().core[0]
        assert state.control==1 and state.msp>0x20081f00
        assert state.primask==state.basepri==state.faultmask==state.msplim==state.psplim==0


def test_privdefena_never_supplies_a_user_background_mapping(tmp_path):
    setup='''R(0xe000ed24)=1u<<16;R(0xe000edc0)=0xff;
 region(0,0x10000006,0x103fffe1);region(1,0x20081003,0x20081fe1);
 R(0xe000ed94)=5;__asm volatile("msr control,%0;isb"::"r"(1):"memory");'''
    with Engine(board='pico2') as engine:
        engine.load(image(tmp_path,setup+'R(0x20080000)=42;'));assert finish(engine)==Stop.BREAKPOINT
        assert engine.mpu().cfsr==0x82 and engine.mpu().enabled
        assert u32(engine,0x20080000)==42


@pytest.mark.parametrize('cp,permission',[(0,1),(0,3),(4,1),(4,3),(7,1),(7,3),(10,1),(10,3)])
def test_coprocessor_permissions_distinguish_user_and_privileged_access(tmp_path,cp,permission):
    instructions={0:'mrc p0,#0,r0,c0,c0,#0',4:'mrc p4,#0,r0,c0,c0,#0',
                  7:'mrc p7,#1,r0,c0,c0,#0',10:'vmov.f32 s0,#1.0'}
    # Use the RCP salt-status read, which is valid before salt initialization.
    if cp==7:instructions[7]='mrc2 p7,#1,r0,c0,c0,#0'
    cpacr=(permission<<(cp*2)) if cp!=10 else (permission<<20)|(permission<<22)
    body=f'R(0xe000ed88)={cpacr}u;R(0xe000ed24)=1u<<18;__asm volatile("msr control,%0;isb"::"r"(1):"memory");'
    body+=f'__asm volatile("{instructions[cp]}":::"r0");'
    with Engine(board='pico2') as engine:
        engine.load(image(tmp_path,body));assert finish(engine)==Stop.BREAKPOINT
        assert engine.mpu().cfsr==((1<<19) if permission==1 else 0)
        assert bool(engine.cores().core[0].control&1)==(permission==3)


@pytest.mark.parametrize('budget',[1,7,4096])
def test_privilege_and_fault_state_remain_local_to_each_core(tmp_path,budget):
    source=PREFIX+LAUNCH+r'''
void core1(void){__asm volatile("msr control,%0;isb"::"r"(1):"memory");
 R(0x20081080)=1;for(;;)__asm volatile("wfe");}
void reset_handler(void){launch();while(!R(0x20081080)){}
 R(0xe000ed38)=0x1234;__asm volatile("bkpt #0");for(;;){}}
'''
    with Engine(board='pico2') as engine:
        engine.load(compile_fixture(tmp_path,source,HANDLERS));assert finish(engine,budget)==Stop.BREAKPOINT
        c0,c1=engine.cores().core
        assert c0.control==0 and c1.control==1
        assert c0.faults.bfar==0x1234 and c1.faults.bfar==0
        assert c1.msp==0x20080000 and c1.sleeping==2
        engine.reset();assert all(not c.control and c.faults.bfar==0 for c in engine.cores().core)


@pytest.mark.parametrize('mask,value', [('primask',1),('basepri',0x80)])
def test_masked_svc_uses_real_masks_even_when_user_mrs_reads_zero(tmp_path,mask,value):
    body=f'''R(0xe000ed1c)=0x80000000;
 __asm volatile("msr {mask},%0;msr control,%1;isb"::"r"({value}),"r"(1):"memory");
 {{u32 v;__asm volatile("mrs %0,{mask}":"=r"(v));R(0x20081030)=v;}}
 __asm volatile("bkpt #0;svc #1":::"memory");'''
    with Engine(board='pico2') as engine:
        engine.load(image(tmp_path,body));assert finish(engine)==Stop.BREAKPOINT
        state=engine.cores().core[0]
        assert getattr(state,mask)==value and state.control==1
        assert u32(engine,0x20081030)==0
        assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,0x20081000)==3 and engine.faults().hfsr==1<<30


def test_return_to_user_checks_unstack_permissions_of_destination(tmp_path):
    # Handler changes the user stack region to privileged-only before return.
    handler=HANDLERS.replace(' movs r1,#0\n msr control,r1', '''
 ldr r1,=0xe000ed98
 movs r2,#1
 str r2,[r1]
 ldr r2,=0x20081001
 str r2,[r1,#4]
 bx lr
 movs r1,#0
 msr control,r1''')
    body='''R(0xe000edc0)=0xff;region(0,0x10000006,0x103fffe1);
 region(1,0x20081003,0x20081fe1);R(0xe000ed94)=5;
 __asm volatile("msr control,%0;isb;svc #0"::"r"(1):"memory");'''
    with Engine(board='pico2') as engine:
        engine.load(image(tmp_path,body,handler))
        with pytest.raises(SimulationError,match='MUNSTKERR'):finish(engine)
        assert engine.faults().cfsr&8


@pytest.mark.parametrize('use_psp',[False,True])
def test_irq_while_user_uses_privileged_handler_and_restores_thread_stack(tmp_path,use_psp):
    source=PREFIX.replace('[11]=(u32)svc_handler','[11]=(u32)svc_handler,[15]=(u32)svc_handler')
    asm=r'''
.global reset_handler
.type reset_handler,%function
.thumb_func
reset_handler:
 ldr r0,=0xe000e014
 movs r1,#80
 str r1,[r0]
 movs r1,#7
 str r1,[r0,#-4]
 ldr r0,=0x20080000
 msr psp,r0
 movs r0,#CONTROL
 msr control,r0
 isb
 bkpt #0
 b .
'''.replace('CONTROL',str(3 if use_psp else 1))
    # SysTick fires after the user-mode breakpoint. Its handler stays
    # privileged without changing Thread nPRIV and stops the timer.
    handler=HANDLERS.replace(' movs r1,#0\n msr control,r1',' ldr r1,=0xe000e010\n movs r2,#0\n str r2,[r1]')
    with Engine(board='pico2') as engine:
        engine.load(compile_fixture(tmp_path,source,asm+handler))
        assert finish(engine)==Stop.BREAKPOINT
        before=engine.cores().core[0]
        for _ in range(200):engine.step()
        after=engine.cores().core[0]
        assert u32(engine,0x20081040)==15 and u32(engine,0x20081044)==1
        assert after.control==(3 if use_psp else 1)
        assert after.psp==before.psp and after.msp==before.msp


@pytest.mark.parametrize('instruction',['ldrt r0,[r1]','strt r0,[r1]'])
def test_forced_user_memory_operations_in_privileged_thread(tmp_path,instruction):
    handler=HANDLERS.replace(' mrs r1,control',' ldr r2,=0xe000ed94\n movs r1,#0\n str r1,[r2]\n mrs r1,control',1)
    body=f'''R(0x20080000)=0x11;R(0xe000ed24)=1u<<16;
 R(0xe000edc0)=0xff;region(7,0x20080001,0x20080001);R(0xe000ed94)=5;
 __asm volatile("movs r0,#0x22;ldr r1,=0x20080000;{instruction}":::"r0","r1","memory");'''
    with Engine(board='pico2') as engine:
        engine.load(image(tmp_path,body,handler));assert finish(engine)==Stop.BREAKPOINT
        assert engine.mpu().cfsr==0x82 and engine.mpu().mmfar==0x20080000
        assert u32(engine,0x20081010)==0x11
        assert u32(engine,0x20080000)==(0x22 if instruction.startswith('strt') else 0x11)


def test_fault_query_availability_and_indices():
    with Engine() as engine:assert not engine.faults().available
    with Engine(board='pico2') as engine:
        with pytest.raises(ValueError,match='Fault core'):engine.faults(2)


def test_nested_handler_privilege_change_survives_both_returns(tmp_path):
    source=PREFIX.replace('[11]=(u32)svc_handler','[11]=(u32)svc_handler,[49]=(u32)recover')
    source+='''void reset_handler(void){R(0xe000ed1c)=0x80000000;R(0xe000e104)=2;
 __asm volatile("msr control,%0;isb;svc #0"::"r"(1):"memory");
 __asm volatile("bkpt #0");for(;;){}}'''
    handler=HANDLERS.replace(' movs r1,#0\n msr control,r1', '''
 ldr r1,=0xe000e204
 movs r2,#2
 str r2,[r1]
 nop''')
    with Engine(board='pico2') as engine:
        engine.load(compile_fixture(tmp_path,source,handler));assert finish(engine)==Stop.BREAKPOINT
        assert u32(engine,0x20081000)==49 and u32(engine,0x20081040)==11
        assert engine.cores().core[0].control==0 and not engine.faults().cfsr


from test_rp2350_sdk import sdk,object_address


@pytest.mark.parametrize('startup',['direct','sdk'])
def test_bundled_user_mpu_svc_example_has_independent_oracle(tmp_path,sdk,startup):
    from rp2040_sim.build import SdkFirmwareBuild,ROOT,build
    from rp2040_sim.targets import get_target,starter_linker
    source=tmp_path/'main.c';source.write_text((ROOT/'firmware/rp2350_phase7/unprivileged.c').read_text())
    elf=tmp_path/'user.elf'
    if startup=='sdk':SdkFirmwareBuild(source,elf,target='pico2',options={'sdk_path':str(sdk)}).finish()
    else:
        linker=tmp_path/'direct.ld';linker.write_text(starter_linker('pico2'))
        build(source,elf,linker,target=get_target('pico2'))
    observations=[]
    for budget in (7,4096):
        with Engine(board='pico2',clock_hz=150_000_000) as engine:
            engine.load(elf,startup=startup);assert finish(engine,budget)==Stop.BREAKPOINT
            for name,value in [('service_calls',2),('service_exception',11),('user_control',1),
                               ('resumed_control',1),('fault_count',1),('fault_cfsr',0x82),
                               ('before_store',0x55667788),('after_store',0x55667788)]:
                assert u32(engine,object_address(elf,name))==value
            assert engine.mpu().mmfar==object_address(elf,'protected_words')
            assert engine.snapshot().gpio_out&(1<<25) and not engine.cores().core[0].control&1
            text=bytes(e.value for e in engine.events() if e.kind==2)
            assert (b'SVC=2 faults=1 CFSR=00000082 value=55667788' in text) if startup=='sdk' else text==b'Unprivileged MPU + SVC recovered\n'
            observations.append((engine.snapshot(),engine.cores(),engine.events()))
    assert observations[0]==observations[1]


def test_sdk_rom_shortcuts_reject_unprivileged_caller(sdk,tmp_path):
    from rp2040_sim.build import SdkFirmwareBuild
    source=tmp_path/'main.c';elf=tmp_path/'user-rom.elf'
    source.write_text(r'''
#include "pico/stdlib.h"
#include "pico/bootrom.h"
int main(void){__asm volatile("msr control,%0;isb"::"r"(1):"memory");
 rom_func_lookup(ROM_FUNC_GET_SYS_INFO);__breakpoint();for(;;){}}
''')
    SdkFirmwareBuild(source,elf,target='pico2',options={'sdk_path':str(sdk)}).finish()
    with Engine(board='pico2') as engine:
        engine.load(elf,startup='sdk')
        with pytest.raises(SimulationError,match='shortcuts require privileged'):finish(engine)
