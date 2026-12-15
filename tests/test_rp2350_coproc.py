"""Compiler-built instruction oracles; expected arithmetic is independent of DCP."""
import math
from pathlib import Path
from io import BytesIO
import random
import struct

import pytest

from rp2040_sim.engine import Engine, SimulationError, Stop
from elftools.elf.elffile import ELFFile
from test_rp2350_cpu import compile_fixture, finish, u32

ROOT = Path(__file__).resolve().parents[1]
SDK = ROOT/'build/rp2350-phase2-resources/pico-sdk-2.2.0'
VECTORS = '__attribute__((section(".vectors"),used)) const u32 vectors[68]={[0]=0x20082000,[1]=(u32)reset_handler,VECTORS};\n'


def run(tmp_path, body, assembly='', vectors='', declarations=''):
    source = declarations + VECTORS.replace('VECTORS', vectors) + '''
void reset_handler(void) {
 R(0xe000ed88)=0x00f0c303;
 BODY
 __asm volatile("bkpt #0"); for(;;){}
}
'''.replace('BODY', body)
    image = compile_fixture(tmp_path, source, assembly)
    engine = Engine(board='pico2')
    engine.load(image)
    return engine, image


def test_gpio_coprocessor_shares_sio_and_pin_resolution(tmp_path):
    engine, _ = run(tmp_path, r'''
 R(0x40028000+25*8+4)=5; R(0x40038000+25*4+4)=0x50;
 u32 pin=25, mask=1u<<25, value;
 __asm volatile("mcr p0,#6,%0,c0,c4"::"r"(pin));
 __asm volatile("mcrr p0,#4,%0,%1,c0"::"r"(pin),"r"(3));
 __asm volatile("mrc p0,#0,%0,c0,c8":"=r"(value)); R(0x20081000)=value;
 __asm volatile("mcr p0,#5,%0,c0,c0"::"r"(pin)); R(0x20081004)=R(0xd0000010);
 R(0xd0000018)=mask;
 __asm volatile("mrc p0,#0,%0,c0,c0":"=r"(value)); R(0x20081008)=value;
 __asm volatile("mcrr p0,#5,%0,%1,c0"::"r"(pin),"r"(2)); R(0x2008100c)=R(0xd0000010);
 __asm volatile("mcrr p0,#11,%0,%1,c0"::"r"(mask),"r"(0)); R(0x20081010)=R(0xd0000010);
 __asm volatile("mcrr p0,#2,%0,%1,c4"::"r"(mask),"r"(0));
 __asm volatile("mrrc p0,#0,%0,%1,c4":"=r"(value),"=r"(mask));
 R(0x20081014)=value; R(0x20081018)=mask;
''')
    with engine:
        assert finish(engine) == Stop.BREAKPOINT
        assert [u32(engine, 0x20081000+n*4) for n in range(7)] == [1<<25, 0, 1<<25, 1<<25, 0, 1<<25, 0]
        assert [e.value for e in engine.events() if e.kind == 1 and e.source == 25][-4:] == [1, 0, 1, 0]


@pytest.mark.parametrize('permission', [0, 1, 3])
def test_coproc_permissions_and_it_conditions(tmp_path, permission):
    engine, _ = run(tmp_path, rf'''
 R(0xe000ed88)={permission};
 R(0xe000ed24)=1u<<18;
 __asm volatile("movs r0,#0\ncmp r0,#0\nit ne\nmcrne p0,#0,r0,c0,c0":::"r0","cc");
 R(0x20081000)=R(0xe000ed28);
 __asm volatile("movs r0,#1\ncmp r0,#1\nit eq\nmcreq p0,#0,r0,c0,c0":::"r0","cc");
 R(0x20081004)=R(0xd0000010);
''', r'''
.global usage
.type usage,%function
.thumb_func
usage:
 ldr r0,=0xe000ed88
 movs r1,#3
 str r1,[r0]
 bx lr
''', '[6]=(u32)usage,', 'void usage(void);')
    with engine:
        assert finish(engine) == Stop.BREAKPOINT
        assert u32(engine, 0x20081000) == 0
        assert u32(engine, 0x20081004) == 1
        assert u32(engine, 0xe000ed28) == (0 if permission else 1<<19)
        assert engine.snapshot().xpsr & 0x0600fc00 == 0


