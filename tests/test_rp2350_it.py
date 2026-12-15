"""Compiler IT blocks must preserve data, flags and stopped boundaries."""
import pytest

from rp2040_sim.engine import Engine, Stop
from rp2040_sim.symbols import Symbols
from test_rp2350_cpu import compile_fixture


@pytest.mark.parametrize('budget', [1, 7, 4096])
def test_multislot_it_memory_and_flags(tmp_path, budget):
    # Independent arithmetic oracle: only the EQ slots run, and the narrow
    # ADD inside IT preserves Z/C. A following branch is outside the IT block.
    elf = compile_fixture(tmp_path, '''
void exercise(void);
__attribute__((section(".vectors"),used)) const u32 vectors[]={0x20082000,(u32)reset_handler};
void reset_handler(void) { exercise(); __asm volatile("bkpt #0"); for (;;) {} }
''', '''
.global exercise
.thumb_func
exercise:
 push {r4,lr}
 ldr r4,=0x20081000
 movs r0,#0
 movs r1,#0
 cmp r0,#0
 itett eq
 addeq r0,#3
 addne r0,#17
 streq r0,[r4]
 addeq r0,#5
 bne wrong
 str r0,[r4,#4]
 cmp r1,#1
 itte ne
 addne r1,#7
 strne r1,[r4,#8]
 streq r0,[r4,#12]
 movs r2,#42
 str r2,[r4,#16]
 mov r1,r4
 add r0,r4,#20
 movs r2,#1
 lsls r2,r2,#31
 itt ne
 ldrbne.w r3,[r1],#1
 strbne.w r3,[r0],#1
 bcc 1f
 udf #1
1:
 pop {r4,pc}
wrong:
 udf #0
''')
    with Engine(board='pico2') as e:
        e.load(elf)
        for _ in range(1000):
            stop=e.run(budget=budget)
            if stop != Stop.BUDGET: break
        assert stop == Stop.BREAKPOINT
        assert [int.from_bytes(e.peek(0x20081000+4*i),'little') for i in range(5)] == [3,8,7,0,42]
        assert not e.faults().cfsr


def test_step_and_breakpoints_inside_it(tmp_path):
    elf=compile_fixture(tmp_path, '''
void exercise(void);
__attribute__((section(".vectors"),used)) const u32 vectors[]={0x20082000,(u32)reset_handler};
void reset_handler(void) { exercise(); __asm volatile("bkpt #0"); for (;;) {} }
''', '''
.global exercise,slot0,slot1,slot2,after_it
.type slot0,%function
.type slot1,%function
.type slot2,%function
.type after_it,%function
.thumb_func
exercise:
 movs r0,#0
 cmp r0,#0
 itet eq
slot0: addeq r0,#1
slot1: addne r0,#8
slot2: addeq r0,#2
after_it: bx lr
''')
    symbols=Symbols(elf.read_bytes())
    with Engine(board='pico2') as e:
        e.load(elf)
        for name in ('slot0','slot1','slot2','after_it'):
            e.breakpoint(symbols.names[name])
        for name,value in [('slot0',0),('slot1',1),('slot2',1),('after_it',3)]:
            assert e.run(budget=1000)==Stop.BREAKPOINT
            assert e.snapshot().registers[15]==symbols.names[name]
            assert e.snapshot().registers[0]==value
        assert not (e.snapshot().xpsr & 0x0600fc00)
