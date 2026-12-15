"""Secure/Non-secure calls, SAU/IDAU attribution and banked exception oracles."""
import pytest
from rp2040_sim.engine import Engine,Stop,SimulationError
from test_rp2350_cpu import compile_fixture,u32
from test_rp2350_mpu import finish

PREFIX=r'''
void security_handler(void);void ns_entry(void);void ns_vectors(void);void gateway(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[3]=(u32)security_handler,[7]=(u32)security_handler};
static void region(u32 n,u32 base,u32 limit){R(0xe000edd8)=n;R(0xe000eddc)=base;R(0xe000ede0)=limit;}
static void setup(void){
 R(0xe000ed24)=1u<<19;
 region(0,0x20000000,0x20000fe1);
 region(1,0x20080000,0x20080fe1);
 region(2,(u32)gateway&~31u,((u32)gateway&~31u)|3);
 R(0xe000edd0)=1;
 R(0xe002ed08)=(u32)ns_vectors;
 __asm volatile("msr msp_ns,%0;msr psp_ns,%1"::"r"(0x20081000),"r"(0x20080800));
}
__attribute__((used,noinline)) void recover(u32 *frame){
 R(0x20080080)=R(0xe000ede4);R(0x20080084)=R(0xe000ede8);
 R(0x20080088)=frame[6];R(0x2008008c)=R(0x20081080);
 unsigned first=*(const unsigned short*)frame[6];
 frame[6]+=(first&0xf800)>=0xe800 ? 4 : 2;
}
'''
HANDLER=r'''
.text
.global security_handler
.type security_handler,%function
.thumb_func
security_handler:
 tst lr,#64
 bne 1f
 tst lr,#4
 ite eq
 mrseq r0,msp_ns
 mrsne r0,psp_ns
 b recover
1:
 mrs r0,msp
 b recover
.balign 32
.global gateway
.type gateway,%function
.thumb_func
gateway:
 sg
 ldr r1,=0x20081080
 ldr r0,[r1]
 adds r0,#1
 str r0,[r1]
 bxns lr
'''
NS=r'''
.section .ramtext,"ax",%progbits
.balign 512
.global ns_vectors
ns_vectors:
 .word 0x20081000,ns_entry
 .space 0x200-(.-ns_vectors)
.global ns_entry
.type ns_entry,%function
.thumb_func
ns_entry:
 ACTION
 bx lr
.text
'''


def image(tmp_path,action,body='',extra=''):
    source=PREFIX+'''void reset_handler(void){setup();R(0x20081080)=0x11223344;
 BODY
 __asm volatile("mov r0,%0;blxns r0"::"r"((u32)ns_entry&~1u):"r0","r1","r2","r3","r12","lr","cc","memory");
 __asm volatile("bkpt #0");for(;;){}}'''.replace('BODY',body)
    return compile_fixture(tmp_path,source,HANDLER+NS.replace('ACTION',action)+extra)


@pytest.mark.parametrize('budget',[1,7,4096])
def test_blxns_and_function_return_preserve_separate_stacks(tmp_path,budget):
    action='''ldr r1,=0x20080000
 mrs r0,control
 str r0,[r1]
 mrs r0,msp
 str r0,[r1,#4]
 movs r0,#42
 str r0,[r1,#8]'''
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,action));assert finish(e,budget)==Stop.BREAKPOINT
        assert u32(e,0x20080000)==0 and u32(e,0x20080004)==0x20081000
        assert u32(e,0x20080008)==42
        c=e.cores().core[0];assert c.msp>0x20081f00 and not c.control
        assert u32(e,0xe002ed90)==0x800


def test_nonsecure_gateway_call_returns_to_nonsecure_then_secure_caller(tmp_path):
    action='''push {r4,lr}
 ldr r4,=gateway
 blx r4
 ldr r1,=0x20080000
 str r0,[r1]
 pop {r4,pc}'''
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,action));assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x20081080)==0x11223345 and u32(e,0x20080000)==0x11223345


