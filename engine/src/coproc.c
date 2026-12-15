/* RP2350 GPIOC, DCP canned arithmetic and Secure RCP functional model.
 * Reference: RP-008373-DS-4 section 3.6 and pinned Pico SDK 2.2.0.
 * DCP intermediates/save words are model-defined where the public specification
 * gives only an outline. Reciprocal seeds use integer approximations, not an
 * undocumented silicon lookup table. No host floating-point environment is used.
 */
#include "coproc.h"
#include "rp2350.h"
#include <limits.h>
#include <string.h>

#define SIGN 8u
#define ZERO 4u
#define INF 2u
#define NAN_FLAG 1u
#define ENGAGED 0x100u
#define ONE (UINT64_C(1) << 62)
#define TRUE_VALUE 0xa500a500u
#define FALSE_VALUE 0x00c300c3u

enum kind { MCR, MRC, MCRR, MRRC, CDP, INVALID };
typedef struct {
    enum kind kind;
    unsigned cp, op, op2, n, m, t, t2, d;
    bool peek;
} instruction_t;
static const int registers[16] = {UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8,
    UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11, UC_ARM_REG_R12,
    UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC};

static instruction_t decode(uint16_t a, uint16_t b) {
    instruction_t i = {.kind = INVALID, .cp = (b >> 8) & 15, .m = b & 15,
                       .peek = (a & 0x1000) != 0};
    if ((a & 0xefe0) == 0xec40) {
        i.kind = a & 16 ? MRRC : MCRR; i.op = (b >> 4) & 15;
        i.t = b >> 12; i.t2 = a & 15;
    } else if ((a & 0xef00) == 0xee00) {
        i.op2 = (b >> 5) & 7; i.n = a & 15;
        if (b & 16) { i.kind = a & 16 ? MRC : MCR; i.op = (a >> 5) & 7; i.t = b >> 12; }
        else { i.kind = CDP; i.op = (a >> 4) & 15; i.d = b >> 12; }
    }
    return i;
}
static uint32_t read_reg(sim_t *s, unsigned n) {
    uint32_t value = 0; uc_reg_read(s->cpu, registers[n], &value); return value;
}
static void read_result(sim_t *s, unsigned n, uint32_t value) {
    if (n == 15) {
        uint32_t xpsr = 0; uc_reg_read(s->cpu, UC_ARM_REG_XPSR, &xpsr);
        xpsr = (xpsr & 0x0fffffffu) | (value & 0xf0000000u);
        uc_reg_write(s->cpu, UC_ARM_REG_XPSR, &xpsr);
    } else uc_reg_write(s->cpu, registers[n], &value);
}
static int unsupported(sim_t *s, instruction_t i) {
    sim_fail(s, "RP2350 unsupported coprocessor CP%u instruction (kind %u op %u/%u c%u,c%u)",
             i.cp, i.kind, i.op, i.op2, i.n, i.m);
    return 0;
}

static int gpio(sim_t *s, instruction_t i, uint32_t a, uint32_t b) {
    bool pair = i.kind == MCRR || i.kind == MRRC;
    if (i.peek || (i.kind != MCR && i.kind != MRC && !pair) || i.n || i.op2) return unsupported(s, i);
    unsigned group = i.m >> 2, high = i.m & 3;
    if (group > 2 || high > 1 || (pair && high)) return unsupported(s, i);
    if (i.kind == MRC || i.kind == MRRC) {
        if (i.op) return unsupported(s, i);
        uint32_t value = (group == 0 ? s->out : group == 1 ? s->oe : sim_rp2350_gpio_sample(s)) &
                         sim_rp2350_gpio_mask(s,0xd0000000u,0,false);
        read_result(s, i.t, high ? 0 : value);
        if (pair) read_result(s, i.t2, 0);
        return 1;
    }
    if (group == 2) return unsupported(s, i);
    unsigned operation = i.op & 3;
    if ((!pair && i.op >= 4) || (pair && i.op >= 4 && i.op < 8)) {
        if (high || (!pair && i.op == 4) || a >= 30) {
            sim_fail(s, "RP2350A GPIO coprocessor pin %u is outside the 30-GPIO profile", a); return 0;
        }
        uint32_t bit = 1u << a;
        if (operation == 0) operation = b & 1 ? 2 : 3;
        a = !pair || (b & 1) || !(i.op & 3) ? bit : 0;
    } else if (pair && i.op >= 8 && i.op < 12) {
        if (b > 1) { sim_fail(s, "RP2350 GPIO coprocessor register index %u is reserved", b); return 0; }
        high = b;
    } else if (i.op > 3) return unsupported(s, i);
    else if (pair && b) {
        sim_fail(s, "RP2350A GPIO coprocessor high-bank outputs are outside the 30-GPIO profile"); return 0;
    }
    if (high) {
        if (a) { sim_fail(s, "RP2350A GPIO coprocessor high-bank outputs are outside the 30-GPIO profile"); return 0; }
        return 1;
    }
    static const unsigned offsets[4] = {0, 0x18, 8, 0x10};
    return sim_rp2350_write(s, 0xd0000000u + (group ? 0x30 : 0x10) + offsets[operation], a);
}

