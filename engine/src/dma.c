/* Functional RP2040 DMA: one arbitrated beat per root clock, no bus pipeline. */
#include "sim_internal.h"
#include "rp2350_adc.h"
#include <string.h>

#define READ_ERROR (1u << 30)
#define WRITE_ERROR (1u << 29)

static unsigned shift(sim_t *s) { return sim_is_rp2350(s) ? 2 : 0; }
static uint32_t channels(sim_t *s) { return (1u << s->target->caps.dma_channel_count) - 1; }
static uint32_t quiet(sim_t *s) { return 1u << (21 + shift(s)); }
static uint32_t control(sim_t *s, dma_channel_t *c) {
    return c->ctrl | (c->busy ? 1u << (24 + shift(s)) : 0) | c->errors | (c->errors ? 1u << 31 : 0);
}

static unsigned request(sim_t *s, dma_channel_t *c) { return (c->ctrl >> (15 + shift(s))) & 63; }

static unsigned available(sim_t *s, dma_channel_t *c) {
    unsigned dreq = request(s, c);
    if (dreq < s->target->caps.pio_count * 8) return sim_pio_dreq(s, dreq);
    unsigned spi_base = sim_is_rp2350(s) ? 24 : 16;
    if (dreq >= spi_base && dreq < spi_base + 4) {
        spi_t *b = &s->spi[(dreq - spi_base) / 2];
        if (!(b->cr1 & 2)) return 0;
        return dreq & 1 ? (b->dmacr & 1 ? b->count : 0) : !!(b->dmacr & 2);
    }
    if (sim_is_rp2350(s)) {
        if (dreq == 48) return sim_rp2350_adc_dreq(s);
        if (dreq >= 32 && dreq < 44) return c->credits;
        if (dreq >= 28 && dreq < 32) {
            uart_t *u = &s->uart[(dreq - 28) / 2];
            return dreq & 1 ? ((u->cr & 0x201) == 0x201 && (u->dmacr & 1) ? u->count : 0) :
                            ((u->cr & 0x101) == 0x101 && (u->dmacr & 2));
        }
        if (dreq >= 44 && dreq < 48) {
            i2c_t *b = &s->i2c[(dreq - 44) / 2];
            if (!b->enabled) return 0;
            return dreq & 1 ? ((b->dma_cr & 1) && b->count > b->dma_rdlr ? b->count : 0) : !!(b->dma_cr & 2);
        }
    }
    if (!sim_is_rp2350(s) && dreq == 36) {
        unsigned threshold = (s->adc_fcs >> 24) & 15;
        return (s->adc_fcs & 8) && s->adc_count >= threshold ? s->adc_count : 0;
    }
    if (dreq >= 59 && dreq <= 62) return c->credits;
    return dreq == 63;
}

static bool valid_config(sim_t *s, unsigned index) {
    dma_channel_t *c = &s->dma.channel[index];
    if (((c->ctrl >> 2) & 3) == 3 || (c->ctrl & (1u << (23 + shift(s))))) {
        sim_fail(s, "DMA%u: reserved transfer size or checksum sniffing is not implemented", index);
        return false;
    }
    unsigned dreq = request(s, c);
    if (!((sim_is_rp2350(s) ? dreq <= 48 : dreq < 20 || dreq == 36) || dreq >= 59)) {
        sim_fail(s, "DMA%u DREQ %u is not implemented (supported: target PIO/SPI/UART/PWM/I2C/ADC, DMA timers, permanent)", index, dreq);
        return false;
    }
    if (((c->ctrl >> (11 + shift(s))) & 15) >= s->target->caps.dma_channel_count) {
        sim_fail(s, "DMA%u CHAIN_TO selects an unavailable channel", index);
        return false;
    }
    return true;
}

