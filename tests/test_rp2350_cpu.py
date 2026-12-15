"""Compiler-built M33 direct-load oracles, independent of the M0 assembler."""
from pathlib import Path
import shutil
import subprocess

import pytest

from rp2040_sim.engine import Engine, SimulationError, Stop
from rp2040_sim.symbols import Symbols

ROOT = Path(__file__).resolve().parents[1]
LINKER = ROOT / 'firmware/rp2350_phase2/cpu.ld'
PREFIX = '''
typedef unsigned int u32;
#define R(a) (*(volatile u32 *)(a))
void reset_handler(void);
'''


def compile_fixture(tmp_path, source, assembly=''):
    if not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('M33 firmware fixtures require arm-none-eabi-gcc')
    c = tmp_path / 'fixture.c'
    c.write_text(PREFIX + source)
    paths = [str(c)]
    if assembly:
        asm = tmp_path / 'fixture.S'
        asm.write_text('.syntax unified\n.cpu cortex-m33\n.thumb\n.fpu fpv5-sp-d16\n' + assembly)
        paths.append(str(asm))
    elf = tmp_path / 'fixture.elf'
    result = subprocess.run(['arm-none-eabi-gcc','-mcpu=cortex-m33','-mthumb','-mfpu=fpv5-sp-d16',
                    '-mfloat-abi=softfp','-O1','-g','-ffreestanding','-nostdlib',
                    '-Wl,--build-id=none','-T',str(LINKER),*paths,'-o',str(elf)],
                            capture_output=True,text=True)
    assert result.returncode == 0, result.stderr
    return elf


@pytest.fixture
def engine():
    with Engine(board='pico2', clock_hz=150_000_000) as engine:
        yield engine


def u32(engine, address):
    return int.from_bytes(engine.peek(address), 'little')


def finish(engine, budget=10000):
    for _ in range(20):
        reason = engine.run(budget=budget)
        if reason != Stop.BUDGET:
            return reason
    pytest.fail('Fixture did not reach its explicit stop')


@pytest.mark.parametrize('fp_access', [0x00500000, 0x00f00000], ids=['privileged', 'full'])
def test_m33_integer_fpu_and_full_sram_data(engine, tmp_path, fp_access):
    elf = compile_fixture(tmp_path, '''
__attribute__((section(".vectors"),used)) const u32 vectors[]={0x20082000,(u32)reset_handler};
void reset_handler(void) {
 R(0xe000ed88)=FP_ACCESS;
 volatile float a=1.0f,b=2.0f; volatile float result=a+b;
 R(0x20081000)=*(volatile u32*)&result;
 volatile int x=-23,y=5; R(0x20081004)=x/y + x%y;
 __asm volatile("bkpt #0"); for(;;){}
}
'''.replace('FP_ACCESS', str(fp_access)))
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert u32(engine,0x20081000) == 0x40400000
    assert u32(engine,0x20081004) == 0xfffffff9
    assert engine.cores().core[0].control & 4
    assert engine.cores().core[1].available and not engine.cores().core[1].launched
    assert len(engine.cores().core[0].fp_registers) == 32


def test_thumb2_dsp_function_executes_from_sram(engine, tmp_path):
    elf = compile_fixture(tmp_path, r'''
__attribute__((section(".vectors"),used)) const u32 vectors[]={0x20082000,(u32)reset_handler};
__attribute__((section(".ramtext"),noinline)) int dsp(void) {
 int saturated, multiplied;
 __asm volatile("ssat %0,#8,%1":"=r"(saturated):"r"(400));
 __asm volatile("smlad %0,%1,%2,%3":"=r"(multiplied):"r"(0x00030002),"r"(0x00050004),"r"(7));
 return saturated+multiplied;
}
void reset_handler(void) {
 R(0x20081000)=dsp(); __asm volatile("bkpt #0"); for(;;){}
}
''')
    symbols = Symbols(elf.read_bytes())
    assert 0x20000000 <= symbols.names['dsp'] < 0x20082000
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert u32(engine, 0x20081000) == 127 + (2 * 4 + 3 * 5 + 7)


