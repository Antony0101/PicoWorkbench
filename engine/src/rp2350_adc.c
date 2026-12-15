/* RP2350A DS-4 section 12.4: manual 12-bit inputs, 48 MHz functional ADC.
 * Eight FIFO entries, 96-clock conversions, Q16.8 pacing and IRQ35.
 * Analogue settling/noise/calibration and DMA transfers are outside this model. */
#include "rp2350_adc.h"
#include <stdlib.h>
#include <string.h>

#define ADC_HZ 48000000u
struct rp2350_adc_state {
    uint32_t cs, result, fcs, div, inte, intf;
    uint16_t input[5], fifo[8], sample;
    unsigned head, count, fraction;
    uint64_t cycles, last_ns, remainder, complete, start, last_start;
    bool clock;
};

static unsigned raw(struct rp2350_adc_state *p) { return p->count >= ((p->fcs >> 24) & 15); }
bool sim_rp2350_adc_irq(sim_t *s) {
    struct rp2350_adc_state *p = s->rp2350_adc;
    return (raw(p) & p->inte) | p->intf;
}
unsigned sim_rp2350_adc_dreq(sim_t *s) {
    struct rp2350_adc_state *p = s->rp2350_adc;
    return (p->fcs & 8) && raw(p) ? p->count : 0;
}
static void begin(sim_t *s, uint64_t at) {
    struct rp2350_adc_state *p = s->rp2350_adc;
    unsigned channel = (p->cs >> 12) & 15;
    if (channel == 4) {
        if (!(p->cs & 2)) { sim_fail(s, "RP2350 ADC temperature input requires TS_EN"); return; }
    } else if ((s->ctrl[26 + channel] & 31) != 31 || (s->ctrl[26 + channel] & 0xc000) ||
               (s->pads[26 + channel] & 0x14c)) {
        sim_fail(s, "RP2350 ADC%u requires GPIO%u NULL mux, isolation removed, digital input/pulls disabled", channel, 26 + channel); return;
    }
    p->sample = p->input[channel];
    p->last_start = at; p->complete = at + 96; p->start = 0;
}
void sim_rp2350_adc_advance(sim_t *s) {
    struct rp2350_adc_state *p = s->rp2350_adc;
    if (!p) return;
    if (p->clock) {
        __uint128_t elapsed = (__uint128_t)(s->now - p->last_ns) * ADC_HZ + p->remainder;
        p->cycles += (uint64_t)(elapsed / 1000000000u);
        p->remainder = (uint64_t)(elapsed % 1000000000u);
    }
    p->last_ns = s->now;
    while ((p->complete && p->complete <= p->cycles) || (p->start && p->start <= p->cycles)) {
        if (p->complete && p->complete <= p->cycles) {
            p->complete = 0; p->result = p->sample;
            if (p->fcs & 1) {
                if (p->count == 8) p->fcs |= 0x800;
                else { p->fifo[(p->head + p->count++) % 8] = p->fcs & 2 ? p->sample >> 4 : p->sample; }
            }
            unsigned robin = (p->cs >> 16) & 31, channel = (p->cs >> 12) & 15;
            if (robin) {
                do { channel = (channel + 1) % 5; } while (!(robin & (1u << channel)));
                p->cs = (p->cs & ~0xf000u) | channel << 12;
            }
            if (p->cs & 8) {
                uint32_t interval = p->div + 256;
                if (interval < 96 * 256) interval = 96 * 256;
                interval += p->fraction; p->fraction = interval & 255;
                p->start = p->last_start + (interval >> 8);
            }
        }
        if (p->start && p->start <= p->cycles) {
            begin(s, p->start);
            if (s->reason == SIM_FAULT) { p->start = 0; break; }
        }
    }
}
void sim_rp2350_adc_clock(sim_t *s, bool enabled) {
    sim_rp2350_adc_advance(s); s->rp2350_adc->clock = enabled;
}
uint64_t sim_rp2350_adc_next(sim_t *s, uint64_t next) {
    struct rp2350_adc_state *p = s->rp2350_adc;
    uint64_t due = p->complete ? p->complete : p->start;
    if (!p->clock || !due) return next;
    __uint128_t ns = ((__uint128_t)(due - p->cycles) * 1000000000u - p->remainder + ADC_HZ - 1) / ADC_HZ + s->now;
    return ns < next ? (uint64_t)ns : next;
}
int sim_rp2350_adc_reset(sim_t *s, bool clear_inputs) {
    if (!s->rp2350_adc) s->rp2350_adc = calloc(1, sizeof(*s->rp2350_adc));
    if (!s->rp2350_adc) return sim_fail(s, "Cannot allocate RP2350 ADC state");
    struct rp2350_adc_state *p = s->rp2350_adc;
    uint16_t input[5]; memcpy(input, p->input, sizeof(input)); bool clock = p->clock;
    memset(p, 0, sizeof(*p)); p->last_ns = s->now; p->clock = clock;
    if (!clear_inputs) memcpy(p->input, input, sizeof(input));
    return 0;
}
void sim_rp2350_adc_close(sim_t *s) { free(s->rp2350_adc); s->rp2350_adc = NULL; }
void sim_rp2350_adc_input(sim_t *s, unsigned channel, unsigned value) { s->rp2350_adc->input[channel] = value; }
uint32_t sim_rp2350_adc_read(sim_t *s, uint32_t off, bool peek, bool *available) {
    struct rp2350_adc_state *p = s->rp2350_adc;
    *available = true;
    switch (off) {
    case 0: return p->cs | ((p->cs & 1) && p->clock && !p->complete ? 256 : 0);
    case 4: return p->result;
    case 8: return p->fcs | p->count << 16 | (!p->count ? 256 : 0) | (p->count == 8 ? 512 : 0);
    case 12: {
        uint32_t value = p->count ? p->fifo[p->head] : 0;
        if (!peek) {
            if (p->count) { p->head = (p->head + 1) % 8; p->count--; }
            else p->fcs |= 0x400;
        }
        return value;
    }
    case 16: return p->div;
    case 20: return raw(p);
    case 24: return p->inte;
    case 28: return p->intf;
    case 32: return (raw(p) & p->inte) | p->intf;
    default: *available = false; return 0;
    }
}
bool sim_rp2350_adc_write(sim_t *s, uint32_t off, uint32_t value, unsigned alias) {
    struct rp2350_adc_state *p = s->rp2350_adc;
    switch (off) {
    case 0: {
        uint32_t v = atomic_value(p->cs, value, alias) & 0x1fff00f;
        if (((v >> 12) & 15) > 4 || (v & 0x1e00000)) {
            sim_fail(s, "RP2350A ADC supports inputs 0-4 and a five-channel round-robin mask"); return true;
        }
        bool once = v & 4, was_enabled = p->cs & 1;
        p->cs = v & ~4u;
        if (!(v & 1)) p->complete = p->start = 0;
        else {
            if (!(v & 8)) p->start = 0;
            if ((once || (v & 8)) && !p->complete && !p->start) {
                if (!p->clock) { sim_fail(s, "RP2350 ADC conversion requires enabled 48 MHz clk_adc"); return true; }
                if (!was_enabled) p->fraction = 0;
                begin(s, p->cycles);
            }
        }
        return true;
    }
    case 8:
        p->fcs = (atomic_value(p->fcs, value, alias) & 0xf00000f) | (p->fcs & 0xc00 & ~value);
        return true;
    case 16: p->div = atomic_value(p->div, value, alias) & 0xffffff; p->fraction = 0; return true;
    case 24: p->inte = atomic_value(p->inte, value, alias) & 1; return true;
    case 28: p->intf = atomic_value(p->intf, value, alias) & 1; return true;
    case 4: case 12: case 20: case 32: return true;
    default: return false;
    }
}