static void trigger(sim_t *s, unsigned index, uint32_t value) {
    if (index >= s->target->caps.dma_channel_count) { sim_fail(s, "DMA chain selects an unavailable channel"); return; }
    dma_channel_t *c = &s->dma.channel[index];
    if (!value) {
        if (c->ctrl & quiet(s)) s->dma.intr |= 1u << index;
        return;
    }
    if (!(c->ctrl & 1) || !valid_config(s, index) || c->busy) return;
    c->remaining = c->reload & (sim_is_rp2350(s) ? 0x0fffffff : UINT32_MAX);
    c->credits = 0;
    c->busy = c->remaining != 0 || (sim_is_rp2350(s) && c->reload >> 28 == 15);
}

void sim_dma_reset(sim_t *s) {
    memset(&s->dma, 0, sizeof(s->dma)); s->dma.last = s->target->caps.dma_channel_count - 1;
    for (unsigned i = 0; i < 16; i++) s->dma.seccfg[i] = 3;
    for (unsigned i = 0; i < 4; i++) s->dma.secirq[i] = 3;
}
void sim_dma_pulse(sim_t *s, unsigned dreq, uint64_t count) {
    for (unsigned i = 0; i < s->target->caps.dma_channel_count; i++) {
        dma_channel_t *c = &s->dma.channel[i];
        if (!c->busy || request(s, c) != dreq) continue;
        c->credits = count >= 63 - c->credits ? 63 : c->credits + (uint32_t)count;
    }
}

uint32_t sim_dma_irq_levels(sim_t *s) {
    uint32_t levels = 0;
    for (unsigned line = 0; line < s->target->caps.dma_irq_count; line++)
        if ((s->dma.intr & s->dma.inte[line]) | s->dma.intf[line]) levels |= 1u << ((sim_is_rp2350(s) ? 10 : 11) + line);
    return levels;
}

static uint32_t increment(sim_t *s, uint32_t address, unsigned size, uint32_t ctrl, bool write) {
    bool inc = ctrl & (1u << (write ? (sim_is_rp2350(s) ? 6 : 5) : 4));
    bool rev = sim_is_rp2350(s) && (ctrl & (1u << (write ? 7 : 5)));
    uint32_t delta = rev ? (inc ? 0u - size : size * 2) : inc ? size : 0;
    unsigned ring = (ctrl >> (6 + shift(s))) & 15;
    if (ring && !!(ctrl & (1u << (10 + shift(s)))) == write) {
        uint32_t mask = (1u << ring) - 1;
        return (address & ~mask) | ((address + delta) & mask);
    }
    return address + delta;
}

static void bus_error(sim_t *s, unsigned index, uint32_t error) {
    dma_channel_t *c = &s->dma.channel[index];
    c->errors |= error; c->busy = false;
    s->dma.intr |= 1u << index;
}

static int choose(sim_t *s) {
    dma_t *d = &s->dma;
    uint32_t high = 0, low = 0;
    for (unsigned i = 0; i < s->target->caps.dma_channel_count; i++) {
        dma_channel_t *c = &d->channel[i];
        if (c->busy && (c->ctrl & 1) && available(s, c)) {
            if (c->ctrl & 2) high |= 1u << i; else low |= 1u << i;
        }
    }
    uint32_t candidates = high & ~d->served_high;
    if (!candidates) {
        d->served_high = 0;
        candidates = low ? low : high;
    }
    for (unsigned n = 1; n <= s->target->caps.dma_channel_count; n++) {
        unsigned i = (d->last + n) % s->target->caps.dma_channel_count;
        if (!(candidates & (1u << i))) continue;
        d->last = i;
        if (high & (1u << i)) d->served_high |= 1u << i;
        return (int)i;
    }
    return -1;
}