@pytest.mark.parametrize('instruction,diagnostic', [
    ('mcr p0,#6,r0,c0,c0', 'GPIO coprocessor pin'),
    ('mcr p0,#0,r0,c1,c0', 'unsupported coprocessor CP0'),
    ('mcr2 p0,#0,r0,c0,c0', 'unsupported coprocessor CP0'),
    ('ldc p0,c0,[r0]', 'unsupported coprocessor CP0'),
    ('mcrr p0,#8,r0,r1,c0', 'register index'),
])
def test_reserved_gpio_forms_stop(tmp_path, instruction, diagnostic):
    engine, _ = run(tmp_path, '__asm volatile("movs r0,#31\\nmovs r1,#2\\n'+instruction+'":::"r0","r1");')
    with engine, pytest.raises(SimulationError, match=diagnostic):
        finish(engine)


def dbits(value):
    return struct.unpack('<Q', struct.pack('<d', value))[0]


def dvalue(bits):
    return struct.unpack('<d', struct.pack('<Q', bits))[0]


def flush(value):
    return math.copysign(0.0, value) if 0 < abs(value) < 2.0**-1022 else value


def arithmetic_assembly():
    path = SDK/'src/rp2_common/hardware_dcp/include/hardware'
    if not path.is_dir():
        pytest.skip('Pinned SDK DCP assembler macros required')
    return f'#include "{path}/dcp_instr.inc.S"\n#include "{path}/dcp_canned.inc.S"\n' + r'''
.global calculate
.type calculate,%function
.thumb_func
calculate:
 push {r4,lr}
 OPERATION
 pop {r4,pc}
'''


@pytest.mark.parametrize('operation,macro', [
    ('add', 'dcp_dadd_m r0,r1,r0,r1,r2,r3'),
    ('sub', 'dcp_dsub_m r0,r1,r0,r1,r2,r3'),
    ('mul', 'dcp_dmul_m r0,r1,r0,r1,r2,r3,r0,r1,r2,r3,r4,r12,r14'),
    ('div', 'dcp_ddiv_m r0,r1,r0,r1,r2,r3,r0,r1,r2,r3,r12'),
    ('sqrt', 'dcp_dsqrt_m r0,r1,r0,r1,r0,r1,r2,r3,r12'),
])
def test_dcp_canned_arithmetic_against_ieee_oracle(tmp_path, operation, macro):
    rng = random.Random(0x2350)
    values = [0.0, -0.0, 1.0, -1.0, 1.25, -2.5, 2.0**-1022, 2.0**-1074,
              2.0**1023, math.inf, -math.inf, math.nan, 1+2**-52, 1-2**-53]
    pairs = [(a,b) for a in values for b in values] + [(math.ldexp(rng.uniform(-1,1), rng.randrange(-1000,1000)),
                 math.ldexp(rng.uniform(-1,1), rng.randrange(-1000,1000))) for _ in range(1000)]
    pairs += [(a, math.nextafter(a, math.inf)) for a,b in pairs[196:296]]
    if operation == 'sqrt': pairs = [(a,1.0) for a in values] + [(abs(a),b) for a,b in pairs[196:]]
    data = ','.join('{0x%xull,0x%xull}' % (dbits(a), dbits(b)) for a,b in pairs)
    declarations = f'typedef unsigned long long u64; extern u64 calculate(u64,u64);\nconst u64 inputs[][2]={{{data}}}; volatile u64 results[{len(pairs)}];\n'
    engine, image = run(tmp_path, f'for (unsigned i=0;i<{len(pairs)};i++) results[i]=calculate(inputs[i][0],inputs[i][1]);',
                        arithmetic_assembly().replace('OPERATION', macro), declarations=declarations)
    with engine:
        assert finish(engine, budget=200000) == Stop.BREAKPOINT
        address = ELFFile(BytesIO(image.read_bytes())).get_section_by_name('.symtab').get_symbol_by_name('results')[0]['st_value']
        actual = struct.unpack('<'+'Q'*len(pairs), engine.peek(address, len(pairs)*8))
        for (a,b), bits in zip(pairs, actual):
            a,b = flush(a),flush(b)
            if operation == 'sqrt': expected = math.sqrt(a) if a >= 0 else math.nan
            elif operation == 'add': expected = a+b
            elif operation == 'sub': expected = a-b
            elif operation == 'mul': expected = a*b
            else:
                if b == 0:
                    expected = math.nan if a == 0 or math.isnan(a) else math.copysign(math.inf, math.copysign(1,a)*math.copysign(1,b))
                else: expected = a/b
            if math.isnan(expected): assert math.isnan(dvalue(bits)), (operation,a,b,hex(bits))
            else: assert bits == dbits(flush(expected)), (operation,a,b,hex(bits),hex(dbits(flush(expected))))