static uint64_t jam(uint64_t a, unsigned shift) {
    if (!shift) return a;
    return shift >= 64 ? a != 0 : (a >> shift) | ((a << (64 - shift)) != 0);
}
static void unpack(uint64_t bits, bool single, uint64_t *m, int32_t *e, uint32_t *f) {
    unsigned width = single ? 23 : 52, bias = single ? 127 : 1023, all = single ? 255 : 2047;
    uint32_t exp = (bits >> width) & all;
    uint64_t fraction = bits & ((UINT64_C(1) << width) - 1);
    *f = ((bits >> (single ? 31 : 63)) ? SIGN : 0) |
         (!exp ? ZERO : exp == all ? (fraction ? NAN_FLAG : INF) : 0);
    *e = (int32_t)exp - (int32_t)bias;
    *m = ONE | (fraction << (62 - width));
}
static void norm(dcp_t *d) {
    if (!d->xm) { d->xf |= ZERO; return; }
    if (d->xm >> 63) { d->xm = jam(d->xm, 1); d->xe++; }
    else {
        unsigned shift = (unsigned)__builtin_clzll(d->xm) - 1;
        d->xm <<= shift; d->xe -= (int32_t)shift;
    }
}
static void round_x(dcp_t *d, unsigned precision) {
    norm(d);
    /* Round at the destination's subnormal quantum before flushing its tiny
     * results. A tie immediately below the minimum normal can round up. */
    int32_t minimum = precision == 53 ? -1022 : precision == 24 ? -126 : INT32_MIN;
    if (d->xe < minimum) {
        int32_t tiny_precision = (int32_t)precision + d->xe - minimum;
        precision = tiny_precision > 0 ? (unsigned)tiny_precision : 1;
    }
    unsigned shift = 63 - precision;
    uint64_t half = UINT64_C(1) << (shift - 1), mask = (half << 1) - 1, rest = d->xm & mask;
    uint64_t value = d->xm >> shift;
    if (rest > half || (rest == half && (value & 1))) value++;
    d->xm = value << shift;
    norm(d);
}
static uint64_t pack(dcp_t *d, bool single) {
    unsigned width = single ? 23 : 52, bias = single ? 127 : 1023, all = single ? 255 : 2047;
    uint64_t sign = (uint64_t)!!(d->xf & SIGN) << (single ? 31 : 63);
    if (d->xf & NAN_FLAG) return ((uint64_t)all << width) | (UINT64_C(1) << (width - 1));
    if (d->xf & INF) return sign | ((uint64_t)all << width);
    if ((d->xf & ZERO) || !d->xm || d->xe < 1 - (int32_t)bias) return sign;
    if (d->xe >= (int32_t)all - (int32_t)bias) return sign | ((uint64_t)all << width);
    return sign | ((uint64_t)(d->xe + (int32_t)bias) << width) |
           ((d->xm >> (62 - width)) & ((UINT64_C(1) << width) - 1));
}
static void engage(dcp_t *d) { d->status |= ENGAGED; }
static void result_engaged(dcp_t *d, instruction_t i, bool middle) {
    if (!i.peek) { if (middle) engage(d); else d->status &= ~ENGAGED; }
}
static int magnitude(dcp_t *d) {
    if ((d->xf & ZERO) && (d->yf & ZERO)) return 0;
    if (d->xf & ZERO) return -1;
    if (d->yf & ZERO) return 1;
    if ((d->xf & INF) && (d->yf & INF)) return 0;
    if (d->xf & INF) return 1;
    if (d->yf & INF) return -1;
    if (d->xe != d->ye) return d->xe > d->ye ? 1 : -1;
    return d->xm == d->ym ? 0 : d->xm > d->ym ? 1 : -1;
}
static uint32_t compare(dcp_t *d) {
    uint32_t flags = d->status & ENGAGED ? 0x80000000u : 0;
    if ((d->xf | d->yf) & NAN_FLAG) return flags | 0x10000000u;
    int cmp = magnitude(d);
    if ((d->xf & ZERO) && (d->yf & ZERO)) cmp = 0;
    else if ((d->xf ^ d->yf) & SIGN) cmp = d->xf & SIGN ? -1 : 1;
    else if (d->xf & SIGN) cmp = -cmp;
    return flags | (cmp == 0 ? 0x40000000u : 0) | (cmp >= 0 ? 0x20000000u : 0);
}
static void add(dcp_t *d, bool subtract) {
    uint32_t xf = d->xf, yf = d->yf ^ (subtract ? SIGN : 0);
    if ((xf | yf) & NAN_FLAG || ((xf & yf & INF) && ((xf ^ yf) & SIGN))) {
        d->xf = NAN_FLAG; return;
    }
    if ((xf | yf) & INF) { d->xf = xf & INF ? xf : yf; return; }
    int32_t exponent = d->xe > d->ye ? d->xe : d->ye;
    uint64_t x = xf & ZERO ? 0 : jam(d->xm, (unsigned)(exponent - d->xe));
    uint64_t y = yf & ZERO ? 0 : jam(d->ym, (unsigned)(exponent - d->ye));
    __int128 sum = (xf & SIGN ? -(__int128)x : (__int128)x) + (yf & SIGN ? -(__int128)y : (__int128)y);
    d->xm = (uint64_t)(sum < 0 ? -sum : sum); d->xe = exponent;
    d->xf = sum < 0 ? SIGN : sum ? 0 : ZERO | (xf & yf & SIGN);
}
static void product_flags(dcp_t *d, bool division) {
    uint32_t x = d->xf, y = d->yf, sign = (x ^ y) & SIGN;
    if ((x | y) & NAN_FLAG || (division ? (x & y & (ZERO | INF)) != 0 :
        ((x & ZERO) && (y & INF)) || ((x & INF) && (y & ZERO)))) d->xf = NAN_FLAG;
    else if (division ? ((x & INF) || (y & ZERO)) : ((x | y) & INF)) d->xf = sign | INF;
    else if (division ? ((x & ZERO) || (y & INF)) : ((x | y) & ZERO)) d->xf = sign | ZERO;
    else d->xf = sign;
}
static uint64_t isqrt(uint64_t value) {
    uint64_t result = 0, bit = UINT64_C(1) << 62;
    while (bit > value) bit >>= 2;
    while (bit) {
        if (value >= result + bit) { value -= result + bit; result = (result >> 1) + bit; }
        else result >>= 1;
        bit >>= 2;
    }
    return result;
}
static int32_t sign14(uint32_t value) { return (int32_t)((value & 0x3fffu) ^ 0x2000u) - 0x2000; }