void sim_dma_advance(sim_t *s, uint64_t cycles) {
    if (!cycles || s->reason == SIM_FAULT) return;
    dma_t *d = &s->dma;
    for (unsigned t = 0; t < 4; t++) {
        unsigned x = d->timer[t] >> 16, y = d->timer[t] & 65535;
        if (!x || !y) continue;
        uint64_t part = d->phase[t] + (cycles % y) * x;
        uint64_t pulses = cycles / y > 63 ? 63 : (cycles / y) * x + part / y;
        d->phase[t] = part % y;
        for (unsigned i = 0; i < s->target->caps.dma_channel_count; i++) {
            dma_channel_t *c = &d->channel[i];
            if (!c->busy || request(s, c) != 59 + t) continue;
            uint64_t credits = c->credits + pulses;
            c->credits = credits > 63 ? 63 : (uint32_t)credits;
        }
    }
    if (s->request_pending) return; /* One native device handshake owns the bus. */
    int index = choose(s);
    if (index < 0) return;
    dma_channel_t *c = &d->channel[index];
    unsigned size = 1u << ((c->ctrl >> 2) & 3);
    uint32_t value;
    if (!sim_bus_dma_read(s, c->read, size, &value)) { bus_error(s, index, READ_ERROR); return; }
    if (c->ctrl & (1u << (22 + shift(s)))) {
        uint32_t swapped = 0;
        for (unsigned i = 0; i < size; i++) swapped |= ((value >> (8 * i)) & 255) << (8 * (size - i - 1));
        value = swapped;
    }
    if (!sim_bus_dma_write(s, c->write, size, value)) { bus_error(s, index, WRITE_ERROR); return; }
    if (s->reason == SIM_FAULT || !c->busy) return;
    c->read = increment(s, c->read, size, c->ctrl, false);
    c->write = increment(s, c->write, size, c->ctrl, true);
    unsigned dreq = request(s, c);
    if (((dreq >= 59 && dreq <= 62) || (sim_is_rp2350(s) && dreq >= 32 && dreq < 44)) && c->credits) c->credits--;
    if (sim_is_rp2350(s) && c->reload >> 28 == 15) return;
    if (--c->remaining == 0) {
        c->busy = false;
        if (!(c->ctrl & quiet(s))) d->intr |= 1u << index;
        unsigned chain = (c->ctrl >> (11 + shift(s))) & 15;
        if (chain != (unsigned)index) trigger(s, chain, 1);
        if (sim_is_rp2350(s) && c->reload >> 28 == 1) {
            c->remaining = c->reload & 0x0fffffff; c->busy = c->remaining != 0;
        }
    }
}

uint64_t sim_dma_next_event(sim_t *s, uint64_t next) {
    for (unsigned i = 0; i < s->target->caps.dma_channel_count; i++) {
        dma_channel_t *c = &s->dma.channel[i];
        if (!c->busy || !(c->ctrl & 1)) continue;
        uint64_t cycles = 1;
        if (!available(s, c)) {
            unsigned dreq = request(s, c);
            if (dreq < 59 || dreq > 62) continue;
            unsigned t = dreq - 59, x = s->dma.timer[t] >> 16, y = s->dma.timer[t] & 65535;
            if (!x || !y) continue;
            cycles = (y - s->dma.phase[t] + x - 1) / x;
        }
        uint64_t delta = (cycles * 1000000000u + s->hz - 1) / s->hz;
        if (sim_is_rp2350(s)) {
            __uint128_t due = ((__uint128_t)(s->pio_cycles + cycles) * 1000000000u + s->hz - 1) / s->hz;
            if (due < next) next = (uint64_t)due;
            continue;
        }
        if (delta <= UINT64_MAX - s->now && s->now + delta < next) next = s->now + delta;
    }
    return next;
}

/* Underlying channel register: READ, WRITE, COUNT, CTRL. */
static unsigned channel_register(unsigned offset) {
    static const unsigned order[16] = {0, 1, 2, 3, 3, 0, 1, 2, 3, 2, 0, 1, 3, 1, 2, 0};
    return order[offset / 4];
}