@pytest.mark.parametrize('operation,macro', [
    ('i2d', 'dcp_int2double_m r0,r1,r0'), ('u2d', 'dcp_uint2double_m r0,r1,r0'),
    ('d2i', 'dcp_double2int_m r0,r0,r1'), ('d2u', 'dcp_double2uint_m r0,r0,r1'),
    ('d2ir', 'dcp_double2int_r_m r0,r0,r1'), ('d2ur', 'dcp_double2uint_r_m r0,r0,r1'),
    ('d2f', 'dcp_double2float_m r0,r0,r1'), ('f2d', 'dcp_float2double_m r0,r1,r0'),
])
def test_dcp_conversions(tmp_path, operation, macro):
    values = [0., -0., .5, 1.5, 2.5, -.5, -1.5, -2.5, 1., -1., math.inf, -math.inf, math.nan,
              2**31-1., 2**31+.5, -2**31-.5, 2**32-1., 2**32+1., 2.0**-1022, 2.0**1023]
    values += [random.Random(n).uniform(-2**33, 2**33) for n in range(100)]
    def float_bits(value):
        try: return struct.unpack('<I', struct.pack('<f', value))[0]
        except OverflowError: return 0xff800000 if value < 0 else 0x7f800000
    inputs = ([0, 1, 0x7fffffff, 0x80000000, 0xffffffff] if operation in ('i2d','u2d') else
              [float_bits(v) if operation == 'f2d' else dbits(v) for v in values])
    data = ','.join('0x%xull' % bits for bits in inputs)
    engine, image = run(tmp_path, f'for (unsigned i=0;i<{len(inputs)};i++) results[i]=calculate(inputs[i],0);',
        arithmetic_assembly().replace('OPERATION', macro), declarations=f'''
typedef unsigned long long u64; extern u64 calculate(u64,u64);
const u64 inputs[]={{{data}}}; volatile u64 results[{len(inputs)}];
''')
    with engine:
        assert finish(engine) == Stop.BREAKPOINT
        address = ELFFile(BytesIO(image.read_bytes())).get_section_by_name('.symtab').get_symbol_by_name('results')[0]['st_value']
        actual = struct.unpack('<'+'Q'*len(inputs), engine.peek(address, len(inputs)*8))
        for bits, output in zip(inputs, actual):
            if operation in ('i2d','u2d'):
                value = bits if operation == 'u2d' or bits < 2**31 else bits - 2**32
                assert output == dbits(float(value))
            elif operation == 'f2d':
                value = struct.unpack('<f', struct.pack('<I', bits))[0]
                if math.isnan(value): assert math.isnan(dvalue(output))
                else: assert output == dbits(value), (operation,value,hex(output))
            elif operation == 'd2f':
                value = dvalue(bits)
                if math.isnan(value): assert output & 0x7fffffff > 0x7f800000
                else:
                    expected = float_bits(value)
                    if expected & 0x7f800000 == 0: expected &= 0x80000000
                    assert output & 0xffffffff == expected, (operation,value,hex(output),hex(expected))
            else:
                value = dvalue(bits)
                lo, hi = (0, 2**32-1) if operation.startswith('d2u') else (-2**31, 2**31-1)
                expected = 0 if math.isnan(value) else lo if value <= lo else hi if value >= hi else round(value) if operation.endswith('r') else math.trunc(value)
                assert output & 0xffffffff == expected & 0xffffffff, (operation,value,hex(output),expected)


