"""Independent serial NOR/QMI oracles used by the Pico 2 filesystem."""
import pytest

from rp2040_sim.engine import Engine, Stop, SimulationError
from test_rp2350_cpu import compile_fixture, finish, u32

DRIVER='''
#define CSR R(0x400d0000u)
#define TX R(0x400d0004u)
#define RX R(0x400d0008u)
static void send(u32 b) {TX=0x100000|b;}
static void end(void) {CSR=1;}
static void enable(void) {CSR=5;send(6);end();}
static void address(u32 command,u32 a) {CSR=5;send(command);send(a>>16&255);send(a>>8&255);send(a&255);}
__attribute__((section(".vectors"),used)) const u32 vectors[]={0x20082000,(u32)reset_handler};
'''


def test_nor_write_enable_page_wrap_and_erase(tmp_path):
    elf=compile_fixture(tmp_path, DRIVER+'''
void reset_handler(void) {
 enable();address(0x20,0x100000);end();
 address(2,0x1000fe);send(0);end();
 R(0x20081000)=R(0x101000fc); /* ignored without WEL */
 enable();address(2,0x1000fe);send(0x55);send(0xaa);send(0xf0);end();
 R(0x20081004)=R(0x101000fc);R(0x20081008)=R(0x10100000);
 enable();address(2,0x1000fe);send(0x0f);send(0xff);end();
 R(0x2008100c)=R(0x101000fc);
 address(0x20,0x100000);end(); /* erase without WEL ignored */
 R(0x20081010)=R(0x10100000);
 enable();address(0x20,0x100123);end();
 R(0x20081014)=R(0x10100000);R(0x20081018)=R(0x101000fc);
 __asm volatile("bkpt #0");for(;;){}
}
''')
    with Engine(board='pico2') as e:
        e.load(elf);assert finish(e)==Stop.BREAKPOINT
        assert [u32(e,0x20081000+i*4) for i in range(7)] == [
            0xffffffff,0xaa55ffff,0xfffffff0,0xaa05ffff,0xfffffff0,0xffffffff,0xffffffff]
        assert len(e.flash_image())==4*1024*1024


def test_disabled_queue_auto_cs_and_16bit_low_byte_first(tmp_path):
    elf=compile_fixture(tmp_path,DRIVER+'''
void reset_handler(void) {
 CSR=0;TX=0x4009f;TX=0x40000;
 R(0x20081000)=CSR;
 CSR=5;
 R(0x20081004)=RX;R(0x20081008)=RX;end();
 CSR=0x41;TX=0x100006;(void)CSR; /* automatic one-command transaction */
 TX=0x000005;TX=0;R(0x2008100c)=CSR;
 (void)RX;R(0x20081010)=RX;
 __asm volatile("bkpt #0");for(;;){}
}
''')
    with Engine(board='pico2') as e:
        e.load(elf);assert finish(e)==Stop.BREAKPOINT
        assert (u32(e,0x20081000)>>12)&7==2
        assert u32(e,0x20081004)==0xefff
        assert u32(e,0x20081008)==0x1640
        assert u32(e,0x20081010)==2


def test_program_outside_board_flash_is_diagnosed(tmp_path):
    elf=compile_fixture(tmp_path,DRIVER+'''
void reset_handler(void) {enable();address(2,0x400000);send(0);for(;;){}}
''')
    with Engine(board='pico2') as e:
        e.load(elf)
        with pytest.raises(SimulationError,match='outside Pico 2 flash'):e.run(budget=10000)


def test_debug_peek_does_not_clock_queued_auto_cs_frames(tmp_path):
    elf=compile_fixture(tmp_path,DRIVER+'''
void reset_handler(void) {
 CSR=0x41;TX=0x100006;__asm volatile("bkpt #0");
 (void)CSR;TX=5;TX=0;(void)CSR;(void)RX;R(0x20081000)=RX;
 __asm volatile("bkpt #0");for(;;){}
}
''')
    with Engine(board='pico2') as e:
        e.load(elf);assert finish(e)==Stop.BREAKPOINT
        before=e.snapshot()
        first=e.peek(0x400d0000)
        assert e.peek(0x400d0000)==first
        assert int.from_bytes(first,'little')&0x7000==0x1000
        assert e.snapshot()==before
        assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x20081000)==2