static unsigned global_offset(sim_t *s, unsigned off) {
    return sim_is_rp2350(s) && off >= 0x440 && off <= 0x468 ? off - 0x20 : off;
}
static int irq_line(sim_t *s, unsigned off) {
    if ((off & 15) >= 4 && (off & 15) <= 12 && off >= 0x404 &&
        off < 0x400 + s->target->caps.dma_irq_count * 16) return (int)((off - 0x400) / 16);
    return -1;
}
uint32_t sim_dma_read(sim_t *s, uint32_t address, bool *found) {
    *found = false;
    if ((address & ~0x3fffu) != 0x50000000u) return 0;
    unsigned off = address & 0xfff;
    dma_t *d = &s->dma;
    *found = true;
    if (off < s->target->caps.dma_channel_count * 64) {
        dma_channel_t *c = &d->channel[off / 64];
        switch (channel_register(off % 64)) {
        case 0: return c->read;
        case 1: return c->write;
        case 2: return c->remaining | (sim_is_rp2350(s) ? c->reload & 0xf0000000 : 0);
        default: return control(s, c);
        }
    }
    if (off >= 0x800 && off < 0x800 + s->target->caps.dma_channel_count * 64 && (off % 64) <= 4) {
        dma_channel_t *c = &d->channel[(off - 0x800) / 64];
        unsigned credits = available(s, c);
        return off % 64 == 4 ? c->reload : (credits > 63 ? 63 : credits);
    }
    if (sim_is_rp2350(s)) {
        if (off >= 0x480 && off <= 0x4bc) return d->seccfg[(off - 0x480) / 4];
        if (off >= 0x4c0 && off <= 0x4cc) return d->secirq[(off - 0x4c0) / 4];
        if (off == 0x4d0) return 0x3ff;
        if (off == 0x500) return 0;
    }
    int line = irq_line(s, off);
    if (line >= 0) {
        if ((off & 15) == 4) return d->inte[line];
        if ((off & 15) == 8) return d->intf[line];
        return (d->intr & d->inte[line]) | d->intf[line];
    }
    if (sim_is_rp2350(s) && off >= 0x400 && off < 0x440 && off != 0x400) { *found = false; return 0; }
    off = global_offset(s, off);
    if (off == 0x400) return d->intr;
    if (off >= 0x420 && off <= 0x42c) return d->timer[(off - 0x420) / 4];
    if (off == 0x430 || off == 0x434 || off == 0x438 || off == 0x440 || off == 0x444) return 0;
    if (off == 0x448) return s->target->caps.dma_channel_count;
    *found = false; return 0;
}