@pytest.mark.parametrize('operation,macro', [
    ('add','dcp_fadd_m r0,r0,r1'), ('sub','dcp_fsub_m r0,r0,r1'),
    ('mul','dcp_fmul_m r0,r0,r1,r2,r3'),
    ('div','dcp_fdiv_m r0,r0,r1,r2,r3,r12,r14'),
    ('sqrt','dcp_fsqrt_m r0,r0,r1,r2,r3,r12'),
])
def test_dcp_single_precision_canned_arithmetic(tmp_path, operation, macro):
    def bits(value):
        try: return struct.unpack('<I',struct.pack('<f',value))[0]
        except OverflowError: return 0xff800000 if value < 0 else 0x7f800000
    def value(raw): return struct.unpack('<f',struct.pack('<I',raw))[0]
    def flush_single(v): return math.copysign(0.,v) if 0 < abs(v) < 2.0**-126 else v
    values=[0.,-0.,1.,-1.,1.25,2.5,2.0**-126,2.0**-149,2.0**127,math.inf,-math.inf,math.nan,1+2.0**-23,1-2.0**-24]
    pairs=[(a,b) for a in values for b in values]
    data=','.join('{0x%x,0x%x}'%(bits(a),bits(b)) for a,b in pairs)
    engine,image=run(tmp_path,f'for(unsigned i=0;i<{len(pairs)};i++) results[i]=calculate(inputs[i][0],inputs[i][1]);',
        arithmetic_assembly().replace('OPERATION',macro),declarations=f'''
extern u32 calculate(u32,u32); const u32 inputs[][2]={{{data}}}; volatile u32 results[{len(pairs)}];
''')
    with engine:
        assert finish(engine,budget=100000) == Stop.BREAKPOINT
        address=ELFFile(BytesIO(image.read_bytes())).get_section_by_name('.symtab').get_symbol_by_name('results')[0]['st_value']
        actual=struct.unpack('<'+'I'*len(pairs),engine.peek(address,len(pairs)*4))
        for (a,b),raw in zip(pairs,actual):
            a,b=flush_single(a),flush_single(b)
            if operation=='add': expected=a+b
            elif operation=='sub': expected=a-b
            elif operation=='mul': expected=a*b
            elif operation=='sqrt': expected=math.sqrt(a) if a>=0 else math.nan
            elif b==0: expected=math.nan if a==0 or math.isnan(a) else math.copysign(math.inf,math.copysign(1,a)*math.copysign(1,b))
            else: expected=a/b
            if math.isnan(expected): assert math.isnan(value(raw))
            else:
                expected_bits=bits(expected)
                if expected_bits & 0x7f800000 == 0: expected_bits &= 0x80000000
                assert raw==expected_bits, (operation,a,b,hex(raw),hex(expected_bits))


def test_rcp_canary_state_sequence_and_flags(tmp_path):
    engine, _ = run(tmp_path, r'''
 u32 a=0x89abcdef, b=0x12345678, value;
 __asm volatile("mrc2 p7,#1,%0,c0,c0,#0":"=r"(value)); R(0x20081000)=value;
 __asm volatile("mcrr2 p7,#8,%0,%1,c0"::"r"(a),"r"(b));
 __asm volatile("mcrr2 p7,#8,%0,%1,c1"::"r"(a),"r"(b));
 __asm volatile("mrc2 p7,#1,pc,c0,c0,#0\nmrs %0,apsr":"=r"(value)::"cc"); R(0x20081004)=value;
 __asm volatile("mrc2 p7,#0,%0,c2,c3,#1":"=r"(value)); R(0x20081008)=value;
 __asm volatile("mcr2 p7,#0,%0,c2,c3,#1"::"r"(value));
 __asm volatile("mcr2 p7,#4,r0,c15,c15,#0\nmcr2 p7,#5,r0,c15,c15,#1\nmcr2 p7,#5,r0,c0,c0,#1");
 __asm volatile("mrc2 p7,#2,%0,c0,c0,#0":"=r"(value)); R(0x2008100c)=value;
 __asm volatile("mrc2 p7,#2,%0,c0,c0,#0":"=r"(value)); R(0x20081010)=value;
''')
    with engine:
        assert finish(engine) == Stop.BREAKPOINT
        assert u32(engine, 0x20081000) == 0x00c300c3
        assert u32(engine, 0x20081004) & 0xf0000000 == 0xa0000000
        salt, tag = 0x1234567889abcdef, 0x23
        expected = ((((tag | ((~tag & 255)<<8) | (tag<<16)) & (0xff0000 | ((salt>>24)&0xffff))) ^ salt) << 8) & 0xffffffff
        assert u32(engine, 0x20081008) == expected
        # Independent DS-4 table-119/LFSR golden sequence for seed 0x123456.
        assert [u32(engine,0x2008100c),u32(engine,0x20081010)] == [205,211]
        before = engine.peek(0x20081000, 20)
        engine.reset()
        assert finish(engine) == Stop.BREAKPOINT
        assert engine.peek(0x20081000, 20) == before


