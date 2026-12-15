/* Target capabilities and size-checked inspection for both CPU models. */
#include "sim_internal.h"
#include "rp2350_pwm.h"
#include <stdio.h>
#include <string.h>

static const target_t targets[] = {
    {{SIM_CAPABILITIES_VERSION, sizeof(sim_capabilities_t), SIM_TARGET_RP2040, 1,
      FLASH_BASE, FLASH_SIZE, RAM_BASE, RAM_SIZE, 30, 2, 32, 1,
      8, 2, 4, 12, 2, 1, 133000000}, "RP2040"},
    {{SIM_CAPABILITIES_VERSION, sizeof(sim_capabilities_t), SIM_TARGET_RP2350A_ARM_S, 1,
      FLASH_BASE, 0x00400000u, RAM_BASE, 0x00082000u, 30, 2, 52, 2,
      12, 3, 4, 16, 4, 2, 150000000}, "RP2350A Arm Secure"}
};

const target_t *sim_target(uint32_t id) {
    for (unsigned i = 0; i < sizeof(targets) / sizeof(targets[0]); i++)
        if (targets[i].caps.target_id == id) return &targets[i];
    return NULL;
}

int sim_require_execution(sim_t *s, const char *operation) {
    if (!s) return -1;
    if (!s->target || !s->target->caps.execution_supported) {
        /* A rejected operation is not a guest CPU fault. Keep metadata handles
         * unchanged so failed inspection/loading cannot corrupt the session. */
        snprintf(s->error, sizeof(s->error), "%s is unavailable for %s: RP2350 execution requires Phase 2",
                 operation, s->target ? s->target->name : "unknown target");
        return -1;
    }
    return 0;
}

int sim_require_rp2040(sim_t *s, const char *operation) {
    if (!s) return -1;
    if (!sim_is_rp2350(s)) return 0;
    snprintf(s->error,sizeof(s->error),"%s is unavailable in the RP2350 direct-load preview",operation);
    return -1;
}

int sim_get_target_capabilities(uint32_t id, sim_capabilities_t *out, size_t size) {
    const target_t *target = sim_target(id);
    if (!target || !out || size < sizeof(*out)) return -1;
    *out = target->caps;
    return 0;
}

int sim_get_capabilities(sim_t *s, sim_capabilities_t *out, size_t size) {
    return s && s->target ? sim_get_target_capabilities(s->target->caps.target_id, out, size) : -1;
}

static int header(sim_t *s, void *out, size_t size, size_t required) {
    if (!s || !s->target || !out || size < required) return -1;
    memset(out, 0, required);
    uint32_t *words = out;
    words[0] = SIM_SNAPSHOT_VERSION; words[1] = (uint32_t)required;
    return 0;
}

int sim_snapshot_v2(sim_t *s, sim_snapshot_v2_t *out, size_t size) {
    if (header(s, out, size, sizeof(*out))) return -1;
    out->target_id = s->target->caps.target_id;
    out->available = s->target->caps.execution_supported;
    out->time_ns = s->now; out->instructions = s->instructions;
    out->dropped_events = s->dropped; out->clock_hz = s->hz;
    out->stop_reason = s->reason; out->loaded = s->loaded;
    if (sim_is_rp2350(s)) {
        sim_m33_snapshot(s,out);
        out->gpio_out=s->out; out->gpio_oe=s->oe;
        out->gpio_in=sim_rp2350_gpio_sample(s);
        out->gpio_floating=s->floating; out->gpio_conflict=s->conflict;
        return 0;
    }
    if (out->available) {
        sim_snapshot_t state;
        if (sim_snapshot(s, &state)) return -1;
        memcpy(out->registers, state.registers, sizeof(out->registers));
        out->xpsr = state.xpsr;
        out->gpio_out = state.gpio_out; out->gpio_oe = state.gpio_oe;
        out->gpio_in = state.gpio_in; out->gpio_floating = state.gpio_floating;
        out->gpio_conflict = state.gpio_conflict;
    }
    return 0;
}

int sim_pwm_snapshot_v2(sim_t *s, uint32_t slice, sim_pwm_snapshot_v2_t *out, size_t size) {
    if (!s || !s->target || slice >= s->target->caps.pwm_slice_count ||
        header(s, out, size, sizeof(*out))) return -1;
    out->slice = slice;
    if (sim_is_rp2350(s)) { sim_rp2350_pwm_snapshot(s, slice, out); return 0; }
    out->available = s->target->caps.execution_supported;
    if (out->available) {
        pwm_t *pwm = &s->pwm[slice];
        out->csr = pwm->csr; out->div = pwm->div; out->ctr = pwm->ctr;
        out->cc = pwm->cc; out->top = pwm->top;
    }
    return 0;
}

