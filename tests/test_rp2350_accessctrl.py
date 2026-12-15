"""Bus-master filters and precise native-MMIO external-abort recovery."""
import struct
import pytest

from rp2040_sim.engine import Engine, SimulationError, Stop
from test_rp2350_cpu import compile_fixture,u32
from test_rp2350_mpu import finish

PREFIX=r'''
void handler(void);
__attribute__((section(".vectors"),used)) const u32 vectors[68]={
 [0]=0x20082000,[1]=(u32)reset_handler,[3]=(u32)handler,[5]=(u32)handler};
'''
SKIP=r'''
.global handler
.type handler,%function
.thumb_func
handler:
 mrs r0,msp
 ldr r1,[r0,#4]
 ldr r2,=0x20081000
 str r1,[r2]
 ldr r1,[r0,#24]
 ldrh r2,[r1]
 lsrs r2,r2,#11
 cmp r2,#29
 ite hs
 addhs r1,r1,#4
 addlo r1,r1,#2
 str r1,[r0,#24]
 bx lr
'''


def image(tmp_path,body,assembly=SKIP):
    return compile_fixture(tmp_path,PREFIX+'void reset_handler(void){'+body+'__asm volatile("bkpt #0");for(;;){}}',assembly)


@pytest.mark.parametrize('address',[0x40060000,0x40060004,0x40060008,0x400600a0])
def test_bad_password_faults_without_changing_access_registers(tmp_path,address):
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,f'R(0xe000ed24)=1u<<17;R({address}u)=0;'))
        assert finish(e)==Stop.BREAKPOINT
        assert e.faults().cfsr==0x8200 and e.faults().bfar==address
        assert u32(e,0x40060000)==4 and u32(e,0x400600a0)==0xfc


def test_mmio_bus_fault_prevents_post_index_writeback(tmp_path):
    asm=r'''
.global reset_handler
.type reset_handler,%function
.thumb_func
reset_handler:
 ldr r0,=0xe000ed24
 mov r1,#0x20000
 str r1,[r0]
 ldr r1,=0x400600a0
 movs r0,#0
 str r0,[r1],#4
 bkpt #0
 b .
'''
    with Engine(board='pico2') as e:
        e.load(compile_fixture(tmp_path,PREFIX,asm+SKIP));assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x20081000)==0x400600a0
        assert e.cores().core[0].registers[1]==0x400600a0
        assert e.faults().bfar==0x400600a0


def test_denied_uart_write_recovers_without_early_output(tmp_path):
    handler=r'''
.global handler
.type handler,%function
.thumb_func
handler:
 ldr r0,=0x400600a0
 ldr r1,=0xacce00fc
 str r1,[r0]
 ldr r0,=0x40070000
 movs r1,#66
 str r1,[r0]
 bx lr
'''
    body='R(0x40070030)=0x101;R(0xe000ed24)=1u<<17;R(0x400600a0)=0xacce00ec;R(0x40070000)=65;'
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,body,handler));assert finish(e)==Stop.BREAKPOINT
        assert bytes(x.value for x in e.events() if x.kind==2)==b'BA'
        assert e.faults().bfar==0x40070000 and e.faults().cfsr==0x8200


def test_dma_master_permission_error_leaves_destination_unchanged(tmp_path):
    body='''R(0x20081040)=0xcafe;R(0x20080000)=0x11;
 R(0x4006003c)=0xacce00bf; /* SRAM8 denies DMA */
 R(0x500003c0)=0x20081040;R(0x500003c4)=0x20080000;R(0x500003c8)=1;
 R(0x500003d0)=1|(2u<<2)|(15u<<13)|(63u<<17);
 R(0x50000450)=1u<<15;
 while(R(0x500003cc)&(1u<<26)){}'''
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,body));assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x20080000)==0x11 and e.dma().channels[15].ctrl&(1<<29)
        assert not e.faults().cfsr


def test_debugger_is_filtered_separately_from_cpu(tmp_path):
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,'R(0x20080000)=42;R(0x4006003c)=0xacce007f;R(0x20081040)=R(0x20080000);'))
        assert finish(e)==Stop.BREAKPOINT and u32(e,0x20081040)==42
        with pytest.raises(SimulationError):e.peek(0x20080000)


def test_lock_blocks_configuration_but_still_checks_password(tmp_path):
    body='''R(0xe000ed24)=1u<<17;R(0x40060000)=0xacce0001;
 R(0x400600a0)=0xacce0000;R(0x4006000c)=0xffffffff;
 R(0x40060004)=0xacce0002;R(0x40060008)=0xacce0001;R(0x400600a0)=0;'''
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,body));assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x40060000)==5 and u32(e,0x400600a0)==0xfc
        assert u32(e,0x4006000c)==u32(e,0x40060004)==0
        assert e.faults().bfar==0x400600a0


def test_config_reset_preserves_lock_and_force_core_ns(tmp_path):
    body='''R(0x40060004)=0xacce0002;R(0x40060000)=0xacce0002;
 R(0x400600a0)=0xacce00b8;R(0x4006000c)=0x1234;R(0x40060008)=0xacce0001;'''
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,body));assert finish(e)==Stop.BREAKPOINT
        assert u32(e,0x40060000)==6 and u32(e,0x40060004)==2
        assert u32(e,0x400600a0)==0xfc and not u32(e,0x4006000c)


@pytest.mark.parametrize('swap',[False,True])
def test_sha256_hardware_word_feed_matches_published_abc_digest(tmp_path,swap):
    block=b'abc\x80'+bytes(59)+b'\x18'
    words=struct.unpack('<16I' if swap else '>16I',block)
    body=f'R(0x400f8000)={0x1207 if swap else 0x207};'
    body+=''.join(f'R(0x400f8004)={word}u;' for word in words)
    body+='for(unsigned i=0;i<8;i++)R(0x20081040+i*4)=R(0x400f8008+i*4);'
    with Engine(board='pico2') as e:
        e.load(image(tmp_path,body));assert finish(e)==Stop.BREAKPOINT
        assert struct.unpack('<8I',e.peek(0x20081040,32))==(0xba7816bf,0x8f01cfea,0x414140de,0x5dae2223,0xb00361a3,0x96177a9c,0xb410ff61,0xf20015ad)