@pytest.mark.parametrize('secure_psp',[False,True])
@pytest.mark.parametrize('ns_psp',[False,True])
def test_cross_domain_call_preserves_each_domains_selected_stack(tmp_path,secure_psp,ns_psp):
    body=''
    if ns_psp:body+='__asm volatile("movs r0,#2;msr control_ns,r0":::"r0","memory");'
    if secure_psp:body+='__asm volatile("mrs r0,msp;msr psp,r0;movs r0,#2;msr control,r0;isb":::"r0","memory");'
    action='''mrs r0,control
 ldr r1,=0x20080000
 str r0,[r1]
 mov r0,sp
 str r0,[r1,#4]'''
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,action,body));assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x20080000)==2*ns_psp
        assert u32(e,0x20080004)==(0x20080800 if ns_psp else 0x20081000)
        state=e.security()
        assert state.banks[0].control==2*ns_psp and state.banks[1].control==2*secure_psp
        assert (state.banks[1].psp if secure_psp else state.banks[1].msp)>0x20081f00


@pytest.mark.parametrize('write',[False,True])
def test_nonsecure_access_to_secure_sram_delivers_recoverable_securefault(tmp_path,write):
    action='''ldr r1,=0x20081080
 movs r0,#42
 OP
 ldr r1,=0x20080000
 movs r0,#1
 str r0,[r1]'''.replace('OP','str r0,[r1]' if write else 'ldr r0,[r1]')
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,action));assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x20080080)==0x48 and u32(e,0x20080084)==0x20081080
        assert u32(e,0x2008008c)==u32(e,0x20081080)==0x11223344
        assert u32(e,0x20080000)==1 and u32(e,0xe000ede4)==0x48


def test_sau_registers_and_nonsecure_aliases_are_banked(tmp_path):
    body='''R(0xe002edc0)=0x44;R(0xe002ed98)=7;R(0xe002ed9c)=0x20080003;R(0xe002eda0)=0x20080001;
 R(0xe002ed88)=0xc000;R(0xe002e010)=0;
 R(0xe000edc0)=0xff;R(0xe000ed98)=3;
 R(0x20080020)=R(0xe002edd4);R(0x20080024)=R(0xe000edd4);'''
    action='''ldr r1,=0xe000edc0
 ldr r0,[r1]
 ldr r1,=0x20080000
 str r0,[r1]'''
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,action,body));assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x20080000)==0x44
        assert u32(e,0x20080020)==0 and u32(e,0x20080024)==8
        assert e.mpu().rnr==3 and e.mpu().mair==(0xff,0)
        assert u32(e,0xe002ed98)==7 and u32(e,0xe002edc0)==0x44


@pytest.mark.parametrize('body,expected',[
    ('R(0xe000edd8)=15;',7),
    ('R(0xe000edd8)=7;R(0xe000eddc)=0x200001ff;',0x200001e0),
])
def test_sau_rnr_and_base_alignment(tmp_path,body,expected):
    source=PREFIX+'void reset_handler(void){'+body+'R(0x20080000)=R(ADDR);__asm volatile("bkpt #0");for(;;){}}'
    source=source.replace('ADDR','0xe000edd8' if expected==7 else '0xe000eddc')
    with Engine(board='pico2') as e:
        e.load(compile_fixture(tmp_path,source,HANDLER+NS.replace('ACTION','nop')))
        assert finish(e)==Stop.BREAKPOINT and u32(e,0x20080000)==expected


def test_sau_overlap_reverts_to_secure_and_reset_clears_both_banks(tmp_path):
    action='ldr r1,=0x20080000\n movs r0,#42\n str r0,[r1]'
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,action,'region(3,0x20080000,0x20080001);'))
        assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x20080000)==0 and e.security().sfsr==0x48
        assert e.security().sfar==0x20080000 and e.security().secure
        e.reset();state=e.security()
        assert state.secure and not state.sau_ctrl and not state.sfsr
        assert not state.banks[0].msp and not state.banks[0].mpu.ctrl
        assert state.banks[1].msp==0x20082000


@pytest.mark.parametrize('coprocessor',[False,True])
def test_nonsecure_gpio_mask_filters_reads_and_preserves_secure_outputs(tmp_path,coprocessor):
    action='''ldr r1,=0xd0000010
 movs r0,#0
 str r0,[r1]
 ldr r0,[r1]
 ldr r1,=0x20080000
 str r0,[r1]'''
    if coprocessor:
        action='''movs r0,#0
 mcr p0,#0,r0,c0,c0
 mrc p0,#0,r0,c0,c0
 ldr r1,=0x20080000
 str r0,[r1]'''
    body='''R(0x4006000c)=1u<<25;R(0xd0000010)=(1u<<24)|(1u<<25);
 R(0xe002ed88)=3;R(0xe000ed8c)=1;'''
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,action,body));assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x20080000)==0 and u32(e,0xd0000010)==1<<24
        assert u32(e,0xd0020010)==0