static int dcp(sim_t *s, dcp_t *d, instruction_t i, uint32_t a, uint32_t b) {
    uint64_t pair = a | (uint64_t)b << 32, out = 0;
    if (i.kind == MCRR && !i.peek) {
        if (i.op == 0 && i.m < 2) { if (i.m) d->ym = pair; else d->xm = pair; engage(d); }
        else if (i.op == 0 && i.m == 2) {
            d->xe = sign14(a); d->ye = sign14(b); d->xf = a >> 28;
            d->yf = b >> 28; d->status = (a >> 14) & 0x1ff;
        } else if (i.op == 1 && i.m < 3) {
            if (i.m == 2) {
                unpack(a, true, &d->xm, &d->xe, &d->xf); unpack(b, true, &d->ym, &d->ye, &d->yf);
            } else if (i.m) unpack(pair, false, &d->ym, &d->ye, &d->yf);
            else unpack(pair, false, &d->xm, &d->xe, &d->xf);
            engage(d);
        } else if (i.m == 0 && i.op >= 2 && i.op <= 5) {
            if (i.op == 2) d->xm = pair != 0;
            if (i.op == 3) { d->xm = pair | (d->xm & 1); d->xe += d->ye + 2; product_flags(d, false); }
            if (i.op == 4) { d->xm = pair; d->xe -= d->ye - 5; product_flags(d, true); }
            if (i.op == 5) { d->xm = pair; d->xe += 2; }
            engage(d);
        } else if ((i.m == 0 && i.op >= 6 && i.op <= 8) || (i.m == 2 && i.op == 9)) {
            /* IEEE encoding of 2^52 + 2^32: the low significand bits
             * represent whole integer units at this exponent. */
            const uint64_t base = UINT64_C(0x4330000100000000);
            unpack(base + ((i.op == 7) ? (uint64_t)(int64_t)(int32_t)a : i.op == 6 ? (uint64_t)a : 0),
                   false, &d->xm, &d->xe, &d->xf);
            if (i.op >= 8) unpack(i.op == 9 ? a : pair, i.op == 9, &d->xm, &d->xe, &d->xf);
            unpack(base, false, &d->ym, &d->ye, &d->yf); engage(d);
        } else if (i.m == 0 && i.op >= 10 && i.op <= 12) {
            d->xm = pair;
            if (i.op == 10) { d->xe += d->ye + 2; product_flags(d, false); }
            if (i.op == 11) { d->xe -= d->ye - 1; product_flags(d, true); }
            if (i.op == 12) d->xe++;
            engage(d);
        } else return unsupported(s, i);
        return 1;
    }
    if (i.kind == CDP && !i.peek && !i.n && !i.d) {
        if (!i.op && !i.m && !i.op2) memset(d, 0, sizeof(*d));
        else if (!i.op && i.m == 1 && !i.op2) {
            int32_t shift = d->xe - d->ye; if (shift < 0) shift = -shift;
            int cmp = magnitude(d);
            d->status = ENGAGED | (shift > 63 ? 63u : (unsigned)shift) | (cmp > 0 ? 0x40 : cmp < 0 ? 0x80 : 0);
        } else if (i.op == 1 && i.m == 1 && i.op2 < 2) { add(d, i.op2 == 1); engage(d); }
        else if (i.op == 2 && i.m == 1 && !i.op2) {
            if ((d->xf & SIGN) && !(d->xf & ZERO)) d->xf = NAN_FLAG;
            if (d->xe & 1) d->xm <<= 1;
            d->xe = (d->xe - (d->xe & 1)) / 2; engage(d);
        } else if (i.op == 8 && ((i.m == 2 && i.op2 < 2) || (!i.m && i.op2 >= 1 && i.op2 <= 3))) {
            if (i.m == 2 && !i.op2) norm(d);
            else if (i.m == 2) round_x(d, 24);
            else if (i.op2 == 1) round_x(d, 53);
            else {
                norm(d);
                if (d->xe >= 0 && d->xe < 63) {
                    unsigned shift = 62 - (unsigned)d->xe;
                    if (shift) {
                        if (i.op2 == 3) round_x(d, 63 - shift);
                        else {
                            uint64_t fraction = d->xm & ((UINT64_C(1) << shift) - 1);
                            bool below_bias = !(d->xf & SIGN) &&
                                (d->xe < 52 || (d->xe == 52 && d->xm < ONE + (UINT64_C(1) << 42)));
                            d->xm = (d->xm >> shift) << shift;
                            /* Integer conversions first add 2^52+2^32. Below
                             * that bias, truncation toward zero means rounding
                             * the biased positive value upward. */
                            if (fraction && below_bias) d->xm += UINT64_C(1) << shift;
                        }
                    }
                }
            }
            engage(d);
        } else return unsupported(s, i);
        return 1;
    }
    if (i.kind == MRRC) {
        bool middle = false;
        if (!i.op && i.m == 8) { out = d->xm; middle = true; }
        else if (!i.op && i.m == 9) out = d->ym;
        else if (!i.op && i.m == 10) {
            out = ((uint32_t)d->xe & 0x3fffu) | (uint64_t)d->status << 14 | (uint64_t)d->xf << 28 |
                  (uint64_t)((uint32_t)d->ye & 0x3fffu) << 32 | (uint64_t)d->yf << 60;
            if (!i.peek) d->status &= ~ENGAGED;
        } else if ((i.m == 4 || i.m == 5) && i.op < 16) {
            out = (i.m == 4 ? d->xm : d->ym) >> i.op; middle = true;
        } else if (i.m == 1 && i.op == 1) { out = (d->ym & 0xffffffff00000000ull) | (d->xm >> 32); middle = true; }
        else if (i.m == 1 && i.op == 2) {
            uint64_t divisor = d->ym >> 31;
            uint64_t estimate = divisor ? (UINT64_C(1) << 62) / divisor : INT32_MAX;
            if (estimate > INT32_MAX) estimate = INT32_MAX;
            out = (divisor << 32) | estimate; middle = true;
        } else if (i.m == 1 && i.op == 4) {
            uint64_t estimate = d->xm ? isqrt((uint64_t)(((__uint128_t)1 << 124) / d->xm)) : INT32_MAX;
            if (estimate > INT32_MAX) estimate = INT32_MAX;
            out = (d->xm & 0xffffffff00000000ull) | estimate; middle = true;
        } else if (!i.m && (i.op & 1) && i.op <= 11) out = pack(d, false);
        else return unsupported(s, i);
        if (i.m != 8 && i.m != 10) result_engaged(d, i, middle);
        read_result(s, i.t, (uint32_t)out); read_result(s, i.t2, (uint32_t)(out >> 32)); return 1;
    }
    if (i.kind == MRC && !i.op && !i.n) {
        if (!i.m && !i.op2) out = (uint32_t)d->xf << 28;
        else if (!i.m && i.op2 == 1) out = compare(d);
        else if (i.m == 2 && i.op2 <= 5) out = pack(d, true);
        else if (i.m == 3 && i.op2 <= 1) {
            bool negative = (d->xf & SIGN) != 0;
            __int128 value = 0;
            if (!(d->xf & ZERO)) {
                if (d->xe > 62 || (d->xf & INF)) value = (__int128)UINT64_MAX;
                else if (d->xe >= 0) value = d->xm >> (62 - (unsigned)d->xe);
                if (negative) value = -value;
                value -= (UINT64_C(1) << 52) + (UINT64_C(1) << 32);
            }
            if (d->xf & NAN_FLAG) value = 0;
            if (i.op2) out = value < 0 ? 0 : value > UINT32_MAX ? UINT32_MAX : (uint32_t)value;
            else out = value < INT32_MIN ? (uint32_t)INT32_MIN : value > INT32_MAX ? INT32_MAX : (uint32_t)value;
        } else return unsupported(s, i);
        result_engaged(d, i, false); read_result(s, i.t, (uint32_t)out); return 1;
    }
    return unsupported(s, i);
}