@pytest.mark.parametrize('bad', [
    'mcrr2 p7,#8,r0,r1,c0',  # double salt initialization
    'mcr2 p7,#0,r0,c0,c0,#1',  # mismatched canary
    'mcr2 p7,#1,r0,c0,c0,#0',  # invalid boolean
    'mcrr2 p7,#7,r0,r1,c0',  # unequal integers
    'mcr2 p7,#5,r0,c0,c1,#1',  # incorrect sequence
])
def test_rcp_failure_latches_nmi_without_usagefault(tmp_path, bad):
    engine, _ = run(tmp_path, '__asm volatile("movs r0,#0\\nmovs r1,#1\\nmcrr2 p7,#8,r0,r1,c0\\n'+bad+'":::"r0","r1");', r'''
.global nmi
.type nmi,%function
.thumb_func
nmi:
 ldr r0,=0x20081000
 mrs r1,ipsr
 str r1,[r0]
 bkpt #0
1: b 1b
''', '[2]=(u32)nmi,', 'void nmi(void);')
    with engine:
        assert finish(engine) == Stop.BREAKPOINT
        assert u32(engine, 0x20081000) == 2
        assert u32(engine, 0xe000ed28) == 0


def test_rcp_valid_assertions_and_fault_latch(tmp_path):
    engine, _ = run(tmp_path, r'''
 u32 a=0xa500a500,b=0x00c300c3;
 __asm volatile("mcrr2 p7,#8,%0,%1,c0"::"r"(a),"r"(b));
 __asm volatile("mcr2 p7,#1,%0,c0,c0,#0\nmcr2 p7,#2,%0,c0,c0,#0"::"r"(a));
 __asm volatile("mcr2 p7,#3,%0,c0,c0,#1"::"r"(b));
 __asm volatile("mcrr2 p7,#0,%0,%1,c8\nmcrr2 p7,#2,%0,%1,c0"::"r"(a),"r"(b));
 __asm volatile("mcrr2 p7,#1,%0,%0,c0\nmcrr2 p7,#7,%0,%0,c0"::"r"(a));
 __asm volatile("mcrr2 p7,#3,%0,%1,c8\nmcrr2 p7,#4,%0,%1,c0"::"r"(a),"r"(0));
 __asm volatile("mcrr2 p7,#5,%0,%1,c8"::"r"(b),"r"(0));
 __asm volatile("mcrr2 p7,#6,%0,%1,c8"::"r"(0x12345678),"r"(0x12345678^0x96009600));
 /* Bad boolean triggers NMI; its next RCP instruction must stall. */
 __asm volatile("mcr2 p7,#1,%0,c0,c0,#0"::"r"(0));
''', r'''
.global nmi
.type nmi,%function
.thumb_func
nmi:
 mrc2 p7,#1,r0,c0,c0,#0
 bkpt #0
''', '[2]=(u32)nmi,', 'void nmi(void);')
    with engine, pytest.raises(SimulationError,match='latched integrity fault'):
        finish(engine)