def test_nonsecure_sio_alias_has_separate_locks_doorbells_and_fifo(tmp_path):
    body='''R(0x20080030)=R(0xd0000100);R(0x20080034)=R(0xd0020100);
 R(0xd0020188)=4;R(0xd0020054)=0x87654321;'''
    action='''ldr r1,=0xd0000100
 ldr r0,[r1]
 ldr r1,=0x20080000
 str r0,[r1]
 ldr r1,=0xd0000188
 ldr r0,[r1]
 ldr r1,=0x20080004
 str r0,[r1]'''
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,action,body));assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x20080030)==u32(e,0x20080034)==1
        assert u32(e,0x20080000)==0 and u32(e,0x20080004)==4
        assert u32(e,0xd0000188)==0 and u32(e,0xd0020188)==4
        assert e.cores().core[0].irq_levels&(1<<28)
        # NS mailbox data must not be consumed by the Secure boot-launch shim.
        assert e.cores().boot_stage==0 and not e.cores().core[1].rx
        e.reset();assert u32(e,0xd002005c)==0 and u32(e,0xd0020188)==0


NS_BUS=r'''
.section .ramtext,"ax",%progbits
.global ns_bus
.thumb_func
ns_bus:
 ldr r1,=0xe000ed28
 ldr r0,[r1]
 ldr r1,=0x20080010
 str r0,[r1]
 ldr r1,=0xe000ed38
 ldr r0,[r1]
 ldr r1,=0x20080014
 str r0,[r1]
 mrs r0,msp
 ldr r1,[r0,#24]
 adds r1,#2
 str r1,[r0,#24]
 bx lr
.text
'''


@pytest.mark.parametrize('address',[0xe002ed08,0xd0020050])
def test_nonsecure_access_to_secure_alias_delivers_nonsecure_busfault(tmp_path,address):
    body='''extern void ns_bus(void);
 R((u32)ns_vectors+5*4)=(u32)ns_bus;R(0xe002ed24)=1u<<17;'''
    action=f'''ldr r1,={address:#x}
 ldr r0,[r1]
 ldr r1,=0x20080000
 movs r0,#42
 str r0,[r1]'''
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,action,body,NS_BUS));assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x20080000)==42
        assert u32(e,0x20080010)==0x8200 and u32(e,0x20080014)==address
        assert e.security().banks[0].faults.cfsr==0x8200 and not e.security().sfsr


@pytest.mark.parametrize('budget',[1,19,4096])
def test_nonsecure_irq_preempts_secure_thread_and_preserves_callee_registers(tmp_path,budget):
    extra=r'''
.section .ramtext,"ax",%progbits
.global ns_irq
.thumb_func
ns_irq:
 ldr r0,=0x20080010
 str lr,[r0]
 str r4,[r0,#4]
 movs r4,#99
 bx lr
.text
'''
    body='''extern void ns_irq(void);
 R((u32)ns_vectors+(16+20)*4)=(u32)ns_irq;
 R(0xe000e380)=1u<<20;R(0xe000e100)=1u<<20;
 __asm volatile("movs r4,#77;ldr r0,=0xe000e200;mov r1,%0;str r1,[r0];str r4,[%1]"::"r"(1u<<20),"r"(0x20080018):"r0","r1","r4","memory");'''
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,'nop',body,extra));assert finish(e,budget)==Stop.BREAKPOINT
        assert u32(e,0x20080014)==0 and u32(e,0x20080018)==77
        token=u32(e,0x20080010)
        assert token&64 and not token&1 and token&32
        assert e.security().itns==1<<20 and e.security().secure


def test_nonsecure_mpu_memmanage_is_banked_and_recovers(tmp_path):
    body='''extern void ns_bus(void);R((u32)ns_vectors+4*4)=(u32)ns_bus;
 R(0xe002ed24)=1u<<16;R(0xe002edc0)=0xff;R(0xe002ed98)=7;
 R(0xe002ed9c)=0x20080004;R(0xe002eda0)=0x20080001;R(0xe002ed94)=5;'''
    action='ldr r1,=0x20080000\n movs r0,#42\n str r0,[r1]'
    handler=NS_BUS.replace('0xe000ed38','0xe000ed34').replace('0x20080010','0x20080040').replace('0x20080014','0x20080044')
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,action,body,handler));assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x20080000)==0 and u32(e,0x20080040)==0x82
        assert u32(e,0x20080044)==0x20080000
        state=e.security();assert not state.banks[1].faults.cfsr and not state.sfsr
        assert state.banks[0].mpu.ctrl==5 and state.banks[0].faults.cfsr==0x82
        assert not e.security(1).sau_ctrl and not e.security(1).banks[0].mpu.ctrl