@pytest.mark.parametrize('use_psp', [False, True], ids=['msp', 'psp'])
def test_second_nvic_bank_irq_nesting_and_basepri(engine, tmp_path, use_psp):
    elf = compile_fixture(tmp_path, r'''
void irq_low(void); void irq_high(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={[0]=0x20082000,[1]=(u32)reset_handler,[49]=(u32)irq_low,[50]=(u32)irq_high};
volatile u32 result;
void irq_high(void) { result=result*10+2; R(0x20081008)=R(0xe000e304); }
void irq_low(void) { result=result*10+1; R(0xe000e204)=4; __asm volatile("nop"); result=result*10+3; }
void reset_handler(void) {
 __asm volatile("msr psp,%0\nmsr control,%1\nisb"::"r"(0x20080000),"r"(CONTROL):"memory");
 R(0xe000e420)=0x00408000; /* IRQ33 low=0x80, IRQ34 high=0x40 */
 R(0xe000e104)=6;
 __asm volatile("msr basepri,%0"::"r"(0x80));
 R(0xe000e204)=2; __asm volatile("nop"); R(0x20081000)=result;
 __asm volatile("msr basepri,%0"::"r"(0));
 __asm volatile("nop"); R(0x20081004)=result;
 __asm volatile("bkpt #0"); for(;;){}
}
'''.replace('CONTROL', str(2 if use_psp else 0)))
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert u32(engine,0x20081000) == 0
    assert u32(engine,0x20081004) == 123
    assert u32(engine,0x20081008) == 6
    assert len(engine.cores().core[0].irq_banks) == 2
    assert engine.cores().core[0].irq_banks[1][0] == 6
    assert bool(engine.cores().core[0].control & 2) == use_psp


def test_all_52_external_interrupts_and_reserved_bank_bits(engine, tmp_path):
    elf = compile_fixture(tmp_path, r'''
void handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[16 ... 67]=(u32)handler};
void reset_handler(void) {
 __asm volatile("cpsid i":::"memory");
 R(0xe000e100)=0xffffffff; R(0xe000e104)=0xffffffff;
 R(0xe000e200)=0xffffffff; R(0xe000e204)=0xffffffff;
 R(0x20081100)=R(0xe000e104); R(0x20081104)=R(0xe000e204);
 __asm volatile("cpsie i\nnop":::"memory");
 __asm volatile("bkpt #0"); for(;;){}
}
''', '''
.global handler
.type handler,%function
.thumb_func
handler:
 mrs r0,ipsr
 sub r1,r0,#16
 ldr r2,=0x20081000
 str r0,[r2,r1,lsl #2]
 bx lr
''')
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert [u32(engine, 0x20081000 + irq * 4) for irq in range(52)] == list(range(16, 68))
    assert u32(engine, 0x20081100) == 0xfffff
    assert u32(engine, 0x20081104) == 0xfffff
    assert engine.cores().core[0].irq_banks == ((0xffffffff, 0, 0, 0), (0xfffff, 0, 0, 0))


@pytest.mark.parametrize('mask', ['primask', 'faultmask'])
def test_interrupt_masks_hold_pending_irq_until_cleared(engine, tmp_path, mask):
    elf = compile_fixture(tmp_path, r'''
void handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[67]=(u32)handler};
void handler(void) { R(0x20081000)=R(0x20081000)+1; }
void reset_handler(void) {
 __asm volatile("msr MASK,%0"::"r"(1):"memory");
 R(0xe000e104)=1u<<19; R(0xe000e204)=1u<<19;
 __asm volatile("nop":::"memory"); R(0x20081004)=R(0x20081000);
 __asm volatile("msr MASK,%0\nnop"::"r"(0):"memory");
 R(0x20081008)=R(0x20081000);
 __asm volatile("bkpt #0"); for(;;){}
}
'''.replace('MASK', mask))
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert u32(engine, 0x20081004) == 0
    assert u32(engine, 0x20081008) == 1
    assert engine.cores().core[0].primask == 0
    assert engine.cores().core[0].faultmask == 0


