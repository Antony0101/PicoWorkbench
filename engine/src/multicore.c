/* Shared SIO synchronization and a direct-load core-1 launch protocol shim. */
#include "sim_internal.h"
#include "rp2350.h"
#include <string.h>

static uint32_t fifo_status(sim_t *s, unsigned core) {
    return s->fifo[core].errors | (s->fifo[core].count ? 1 : 0) |
        (s->fifo[1 - core].count < 8 ? 2 : 0);
}
static uint32_t ns_fifo_status(sim_t *s,unsigned core) {
    return s->ns_fifo[core].errors|(s->ns_fifo[core].count ? 1 : 0)|
        (s->ns_fifo[1-core].count<8 ? 2 : 0);
}

static void push(core_fifo_t *f, uint32_t value) { f->words[(f->head + f->count++) % 8] = value; }
static uint32_t pop(core_fifo_t *f) {
    uint32_t value = f->words[f->head];
    f->head = (f->head + 1) % 8; f->count--;
    return value;
}

static void divide(core_t *c, bool signed_division) {
    if (signed_division) {
        int64_t a = (int32_t)c->dividend, b = (int32_t)c->divisor;
        c->quotient = b ? (uint32_t)(a / b) : a < 0 ? 1u : UINT32_MAX;
        c->div_remainder = b ? (uint32_t)(a % b) : c->dividend;
    } else {
        c->quotient = c->divisor ? c->dividend / c->divisor : UINT32_MAX;
        c->div_remainder = c->divisor ? c->dividend % c->divisor : c->dividend;
    }
    c->div_dirty = true;
}

void sim_multicore_reset(sim_t *s) {
    memset(s->fifo, 0, sizeof(s->fifo));
    memset(s->ns_fifo,0,sizeof(s->ns_fifo));
    memset(s->ns_doorbells,0,sizeof(s->ns_doorbells));
    memset(s->ns_spinlock_owner,0,sizeof(s->ns_spinlock_owner));
    s->ns_spinlocks=0;s->rom_dirty=false;
    memset(s->spinlock_owner, 0, sizeof(s->spinlock_owner));
    memset(s->boot_words, 0, sizeof(s->boot_words));
    memset(s->doorbells, 0, sizeof(s->doorbells));
    s->spinlocks = s->proc1_on = s->proc1_off = s->boot_stage = 0;
    s->boot_pending = s->core1_reset_pending = s->boot_notify = false;
}

uint32_t sim_multicore_irq(sim_t *s, unsigned core) {
    if (sim_is_rp2350(s)) return (fifo_status(s, core) & 13 ? 1u << 25 : 0) |
                                (s->doorbells[core] ? 1u << 26 : 0) |
                                (ns_fifo_status(s,core)&13 ? 1u<<27 : 0) |
                                (s->ns_doorbells[core] ? 1u<<28 : 0);
    return fifo_status(s, core) & 13 ? 1u << (15 + core) : 0;
}

static bool launch_valid(sim_t *s) {
    uint32_t vtor = s->boot_words[3], sp = s->boot_words[4], entry = s->boot_words[5];
    bool vectors = (vtor >= FLASH_BASE && (uint64_t)vtor + 4 <= FLASH_BASE + s->target->caps.flash_size) ||
                   (vtor >= RAM_BASE && (uint64_t)vtor + 4 <= RAM_BASE + s->target->caps.ram_size);
    bool executable = false;
    for (unsigned i = 0; i < s->segment_count; i++) {
        segment_t seg = s->segments[i];
        if ((seg.flags & 1) && (entry & ~1u) >= seg.start &&
            (uint64_t)(entry & ~1u) + 2 <= (uint64_t)seg.start + seg.size) executable = true;
    }
    if (!vectors || (vtor & (sim_is_rp2350(s) ? 511 : 255)) || (sp & 3) || sp <= RAM_BASE || sp > RAM_BASE + s->target->caps.ram_size ||
        !(entry & 1) || !executable) {
        sim_fail(s, "Invalid core 1 launch: VTOR=0x%08x SP=0x%08x entry=0x%08x", vtor, sp, entry);
        return false;
    }
    return true;
}