def test_nsacr_denies_nonsecure_coprocessor_before_side_effects(tmp_path):
    body='''extern void ns_bus(void);R((u32)ns_vectors+6*4)=(u32)ns_bus;
 R(0xe002ed24)=1u<<18;R(0xe002ed88)=3;R(0xe000ed8c)=0;
 R(0x4006000c)=1u<<25;R(0xd0000010)=1u<<25;'''
    action='movs r0,#0\n mcr p0,#0,r0,c0,c0'
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,action,body,NS_BUS.replace('adds r1,#2','adds r1,#4')))
        assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x20080010)==0x80000 and u32(e,0xd0000010)==1<<25
        assert e.security().banks[0].faults.cfsr==0x80000 and not e.faults().cfsr


@pytest.mark.parametrize('body',[
    'R(0xe000ed8c)=1u<<10;',
    'R(0xe000ed88)=0xf00000;__asm volatile("vmov.f32 s0,#1.0");',
])
def test_unsupported_cross_domain_floating_point_is_explicit(tmp_path,body):
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,'nop',body))
        with pytest.raises(SimulationError,match='floating-point'):
            finish(e)
        assert e.security().secure


def test_bundled_security_example_builds_runs_and_can_be_saved(tmp_path):
    from pathlib import Path
    from rp2040_sim.build import FirmwareBuild,ROOT
    from rp2040_sim.project import Project
    project=Project.load(ROOT/'examples/pico2-security.json')
    source=tmp_path/'main.c';source.write_text(project.source_text)
    output=tmp_path/'firmware.elf'
    FirmwareBuild(source,output,project.resolve(project.linker),target=project.target).finish()
    with Engine(board='pico2') as e:
        e.load(output);assert finish(e)==Stop.BREAKPOINT
        assert bytes(x.value for x in e.events() if x.kind==2)==b'SAU gateway + SecureFault recovered\n'
        assert e.snapshot().gpio_out&(1<<25) and e.security().sfsr==0x48
        assert u32(e,0x20081080)==0x11223345


@pytest.mark.parametrize('grant_physical_pad',[False,True])
def test_gpio_register_filter_and_a2_pad_security_erratum(tmp_path,grant_physical_pad):
    body='''R(0x40060068)=0xacce00ff;R(0x40060070)=0xacce00ff;
 R(0x400280c4)=5;R(0x400280cc)=5;R(0x40038068)=0x56;
 R(0x4006000c)=1u<<25;'''
    if grant_physical_pad:body+='R(0x40060010)=1u<<7;'
    action='''ldr r1,=0x400280c4
 ldr r0,[r1]
 ldr r2,=0x20080000
 str r0,[r2]
 movs r0,#31
 str r0,[r1]
 str r0,[r1,#8]
 ldr r1,=0x40038068
 movs r0,#0
 str r0,[r1]'''
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,action,body));assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x20080000)==0 and u32(e,0x400280c4)==5
        assert u32(e,0x400280cc)==31
        assert u32(e,0x40038068)==(0 if grant_physical_pad else 0x56)


def test_ns_gpio_cannot_select_secure_peripheral_and_has_separate_irq(tmp_path):
    body='''R(0x400280cc)=4;R(0x4006000c)=1u<<25;
 R(0x20080020)=R(0x400280cc);R(0x4006008c)=0xacce00ff;
 R(0x400280cc)=4;R(0x20080024)=R(0x400280cc);
 R(0x4006008c)=0xacce00fc;R(0x20080028)=R(0x400280cc);
 R(0x4002826c)=1u<<5;'''
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,'nop',body));assert finish(e)==Stop.BREAKPOINT
        assert [u32(e,0x20080020+4*i) for i in range(3)]==[31,4,31]
        levels=e.cores().core[0].irq_levels
        assert levels&(1<<22) and not levels&(1<<21)