def test_basepri_uses_only_four_implemented_priority_bits(engine, tmp_path):
    cases = [
        ('basepri', 0x01, None, 0),
        ('basepri', 0x81, None, 0x80),
        ('basepri_max', 0x01, None, 0x80),
        ('basepri_max', 0x81, None, 0x80),
        ('basepri_max', 0x71, None, 0x70),
        ('basepri_max', 0x00, None, 0x70),
        ('basepri', 0x01, True, 0),
        ('basepri', 0x81, True, 0x80),
        ('basepri_max', 0x01, True, 0x80),
        ('basepri', 0x01, False, 0x80),
        ('basepri_max', 0x00, False, 0x80),
        ('basepri', 0x00, None, 0),
        ('basepri_max', 0x01, True, 0),
    ]
    operations = []
    for index, (register, value, conditional, _) in enumerate(cases):
        operations.append(f'movs r0,#{value}')
        if conditional is not None:
            operations.extend(['movs r2,#0', f'cmp r2,#{0 if conditional else 1}', 'it eq'])
        operations.append(f'msr{"eq" if conditional is not None else ""} {register},r0')
        operations.extend(['mrs r1,basepri', f'str r1,[r3,#{index * 4}]', f'str r0,[r3,#{0x80 + index * 4}]'])
    elf = compile_fixture(tmp_path, '''
__attribute__((section(".vectors"),used)) const u32 vectors[]={0x20082000,(u32)reset_handler};
''', '''
.global reset_handler
.type reset_handler,%function
.thumb_func
reset_handler:
 ldr r3,=0x20081000
''' + '\n'.join(operations) + '\n bkpt #0\n b .\n')
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert [u32(engine, 0x20081000 + index * 4) for index in range(len(cases))] == [case[3] for case in cases]
    # Masking MSR's operand must preserve the guest source GPR.
    assert [u32(engine, 0x20081080 + index * 4) for index in range(len(cases))] == [case[1] for case in cases]
    assert engine.cores().core[0].basepri == 0


def test_faultmask_is_cleared_on_exception_return(engine, tmp_path):
    elf = compile_fixture(tmp_path, r'''
void handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[11]=(u32)handler};
void reset_handler(void) {
 __asm volatile("svc #0");
 u32 value; __asm volatile("mrs %0,faultmask":"=r"(value));
 R(0x20081000)=value; __asm volatile("bkpt #0"); for(;;){}
}
''', '''
.global handler
.type handler,%function
.thumb_func
handler:
 movs r0,#1
 msr faultmask,r0
 bx lr
''')
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert u32(engine, 0x20081000) == 0


def test_conditional_exception_return_respects_it_condition(engine, tmp_path):
    elf = compile_fixture(tmp_path, r'''
void handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[11]=(u32)handler};
void reset_handler(void) {
 __asm volatile("svc #0");
 __asm volatile("bkpt #0"); for(;;){}
}
''', '''
.global handler
.type handler,%function
.thumb_func
handler:
 movs r0,#0
 cmp r0,#1
 it eq
 bxeq lr
 ldr r0,=0x20081000
 movs r1,#42
 str r1,[r0]
 bx lr
''')
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert u32(engine, 0x20081000) == 42


@pytest.mark.parametrize('mask', ['primask', 'basepri', 'faultmask'])
def test_masked_svc_escalates_to_hardfault_or_lockup(engine, tmp_path, mask):
    elf = compile_fixture(tmp_path, r'''
void svc_handler(void); void hardfault_handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[3]=(u32)hardfault_handler,[11]=(u32)svc_handler};
void svc_handler(void) { R(0x20081000)=11; __asm volatile("bkpt #0"); }
void hardfault_handler(void) {
 R(0x20081000)=3; R(0x20081004)=R(0xe000ed2c); __asm volatile("bkpt #0");
}
void reset_handler(void) {
 R(0xe000ed1c)=0x80000000;
 __asm volatile("msr MASK,%0\nsvc #0"::"r"(MASK_VALUE):"memory");
 __asm volatile("bkpt #0"); for(;;){}
}
'''.replace('MASK_VALUE', str(0x40 if mask == 'basepri' else 1)).replace('MASK', mask))
    engine.load(elf)
    if mask == 'faultmask':
        with pytest.raises(SimulationError, match='lockup'):
            finish(engine)
    else:
        assert finish(engine) == Stop.BREAKPOINT
        assert u32(engine, 0x20081000) == 3
        assert u32(engine, 0x20081004) & (1 << 30)


@pytest.mark.parametrize('use_psp', [False, True], ids=['msp', 'psp'])
@pytest.mark.parametrize('body', [
    'bx lr',
    'push {r4,lr}\nmovs r4,#9\npop {r4,pc}',
    'push.w {r4,r8,lr}\nmovs r4,#9\npop.w {r4,r8,pc}',
    'push {lr}\nldr.w pc,[sp],#4',
])
def test_msp_psp_return_instruction_forms(engine, tmp_path, use_psp, body):
    elf = compile_fixture(tmp_path, r'''
void handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={[0]=0x20082000,[1]=(u32)reset_handler,[11]=(u32)handler};
void reset_handler(void) {
 __asm volatile("msr psp,%0\nmsr control,%1\nisb\nsvc #0"::"r"(0x20080000),"r"(CONTROL):"memory");
 R(0x20081000)=42; __asm volatile("bkpt #0"); for(;;){}
}
'''.replace('CONTROL', str(2 if use_psp else 0)),
        f'.global handler\n.type handler,%function\n.thumb_func\nhandler:\n{body}\n')
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert u32(engine,0x20081000) == 42
    assert bool(engine.cores().core[0].control & 2) == use_psp
    assert engine.cores().core[0].xpsr & 0x1ff == 0