/* This is outside uc_emu_start: never restore a context in an MMIO callback. */
void sim_multicore_service(sim_t *s) {
    if (s->core1_reset_pending) {
        s->core1_reset_pending = false;
        if (sim_is_rp2350(s) ? sim_m33_init_core(s, 1, FLASH_BASE, 0, 0) : sim_cpu_init_core(s, 1, FLASH_BASE, 0, 0)) return;
    }
    if (s->proc1_off || s->core[1].launched) return;
    if (s->boot_notify) {
        if (s->fifo[0].count == 8) return;
        push(&s->fifo[0], 0); s->boot_notify = false;
        s->core[0].event_flag = s->core[1].event_flag = 1;
    }
    while (s->fifo[1].count && s->fifo[0].count < 8) {
        uint32_t word = pop(&s->fifo[1]), reply = word;
        unsigned stage = s->boot_stage;
        if (stage < 3 && word != (stage == 2 ? 1u : 0u)) {
            s->boot_stage = word == 0 ? 1 : 0;
            reply = 0;
        } else if (stage >= 3 && !word) {
            s->boot_stage = 1;
        } else {
            s->boot_words[stage] = word;
            s->boot_stage++;
        }
        push(&s->fifo[0], reply);
        /* The ROM's echo helper executes SEV after each response. */
        s->core[0].event_flag = s->core[1].event_flag = 1;
        if (s->boot_stage == 6) {
            s->boot_pending = true;
            break;
        }
    }
    if (s->boot_pending) {
        s->boot_pending = false;
        if (launch_valid(s)) {
            if (sim_is_rp2350(s)) sim_m33_init_core(s, 1, s->boot_words[3], s->boot_words[4], s->boot_words[5]);
            else sim_cpu_init_core(s, 1, s->boot_words[3], s->boot_words[4], s->boot_words[5]);
        }
    }
}

uint32_t sim_multicore_read(sim_t *s, uint32_t a, bool peek, bool *found) {
    *found = true;
    unsigned core = s->active_core;
    bool ns=sim_is_rp2350(s) && sim_rp2350_sio_ns(s,a,peek);
    core_fifo_t *f = ns ? &s->ns_fifo[core] : &s->fifo[core];
    uint32_t *locks=ns ? &s->ns_spinlocks : &s->spinlocks;
    uint32_t *bells=ns ? s->ns_doorbells : s->doorbells;
    if ((a >= 0xd0000000u && a < 0xd0001000u) || (sim_is_rp2350(s) && a>=0xd0020000u && a<0xd0021000u)) {
        unsigned off = a&0xfff;
        if (off == 0x50) return ns ? ns_fifo_status(s,core) : fifo_status(s, core);
        if (off == 0x54) return 0;
        if (off == 0x58) {
            if (!f->count) { if (!peek) f->errors |= 8; return 0; }
            return peek ? f->words[f->head] : pop(f);
        }
        if (off == 0x5c) return *locks;
        if (sim_is_rp2350(s)) {
            if (off == 0x180 || off == 0x184) return bells[1-core];
            if (off == 0x188 || off == 0x18c) return bells[core];
            if (off >= 0x60 && off < 0x100) { *found = false; return 0; }
        }
        core_t *c = &s->core[core];
        if (off == 0x60 || off == 0x68) return c->dividend;
        if (off == 0x64 || off == 0x6c) return c->divisor;
        if (off == 0x70) { if (!peek) c->div_dirty = false; return c->quotient; }
        if (off == 0x74) return c->div_remainder;
        if (off == 0x78) return 1 | (c->div_dirty ? 2 : 0);
        if (off >= 0x100 && off < 0x180) {
            unsigned lock = (off - 0x100) / 4;
            uint32_t bit = 1u << lock;
            if (*locks & bit) return 0;
            if (!peek) {
                *locks |= bit;
                if (ns) s->ns_spinlock_owner[lock]=core+1;
                else s->spinlock_owner[lock]=core+1;
            }
            return bit;
        }
    }
    if ((a & ~0x3fffu) == (sim_is_rp2350(s) ? 0x40018000u : 0x40010000u)) {
        switch (a & 0xfff) {
        case 0: return s->proc1_on;
        case 4: return s->proc1_off;
        case 8: return 0;
        case 12: return sim_is_rp2350(s) ? 0xffffffu | (s->proc1_off ? 0 : 0x1000000u) :
                                         0x8000u | (s->proc1_off ? 0 : 0x10000u);
        }
    }
    *found = false; return 0;
}