int sim_pio_snapshot_v2(sim_t *s, uint32_t block, sim_pio_snapshot_v2_t *out, size_t size) {
    if (!s || !s->target || block >= s->target->caps.pio_count ||
        header(s, out, size, sizeof(*out))) return -1;
    out->block = block; out->available = s->target->caps.execution_supported;
    if (out->available) sim_pio_snapshot_state(s, block, &out->state);
    return 0;
}

int sim_dma_channel_snapshot_v2(sim_t *s, uint32_t channel, sim_dma_channel_snapshot_v2_t *out, size_t size) {
    if (!s || !s->target || channel >= s->target->caps.dma_channel_count ||
        header(s, out, size, sizeof(*out))) return -1;
    out->channel = channel; out->available = s->target->caps.execution_supported;
    if (out->available) sim_dma_snapshot_channel(s, channel, &out->state);
    return 0;
}

int sim_dma_irq_snapshot_v2(sim_t *s, uint32_t irq, sim_dma_irq_snapshot_v2_t *out, size_t size) {
    if (!s || !s->target || irq >= s->target->caps.dma_irq_count ||
        header(s, out, size, sizeof(*out))) return -1;
    out->irq = irq; out->available = s->target->caps.execution_supported;
    if (out->available) {
        out->intr = s->dma.intr; out->inte = s->dma.inte[irq];
        out->intf = s->dma.intf[irq]; out->ints = (out->intr & out->inte) | out->intf;
    }
    return 0;
}

int sim_core_snapshot_v2(sim_t *s, uint32_t core, sim_core_snapshot_v2_t *out, size_t size) {
    if (!s || !s->target || core >= s->target->caps.core_count ||
        header(s, out, size, sizeof(*out))) return -1;
    out->core = core; out->available = s->target->caps.execution_supported;
    if (sim_is_rp2350(s)) { sim_m33_core_snapshot(s,core,out); return 0; }
    if (out->available) {
        sim_cores_snapshot_t state;
        if (sim_cores_snapshot(s, &state)) return -1;
        out->state = state.core[core];
    }
    return 0;
}

int sim_irq_bank_snapshot_v2(sim_t *s, uint32_t core, uint32_t bank, sim_irq_bank_snapshot_v2_t *out, size_t size) {
    if (!s || !s->target || core >= s->target->caps.core_count || bank >= s->target->caps.irq_bank_count ||
        header(s, out, size, sizeof(*out))) return -1;
    out->core = core; out->bank = bank;
    if (sim_is_rp2350(s)) { sim_m33_irq_snapshot(s,core,bank,out); return 0; }
    out->available = s->target->caps.execution_supported;
    if (out->available) {
        sim_core_snapshot_v2_t state;
        if (sim_core_snapshot_v2(s, core, &state, sizeof(state))) return -1;
        out->enabled = state.state.nvic_enable; out->pending = state.state.nvic_pending;
        out->levels = state.state.irq_levels;
        uint32_t exception = state.state.xpsr & 0x1ffu;
        if (exception >= 16 && exception < 48) out->active = 1u << (exception - 16);
    }
    return 0;
}

int sim_multicore_snapshot_v2(sim_t *s, sim_multicore_snapshot_v2_t *out, size_t size) {
    if (!s || !s->target || header(s, out, size, sizeof(*out))) return -1;
    out->available = s->target->caps.execution_supported;
    out->active_core = s->active_core; out->next_core = s->next_core;
    out->proc1_off = s->proc1_off; out->boot_stage = s->boot_stage;
    out->spinlocks = s->spinlocks;
    memcpy(out->spinlock_owner, s->spinlock_owner, sizeof(out->spinlock_owner));
    memcpy(out->doorbells, s->doorbells, sizeof(out->doorbells));
    return 0;
}

int sim_mpu_snapshot_v2(sim_t *s, uint32_t core, sim_mpu_snapshot_v2_t *out, size_t size) {
    if (!s || !s->target || core >= s->target->caps.core_count ||
        header(s, out, size, sizeof(*out))) return -1;
    out->core = core;
    if (sim_is_rp2350(s)) sim_m33_mpu_snapshot(s, core, out);
    return 0;
}

int sim_fault_snapshot_v2(sim_t *s, uint32_t core, sim_fault_snapshot_v2_t *out, size_t size) {
    if (!s || !s->target || core >= s->target->caps.core_count || header(s, out, size, sizeof(*out))) return -1;
    out->core = core;
    if (sim_is_rp2350(s)) sim_m33_fault_snapshot(s, core, out);
    return 0;
}

int sim_security_snapshot_v2(sim_t *s,uint32_t core,sim_security_snapshot_v2_t *out,size_t size) {
    if (!s || !s->target || core>=s->target->caps.core_count || header(s,out,size,sizeof(*out))) return -1;
    out->core=core;
    if(sim_is_rp2350(s)) sim_m33_security_snapshot(s,core,out);
    return 0;
}