@pytest.mark.parametrize('use_psp', [False, True], ids=['msp', 'psp'])
def test_eager_fpu_exception_frame_restores_live_float_context(engine, tmp_path, use_psp):
    elf = compile_fixture(tmp_path, r'''
void handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={[0]=0x20082000,[1]=(u32)reset_handler,[11]=(u32)handler};
void reset_handler(void) {
 R(0xe000ed88)=0x00f00000;
 __asm volatile("msr psp,%0\nmsr control,%1\nisb"::"r"(0x20080000),"r"(CONTROL):"memory");
 __asm volatile("vmsr fpscr,%0"::"r"(0x00400000));
 __asm volatile("vmov.f32 s0,#1.0\nvmov.f32 s15,#2.0\nsvc #0\nvmov %0,s0":"=r"(*(volatile u32*)0x20081000)::"s0","s15","memory");
 __asm volatile("bkpt #0"); for(;;){}
}
'''.replace('CONTROL', str(2 if use_psp else 0)), '''
.global handler
.type handler,%function
.thumb_func
handler:
 tst lr,#4
 ite eq
 mrseq r0,msp
 mrsne r0,psp
 ldr r1,[r0,#32]
 ldr r2,=0x20081004
 str r1,[r2]
 str lr,[r2,#4]
 ldr r1,[r0,#96]
 str r1,[r2,#8]
 vmov.f32 s0,#4.0
 vmov.f32 s15,#8.0
 movs r0,#0
 vmsr fpscr,r0
 bx lr
''')
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert u32(engine,0x20081000) == 0x3f800000
    assert u32(engine,0x20081004) == 0x3f800000
    assert u32(engine,0x20081008) == (0xffffffed if use_psp else 0xffffffe9)
    assert u32(engine,0x2008100c) == 0x00400000
    assert engine.cores().core[0].fp_registers[15] == 0x40000000
    assert engine.cores().core[0].fpscr == 0x00400000


@pytest.mark.parametrize('aspen', [False, True])
def test_fpccr_aspen_controls_automatic_fpca(engine, tmp_path, aspen):
    elf = compile_fixture(tmp_path, '''
__attribute__((section(".vectors"),used)) const u32 vectors[]={0x20082000,(u32)reset_handler};
void reset_handler(void) {
 R(0xe000ed88)=0x00f00000; R(0xe000ef34)=ASPEN;
 __asm volatile("vmov.f32 s0,#1.0");
 __asm volatile("bkpt #0"); for(;;){}
}
'''.replace('ASPEN', str(0x80000000 if aspen else 0)))
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert bool(engine.cores().core[0].control & 4) == aspen


def test_disabled_fpu_delivers_usagefault_with_nocp_status(engine, tmp_path):
    elf = compile_fixture(tmp_path, '''
void fault_handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={[0]=0x20082000,[1]=(u32)reset_handler,[6]=(u32)fault_handler};
void reset_handler(void) {
 R(0xe000ed24)=1u<<18;
 __asm volatile("vmov.f32 s0,#1.0");
 R(0x20081004)=42; __asm volatile("bkpt #0"); for(;;){}
}
''','''
.global fault_handler
.type fault_handler,%function
.thumb_func
fault_handler:
 ldr r0,=0xe000ed28
 ldr r1,[r0]
 ldr r2,=0x20081000
 str r1,[r2]
 ldr r0,[sp,#24]
 adds r0,#4
 str r0,[sp,#24]
 bx lr
''')
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert u32(engine,0x20081000) & (1<<19)
    assert u32(engine,0x20081004) == 42