bool sim_multicore_write(sim_t *s, uint32_t a, uint32_t value) {
    unsigned core = s->active_core;
    bool ns=sim_is_rp2350(s) && sim_rp2350_sio_ns(s,a,false);
    core_fifo_t *fifos=ns ? s->ns_fifo : s->fifo;
    uint32_t *bells=ns ? s->ns_doorbells : s->doorbells;
    if ((a >= 0xd0000000u && a < 0xd0001000u) || (sim_is_rp2350(s) && a>=0xd0020000u && a<0xd0021000u)) {
        unsigned off = a&0xfff;
        if (off == 0x50) { fifos[core].errors &= ~(value & 12); return true; }
        if (off == 0x54) {
            core_fifo_t *f = &fifos[1 - core];
            if (f->count == 8) fifos[core].errors |= 4;
            else push(f, value);
            return true;
        }
        core_t *c = &s->core[core];
        if (sim_is_rp2350(s)) {
            if (off >= 0x180 && off <= 0x18c) {
                unsigned target = off < 0x188 ? 1-core : core;
                if (off & 4) bells[target] &= ~(value & 255);
                else bells[target] |= value & 255;
                return true;
            }
            if (off >= 0x60 && off < 0x100) return false;
        }
        if (off >= 0x60 && off <= 0x6c) {
            if (off & 4) c->divisor = value; else c->dividend = value;
            divide(c, off >= 0x68); return true;
        }
        if (off == 0x70) { c->quotient = value; c->div_dirty = true; return true; }
        if (off == 0x74) { c->div_remainder = value; c->div_dirty = true; return true; }
        if (off >= 0x100 && off < 0x180) {
            unsigned lock = (off - 0x100) / 4;
            if(ns) {s->ns_spinlocks&=~(1u<<lock);s->ns_spinlock_owner[lock]=0;}
            else {s->spinlocks &= ~(1u << lock); s->spinlock_owner[lock] = 0;}
            return true;
        }
    }
    if ((a & ~0x3fffu) == (sim_is_rp2350(s) ? 0x40018000u : 0x40010000u)) {
        unsigned off = a & 0xfff, alias = (a >> 12) & 3;
        if (off == 0 || off == 4) {
            uint32_t *reg = off ? &s->proc1_off : &s->proc1_on;
            uint32_t v = atomic_value(*reg, value, alias);
            uint32_t bit = sim_is_rp2350(s) ? 0x1000000u : 0x10000u;
            if (v & ~bit) { sim_fail(s, sim_is_rp2350(s) ? "RP2350 PSM forced power/reset transitions support PROC1 only" : "Only PSM PROC1 force-on/off is implemented"); return true; }
            if (off == 4 && v != *reg) {
                s->core[1].launched = false;
                s->core1_reset_pending = true;
                s->boot_stage = 0; s->boot_pending = false;
                if (!v) {
                    /* The ROM drains its incoming mailbox, then announces readiness. */
                    s->fifo[1].head = s->fifo[1].count = 0;
                    s->boot_notify = true;
                } else s->boot_notify = false;
            }
            *reg = v; return true;
        }
        if (off == 8 && !value) return true;
    }
    return false;
}

int sim_cores_snapshot(sim_t *s, sim_cores_snapshot_t *out) {
    if (!s || !out) return -1;
    if (sim_require_rp2040(s,"ABI-1 core snapshot")) return -1;
    if (sim_require_execution(s, "ABI-1 core snapshot; use indexed v2 queries")) return -1;
    memset(out, 0, sizeof(*out));
    uc_context_save(s->cpu, s->contexts[s->active_core]);
    out->spinlocks = s->spinlocks; out->boot_stage = s->boot_stage;
    out->proc1_off = s->proc1_off; out->next_core = s->next_core; out->active_core = s->active_core;
    memcpy(out->spinlock_owner, s->spinlock_owner, sizeof(out->spinlock_owner));
    for (unsigned i = 0; i < 2; i++) {
        core_t *c = &s->core[i]; sim_core_snapshot_t *d = &out->core[i];
        sim_cpu_core_snapshot(s, i, d);
        d->instructions = c->instructions; d->launched = c->launched; d->sleeping = c->sleeping;
        d->nvic_enable = c->nvic_enable; d->nvic_pending = c->nvic_pending; d->irq_levels = c->irq_levels;
        d->vtor = c->vtor; d->scr = c->scr; d->event_flag = c->event_flag;
        d->systick_ctrl = c->systick_ctrl; d->systick_load = c->systick_load; d->systick_value = c->systick_value;
        d->fifo_status = fifo_status(s, i); d->rx_count = s->fifo[i].count;
        for (unsigned j = 0; j < s->fifo[i].count; j++) d->rx[j] = s->fifo[i].words[(s->fifo[i].head + j) % 8];
    }
    return 0;
}
