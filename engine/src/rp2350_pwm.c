/* RP2350 PWM functional clock model, pinned DS-4 section 12.5 / SDK 2.2.0.
 * Each slice has independent Q8.4 division and double-buffered TOP/CC.
 * Clocking follows the configured virtual system clock; external B gating,
 * phase advance/retard and DMA handoffs are explicit later capabilities. */
#include "rp2350_pwm.h"
#include "m33.h"
#include <stdlib.h>
#include <string.h>

typedef struct {
    uint32_t csr, div, ctr, cc, top, active_cc, active_top, fraction;
    bool down;
} slice_t;
struct rp2350_pwm_state {
    slice_t slice[12];
    uint32_t intr, inte[2], intf[2], output;
    uint64_t cycles;
};
static uint64_t cycles(sim_t *s) {
    return (uint64_t)(((__uint128_t)s->now * s->hz + s->remainder) / 1000000000u);
}
static uint32_t divisor(slice_t *p) { return p->div ? p->div : 4096; }
static uint32_t period(slice_t *p) { return (p->active_top + 1) * (p->csr & 2 ? 2 : 1); }
static uint32_t position(slice_t *p) {
    return p->down && (p->csr & 2) ? period(p) - 1 - p->ctr : p->ctr;
}
static void outputs(sim_t *s) {
    struct rp2350_pwm_state *p = s->rp2350_pwm;
    uint32_t output = 0;
    for (unsigned i = 0; i < 12; i++) {
        slice_t *v = &p->slice[i];
        unsigned a = (v->ctr < (v->active_cc & 65535)) ^ !!(v->csr & 4);
        unsigned b = (v->ctr < (v->active_cc >> 16)) ^ !!(v->csr & 8);
        output |= (a | b << 1) << (i * 2);
    }
    if (p->output != output) { p->output = output; sim_rp2350_gpio_resolve(s); }
    for (unsigned i = 0; i < 2; i++) sim_m33_set_irq(s, 8 + i, !!((p->intr & p->inte[i]) | p->intf[i]));
}
void sim_rp2350_pwm_advance(sim_t *s) {
    struct rp2350_pwm_state *p = s->rp2350_pwm;
    if (!p) return;
    uint64_t now = cycles(s), elapsed = now - p->cycles;
    p->cycles = now;
    for (unsigned i = 0; i < 12; i++) {
        slice_t *v = &p->slice[i];
        if (!(v->csr & 1) || !elapsed) continue;
        __uint128_t phase = (__uint128_t)elapsed * 16 + v->fraction;
        uint64_t steps = (uint64_t)(phase / divisor(v));
        v->fraction = (uint32_t)(phase % divisor(v));
        uint32_t pos = position(v), length = period(v);
        if (steps >= length - pos) {
            steps -= length - pos;
            p->intr |= 1u << i;
            v->active_cc = v->cc; v->active_top = v->top;
            length = period(v);
            sim_dma_pulse(s, 32 + i, 1 + steps / length);
            pos = (uint32_t)(steps % length);
        } else pos += (uint32_t)steps;
        v->down = (v->csr & 2) && pos > v->active_top;
        v->ctr = v->down ? length - 1 - pos : pos;
    }
    outputs(s);
}
uint64_t sim_rp2350_pwm_next(sim_t *s, uint64_t next) {
    struct rp2350_pwm_state *p = s->rp2350_pwm;
    if (!p) return next;
    for (unsigned i = 0; i < 12; i++) {
        slice_t *v = &p->slice[i];
        if (!(v->csr & 1)) continue;
        uint32_t pos = position(v), length = period(v), steps = length - pos;
        for (unsigned channel = 0; channel < 2; channel++) {
            uint32_t cc = (v->active_cc >> (channel * 16)) & 65535;
            if (!cc || cc > v->active_top) continue;
            if (cc > pos && cc - pos < steps) steps = cc - pos;
            uint32_t falling = length - cc;
            if ((v->csr & 2) && falling > pos && falling - pos < steps) steps = falling - pos;
        }
        uint64_t clocks = ((uint64_t)steps * divisor(v) - v->fraction + 15) / 16;
        __uint128_t due = ((__uint128_t)(p->cycles + clocks) * 1000000000u + s->hz - 1) / s->hz;
        if (due < next) next = (uint64_t)due;
    }
    return next;
}
int sim_rp2350_pwm_reset(sim_t *s) {
    if (!s->rp2350_pwm) s->rp2350_pwm = calloc(1, sizeof(*s->rp2350_pwm));
    if (!s->rp2350_pwm) return sim_fail(s, "Cannot allocate RP2350 PWM state");
    memset(s->rp2350_pwm, 0, sizeof(*s->rp2350_pwm));
    for (unsigned i = 0; i < 12; i++) {
        slice_t *p = &s->rp2350_pwm->slice[i];
        p->div = 16; p->top = p->active_top = 65535;
    }
    s->rp2350_pwm->cycles = cycles(s); outputs(s); sim_rp2350_gpio_resolve(s);
    return 0;
}
void sim_rp2350_pwm_close(sim_t *s) { free(s->rp2350_pwm); s->rp2350_pwm = NULL; }
unsigned sim_rp2350_pwm_pin(sim_t *s, unsigned pin) {
    return s->rp2350_pwm ? (s->rp2350_pwm->output >> (2 * ((pin >> 1) & 7) + (pin & 1))) & 1 : 0;
}
uint32_t sim_rp2350_pwm_read(sim_t *s, uint32_t off, bool *available) {
    struct rp2350_pwm_state *p = s->rp2350_pwm;
    *available = true;
    if (off < 0xf0) {
        slice_t *v = &p->slice[off / 20];
        switch (off % 20) {
        case 0: return v->csr;
        case 4: return v->div;
        case 8: return v->ctr;
        case 12: return v->cc;
        case 16: return v->top;
        }
    } else if (off == 0xf0) {
        uint32_t en = 0; for (unsigned i = 0; i < 12; i++) en |= (p->slice[i].csr & 1) << i;
        return en;
    } else if (off == 0xf4) return p->intr;
    else if (off >= 0xf8 && off <= 0x10c) {
        unsigned index = (off - 0xf8) / 12, reg = (off - 0xf8) % 12;
        if (!reg) return p->inte[index];
        if (reg == 4) return p->intf[index];
        if (reg == 8) return (p->intr & p->inte[index]) | p->intf[index];
    }
    *available = false; return 0;
}
static bool configure(sim_t *s, slice_t *v, uint32_t csr) {
    if (csr & ~15u) { sim_fail(s, "RP2350 PWM external B clock/gating and phase advance/retard are unsupported"); return false; }
    if (!(csr & 1) && v->ctr > v->top) {
        sim_fail(s, "RP2350 PWM disabling with buffered TOP below counter is unsupported"); return false;
    }
    if ((v->csr ^ csr) & 2) v->down = false;
    if (!(csr & 1)) { v->active_cc = v->cc; v->active_top = v->top; }
    v->csr = csr; return true;
}
bool sim_rp2350_pwm_write(sim_t *s, uint32_t off, uint32_t value, unsigned alias) {
    struct rp2350_pwm_state *p = s->rp2350_pwm;
    if (off < 0xf0) {
        slice_t *v = &p->slice[off / 20];
        switch (off % 20) {
        case 0: configure(s, v, atomic_value(v->csr, value, alias)); break;
        case 4: {
            uint32_t div = atomic_value(v->div, value, alias) & 4095;
            if (div && div < 16) { sim_fail(s, "RP2350 PWM divider requires INT>=1, or INT=FRAC=0 for divide-by-256"); break; }
            v->div = div; v->fraction = 0; break;
        }
        case 8: {
            uint32_t ctr = atomic_value(v->ctr, value, alias) & 65535;
            if (ctr > v->active_top) { sim_fail(s, "RP2350 PWM counter writes above active TOP are unsupported"); break; }
            v->ctr = ctr; break;
        }
        case 12: v->cc = atomic_value(v->cc, value, alias); if (!(v->csr & 1)) v->active_cc = v->cc; break;
        case 16: {
            uint32_t top = atomic_value(v->top, value, alias) & 65535;
            if (!(v->csr & 1) && v->ctr > top) { sim_fail(s, "RP2350 PWM disabled TOP below counter is unsupported"); break; }
            v->top = top; if (!(v->csr & 1)) v->active_top = top; break;
        }
        default: return false;
        }
    } else if (off == 0xf0) {
        for (unsigned i = 0; i < 12; i++) {
            slice_t *v = &p->slice[i];
            uint32_t bit = atomic_value(v->csr & 1, (value >> i) & 1, alias);
            if (!configure(s, v, (v->csr & ~1u) | bit)) break;
        }
    } else if (off == 0xf4) p->intr &= ~(value & 4095);
    else if (off == 0x100 || off == 0x10c) return true; /* read-only masked status */
    else if (off >= 0xf8 && off <= 0x10c && (off - 0xf8) % 12 != 8) {
        unsigned index = (off - 0xf8) / 12, reg = (off - 0xf8) % 12;
        uint32_t *dest = reg ? &p->intf[index] : &p->inte[index];
        *dest = atomic_value(*dest, value, alias) & 4095;
    } else return false;
    outputs(s); return true;
}
void sim_rp2350_pwm_snapshot(sim_t *s, unsigned slice, sim_pwm_snapshot_v2_t *out) {
    slice_t *v = &s->rp2350_pwm->slice[slice];
    out->available = 1; out->csr = v->csr; out->div = v->div;
    out->ctr = v->ctr; out->cc = v->cc; out->top = v->top;
}