@pytest.mark.parametrize('use_psp', [False, True], ids=['msp', 'psp'])
@pytest.mark.parametrize('usage_enabled', [False, True], ids=['hardfault', 'usagefault'])
def test_stack_limit_fault_is_delivered_and_can_return(engine, tmp_path, use_psp, usage_enabled):
    elf = compile_fixture(tmp_path, '''
void fault_handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[3]=(u32)fault_handler,[6]=(u32)fault_handler};
''', f'''
.global reset_handler
.type reset_handler,%function
.thumb_func
reset_handler:
 ldr r0,=0xe000ed24
 ldr r1,={1 << 18 if usage_enabled else 0}
 str r1,[r0]
 ldr r0,={0x20080000 if use_psp else 0x20082000}
 msr {'psp' if use_psp else 'msp'},r0
 sub r1,r0,#32
 msr {'psplim' if use_psp else 'msplim'},r1
 movs r0,#{2 if use_psp else 0}
 msr control,r0
 isb
 push.w {{r0-r12,lr}}
 ldr r0,=0x2008100c
 movs r1,#42
 str r1,[r0]
 bkpt #0
 b .
.global fault_handler
.type fault_handler,%function
.thumb_func
fault_handler:
 ldr r0,=0x20081000
 mrs r1,ipsr
 str r1,[r0]
 ldr r2,=0xe000ed28
 ldr r1,[r2]
 str r1,[r0,#4]
 ldr r1,[r2,#4]
 str r1,[r0,#8]
 tst lr,#4
 ite eq
 mrseq r3,msp
 mrsne r3,psp
 ldr r0,[r3,#24]
 adds r0,#4
 str r0,[r3,#24]
 bx lr
''')
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert u32(engine, 0x20081000) == (6 if usage_enabled else 3)
    assert u32(engine, 0x20081004) & (1 << 20)
    assert bool(u32(engine, 0x20081008) & (1 << 30)) == (not usage_enabled)
    assert u32(engine, 0x2008100c) == 42
    state = engine.cores().core[0]
    assert (state.psplim if use_psp else state.msplim) == (0x2007ffe0 if use_psp else 0x20081fe0)


@pytest.mark.parametrize('use_psp', [False, True], ids=['msp', 'psp'])
def test_derived_exception_stacking_limit_recovery_is_explicitly_unsupported(engine, tmp_path, use_psp):
    elf = compile_fixture(tmp_path, '''
void handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[11]=(u32)handler};
void handler(void) { __asm volatile("bkpt #0"); }
''', f'''
.global reset_handler
.type reset_handler,%function
.thumb_func
reset_handler:
 ldr r0,={0x20080000 if use_psp else 0x20082000}
 msr {'psp' if use_psp else 'msp'},r0
 sub r1,r0,#16
 msr {'psplim' if use_psp else 'msplim'},r1
 movs r0,#{2 if use_psp else 0}
 msr control,r0
 isb
 svc #0
 b .
''')
    engine.load(elf)
    with pytest.raises(SimulationError, match='stack-limit recovery during exception stacking is unsupported'):
        finish(engine)


def test_sticky_stack_fault_status_does_not_misclassify_later_undefined_instruction(engine, tmp_path):
    elf = compile_fixture(tmp_path, '''
void fault_handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[6]=(u32)fault_handler};
''', '''
.global reset_handler
.type reset_handler,%function
.thumb_func
reset_handler:
 ldr r0,=0xe000ed24
 mov r1,#0x40000
 str r1,[r0]
 ldr r0,=0x20081fe0
 msr msplim,r0
 push.w {r0-r12,lr}
 udf.w #1
 bkpt #0
 b .
.global fault_handler
.type fault_handler,%function
.thumb_func
fault_handler:
 ldr r2,=0x20081000
 ldr r1,[r2]
 adds r1,#1
 str r1,[r2]
 ldr r0,=0xe000ed28
 ldr r0,[r0]
 str r0,[r2,r1,lsl #2]
 movs r0,#0
 msr msplim,r0
 ldr r0,[sp,#24]
 adds r0,#4
 str r0,[sp,#24]
 bx lr
''')
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert u32(engine, 0x20081000) == 2
    assert u32(engine, 0x20081004) == 1 << 20
    assert u32(engine, 0x20081008) == (1 << 20) | (1 << 16)