static bool boolean(uint32_t value) { return value == TRUE_VALUE || value == FALSE_VALUE; }
static uint32_t canary(uint64_t salt, unsigned tag) {
    uint32_t expanded = tag | ((~tag & 255u) << 8) | (tag << 16);
    expanded &= 0xff0000u | (uint32_t)((salt >> 24) & 0xffffu);
    return (expanded ^ (uint32_t)salt) << 8;
}
static uint8_t random_byte(coproc_t *c) {
    static const uint8_t xor_taps[8][6] = {
        {11,3,4,19,10,14}, {4,16,11,18,9,6}, {15,13,20,21,8,12}, {23,12,7,16,14,5},
        {4,19,17,0,18,7}, {7,5,2,18,11,1}, {14,21,19,6,16,13}, {7,17,6,16,13,8}};
    static const uint8_t majority[8][3] = {{1,2,9},{14,21,16},{7,22,9},{17,3,15},{18,11,3},{18,14,7},{4,14,6},{9,12,21}};
    uint32_t state = (uint32_t)(c->salt[0] >> 40), out = 0, next = 0;
    for (unsigned bit = 0; bit < 8; bit++) {
        unsigned x = 0, votes = 0;
        for (unsigned n = 0; n < 6; n++) x ^= (state >> xor_taps[bit][n]) & 1;
        for (unsigned n = 0; n < 3; n++) votes += (state >> majority[bit][n]) & 1;
        out |= (x ^ (votes >= 2)) << bit;
    }
    static const unsigned widths[4] = {8,7,5,4}, taps[4] = {0xb4,0x60,0x14,0xc};
    unsigned offset = 0;
    for (unsigned n = 0; n < 4; n++) {
        uint32_t mask = (1u << widths[n]) - 1, part = (state >> offset) & mask;
        unsigned feedback = !part || __builtin_parity(part & taps[n]);
        next |= (((part << 1) | feedback) & mask) << offset;
        offset += widths[n];
    }
    c->salt[0] = (c->salt[0] & 0xffffffffffull) | (uint64_t)next << 40;
    return (uint8_t)out;
}
static int rcp_fault(coproc_t *c) { c->rcp_faulted = true; return 2; }
static int rcp(sim_t *s, coproc_t *c, instruction_t i, uint32_t a, uint32_t b) {
    if (c->rcp_faulted) { sim_fail(s, "RP2350 RCP is stalled after a latched integrity fault; reset required"); return 0; }
    if (i.kind == MCRR && i.op == 8 && i.m < 2) {
        if (c->salt_valid[i.m]) return rcp_fault(c);
        c->salt[i.m] = a | (uint64_t)b << 32; c->salt_valid[i.m] = true; return 1;
    }
    if (i.kind == MRC && i.op == 1 && !i.n && !i.m && !i.op2) {
        read_result(s, i.t, c->salt_valid[0] ? TRUE_VALUE : FALSE_VALUE);
        if (!i.peek && c->salt_valid[0]) (void)random_byte(c);
        return 1;
    }
    if (!c->salt_valid[0]) return rcp_fault(c);
    if (i.kind == MRC && i.op == 2 && !i.n && !i.m && !i.op2) {
        read_result(s, i.t, random_byte(c)); return 1;
    }
    if (!i.peek) (void)random_byte(c); /* Functional timing omits the random stall. */
    unsigned tag = (i.n << 4) | i.m;
    bool valid = true;
    if ((i.kind == MRC || i.kind == MCR) && !i.op && i.op2 == 1) {
        uint32_t value = canary(c->salt[0], tag);
        if (i.kind == MRC) read_result(s, i.t, value); else valid = a == value;
    } else if (i.kind == MCR && !i.n && !i.m && ((i.op == 1 || i.op == 2) && !i.op2))
        valid = i.op == 1 ? boolean(a) : a == TRUE_VALUE;
    else if (i.kind == MCR && i.op == 3 && !i.n && !i.m && i.op2 == 1) valid = a == FALSE_VALUE;
    else if (i.kind == MCR && i.op == 4 && !i.op2) c->count = (uint8_t)tag;
    else if (i.kind == MCR && i.op == 5 && i.op2 == 1) { valid = c->count == tag; c->count++; }
    else if (i.kind == MCRR) {
        if (i.op == 0 && i.m == 8) valid = boolean(a) && boolean(b);
        else if (i.op == 1 && !i.m) valid = a == TRUE_VALUE && b == TRUE_VALUE;
        else if (i.op == 2 && !i.m) valid = boolean(a) && boolean(b) && (a == TRUE_VALUE || b == TRUE_VALUE);
        else if (i.op == 3 && i.m == 8) valid = boolean(a ^ b);
        else if (i.op == 4 && !i.m) valid = (a ^ b) == TRUE_VALUE;
        else if (i.op == 5 && i.m == 8) valid = (a ^ b) == FALSE_VALUE;
        else if (i.op == 6 && i.m == 8) valid = (a ^ b) == 0x96009600u;
        else if (i.op == 7 && !i.m) valid = a == b;
        else return unsupported(s, i);
    } else if (i.kind == CDP && !i.op && !i.n && !i.m && !i.d && i.op2 == 1) {
        c->rcp_faulted = true;
        sim_fail(s, "RP2350 RCP panic stalls execution; reset required"); return 0;
    } else return unsupported(s, i);
    return valid ? 1 : rcp_fault(c);
}

int sim_coproc_execute(sim_t *s, coproc_t *c, uint16_t first, uint16_t second) {
    instruction_t i = decode(first, second);
    if (i.kind == INVALID || (i.kind == MCR && i.t == 15) ||
        ((i.kind == MCRR || i.kind == MRRC) && (i.t == 15 || i.t2 == 15 ||
         (i.kind == MRRC && i.t == i.t2)))) return unsupported(s, i);
    uint32_t a = read_reg(s, i.t), b = read_reg(s, i.t2);
    if (i.cp == 0) return gpio(s, i, a, b);
    if (i.cp == 4) return dcp(s, &c->dcp, i, a, b);
    if (i.cp == 7) return rcp(s, c, i, a, b);
    return unsupported(s, i);
}