bool sim_dma_write(sim_t *s, uint32_t address, uint32_t value) {
    if ((address & ~0x3fffu) != 0x50000000u) return false;
    unsigned off = address & 0xfff, alias = (address >> 12) & 3;
    dma_t *d = &s->dma;
    if (off < s->target->caps.dma_channel_count * 64) {
        unsigned i = off / 64, reg = channel_register(off % 64);
        dma_channel_t *c = &d->channel[i];
        switch (reg) {
        case 0: c->read = atomic_value(c->read, value, alias); break;
        case 1: c->write = atomic_value(c->write, value, alias); break;
        case 2:
            value = atomic_value(c->reload, value, alias);
            if (sim_is_rp2350(s) && value >> 28 != 0 && value >> 28 != 1 && value >> 28 != 15) {
                sim_fail(s, "DMA%u reserved transfer-count mode", i); return true;
            }
            c->reload = value; break;
        case 3:
            c->ctrl = atomic_value(c->ctrl, value, alias) & (sim_is_rp2350(s) ? 0x03ffffffu : 0x00ffffffu);
            c->errors &= ~(value & (READ_ERROR | WRITE_ERROR));
            if (c->busy && (c->ctrl & 1) && !valid_config(s, i)) return true;
            break;
        }
        if (off % 16 == 12) trigger(s, i, value);
        return true;
    }
    if (off >= 0x800 && off < 0x800 + s->target->caps.dma_channel_count * 64 && off % 64 == 0) {
        d->channel[(off - 0x800) / 64].credits = 0; return true;
    }
    if (sim_is_rp2350(s)) {
        if ((off >= 0x480 && off <= 0x4bc) || (off >= 0x4c0 && off <= 0x4cc)) {
            uint32_t *dest = off < 0x4c0 ? &d->seccfg[(off - 0x480) / 4] : &d->secirq[(off - 0x4c0) / 4];
            if (*dest & 4) return true;
            uint32_t v = atomic_value(*dest, value, alias);
            if ((v & ~7u) || (v & 3) != 3) sim_fail(s, "RP2350 DMA supports Secure privileged channels/IRQs only");
            else *dest = v;
            return true;
        }
        if (off == 0x4d0 || off == 0x500) {
            uint32_t v = atomic_value(off == 0x4d0 ? 0x3ff : 0, value, alias);
            if (v != (off == 0x4d0 ? 0x3ffu : 0u)) sim_fail(s, "RP2350 DMA protection transitions are unsupported");
            return true;
        }
    }
    int line = irq_line(s, off);
    if (off == 0x400 || (line >= 0 && (off & 15) == 12)) {
        d->intr &= ~(value & channels(s)); return true;
    }
    if (line >= 0) {
        uint32_t *dest = (off & 15) == 4 ? &d->inte[line] : &d->intf[line];
        *dest = atomic_value(*dest, value, alias) & channels(s); return true;
    }
    if (sim_is_rp2350(s) && off >= 0x400 && off < 0x440) return false;
    off = global_offset(s, off);
    if (off >= 0x420 && off <= 0x42c) {
        unsigned t = (off - 0x420) / 4;
        uint32_t v = atomic_value(d->timer[t], value, alias);
        if ((v >> 16) && (v >> 16) > (v & 65535)) {
            sim_fail(s, "DMA timer numerator must not exceed its denominator"); return true;
        }
        d->timer[t] = v; d->phase[t] = 0; return true;
    }
    if (off == 0x430) {
        for (unsigned i = 0; i < s->target->caps.dma_channel_count; i++) if (value & (1u << i)) trigger(s, i, 1);
        return true;
    }
    if (off == 0x444) {
        for (unsigned i = 0; i < s->target->caps.dma_channel_count; i++) if (value & (1u << i)) {
            d->channel[i].busy = false; d->channel[i].credits = 0;
        }
        return true;
    }
    if (off == 0x434 || off == 0x438) {
        if (value) sim_fail(s, "DMA checksum sniffing is not implemented");
        return true;
    }
    return false;
}

int sim_dma_snapshot(sim_t *s, sim_dma_snapshot_t *out) {
    if (!s || !out) return -1;
    if (sim_require_rp2040(s,"ABI-1 DMA snapshot")) return -1;
    if (sim_require_execution(s, "ABI-1 DMA snapshot; use indexed v2 queries")) return -1;
    memset(out, 0, sizeof(*out));
    dma_t *d = &s->dma;
    out->intr = d->intr;
    for (unsigned line = 0; line < 2; line++) {
        out->inte[line] = d->inte[line]; out->intf[line] = d->intf[line];
        out->ints[line] = (d->intr & d->inte[line]) | d->intf[line];
    }
    for (unsigned t = 0; t < 4; t++) out->timers[t] = d->timer[t];
    for (unsigned i = 0; i < 12; i++) {
        dma_channel_t *c = &d->channel[i];
        out->channels[i] = (sim_dma_channel_snapshot_t){c->read, c->write, c->remaining,
            c->reload, control(s, c), c->busy && (c->ctrl & 1) && !available(s, c)};
    }
    return 0;
}

void sim_dma_snapshot_channel(sim_t *s, unsigned index, sim_dma_channel_snapshot_t *out) {
    dma_channel_t *c = &s->dma.channel[index];
    *out = (sim_dma_channel_snapshot_t){c->read, c->write, c->remaining, c->reload,
        control(s, c), c->busy && (c->ctrl & 1) && !available(s, c)};
}