@pytest.mark.parametrize('instruction,size', [('udf #1', 2), ('udf.w #1', 4)])
@pytest.mark.parametrize('usage_enabled', [False, True], ids=['hardfault', 'usagefault'])
def test_undefined_instruction_fault_delivery_and_escalation(engine, tmp_path, instruction, size, usage_enabled):
    elf = compile_fixture(tmp_path, '''
void fault_handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[3]=(u32)fault_handler,[6]=(u32)fault_handler};
''', f'''
.global reset_handler
.type reset_handler,%function
.thumb_func
reset_handler:
 ldr r0,=0xe000ed24
 ldr r1,={1 << 18 if usage_enabled else 0}
 str r1,[r0]
 {instruction}
 ldr r0,=0x2008100c
 movs r1,#42
 str r1,[r0]
 bkpt #0
 b .
.global fault_handler
.type fault_handler,%function
.thumb_func
fault_handler:
 ldr r0,=0x20081000
 mrs r1,ipsr
 str r1,[r0]
 ldr r2,=0xe000ed28
 ldr r1,[r2]
 str r1,[r0,#4]
 ldr r1,[r2,#4]
 str r1,[r0,#8]
 ldr r0,[sp,#24]
 adds r0,#{size}
 str r0,[sp,#24]
 bx lr
''')
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    assert u32(engine, 0x20081000) == (6 if usage_enabled else 3)
    assert u32(engine, 0x20081004) & (1 << 16)
    assert bool(u32(engine, 0x20081008) & (1 << 30)) == (not usage_enabled)
    assert u32(engine, 0x2008100c) == 42


@pytest.mark.parametrize('divider', [7, 12, 24])
def test_systick_external_clock_uses_proc0_ticks(engine, tmp_path, divider):
    elf = compile_fixture(tmp_path, '''
void systick_handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[15]=(u32)systick_handler};
void systick_handler(void) { R(0xe000e010)=0; __asm volatile("bkpt #0"); }
void reset_handler(void) {
 R(0x40108004)=DIVIDER; R(0x40108000)=1;
 R(0xe000e014)=1199; R(0xe000e018)=0; R(0xe000e010)=3;
 for(;;) __asm volatile("wfi");
}
'''.replace('DIVIDER', str(divider)))
    engine.load(elf)
    assert finish(engine) == Stop.BREAKPOINT
    # 1200 reference ticks from clk_tick=12MHz, including a nonintegral MHz divider.
    expected_ns = divider * 100000
    assert abs(engine.snapshot().time_ns - expected_ns) < 1000
    assert engine.cores().core[0].xpsr & 0x1ff == 15


@pytest.mark.parametrize('instruction', [
    'bxns r0',
    'blxns r0',
    'sg',
    'mrs r0,msp_ns',
    'msr psp_ns,r0',
])
def test_security_instructions_and_uninitialized_nonsecure_stack(engine, tmp_path, instruction):
    elf = compile_fixture(tmp_path, '''
__attribute__((section(".vectors"),used)) const u32 vectors[]={0x20082000,(u32)reset_handler};
''', f'''
.global reset_handler
.type reset_handler,%function
.thumb_func
reset_handler:
 {instruction}
 bkpt #0
 b .
''')
    engine.load(elf)
    if instruction in ('bxns r0','blxns r0'):
        # These deliberately enter NS with zeroed stacks and no NS executable
        # attribution. The resulting derived fault cannot stack at address 0.
        with pytest.raises(SimulationError,match='exception stack outside SRAM'):
            finish(engine)
    else:
        assert finish(engine)==Stop.BREAKPOINT


def test_lazy_fp_configuration_is_rejected_explicitly(engine, tmp_path):
    elf = compile_fixture(tmp_path, '''
__attribute__((section(".vectors"),used)) const u32 vectors[]={0x20082000,(u32)reset_handler};
void reset_handler(void) { R(0xe000ef34)=0xc0000000; for(;;){} }
''')
    engine.load(elf)
    with pytest.raises(SimulationError, match='lazy FP'):
        finish(engine)


def test_breakpoint_step_and_reset_keep_direct_profile(engine, tmp_path):
    elf = compile_fixture(tmp_path, '''
__attribute__((section(".vectors"),used)) const u32 vectors[]={0x20082000,(u32)reset_handler};
void reset_handler(void) { R(0x20081000)=7; __asm volatile("bkpt #0"); for(;;){} }
''')
    symbols=Symbols(elf.read_bytes())
    engine.load(elf)
    address=symbols.names['reset_handler']
    engine.breakpoint(address)
    assert engine.run(budget=100) == Stop.BREAKPOINT
    assert engine.snapshot().instructions == 0
    assert engine.step() == Stop.BUDGET
    assert engine.snapshot().instructions == 1
    assert finish(engine) == Stop.BREAKPOINT
    assert u32(engine,0x20081000)==7
    engine.reset()
    assert engine.snapshot().instructions == 0
    assert u32(engine,0x20081000)==0
