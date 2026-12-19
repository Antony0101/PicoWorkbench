#include "sim_internal.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>

int sim_fail(sim_t *s, const char *fmt, ...) {
    va_list args;
    va_start(args, fmt);
    vsnprintf(s->error, sizeof(s->error), fmt, args);
    va_end(args);
    s->reason = SIM_FAULT;
    sim_cpu_stop(s);
    return -1;
}

void sim_emit(sim_t *s, uint32_t kind, uint32_t source, uint32_t value) {
    if (kind == SIM_EVENT_GPIO && source < 30) s->gpio_revision[source]++;
    sim_event_t e = {s->now, s->sequence++, kind, source, value};
    if (s->trace_count == TRACE_SIZE) { s->dropped++; return; }
    s->trace[(s->trace_head + s->trace_count++) % TRACE_SIZE] = e;
}

/* SPI chip select may pulse between two bytes, even if trace storage is full. */
uint32_t sim_gpio_revision(sim_t *s, unsigned pin) {
    return s && pin < 30 ? s->gpio_revision[pin] : 0;
}

uint32_t sim_abi_version(void) { return SIM_ABI_VERSION; }

sim_t *sim_create(uint32_t hz) {
    return sim_create_target(SIM_TARGET_RP2040, hz);
}

sim_t *sim_create_target(uint32_t id, uint32_t hz) {
    const target_t *target = sim_target(id);
    if (!target || hz < 1000 || hz > target->caps.clock_max_hz) return NULL;
    sim_t *s = calloc(1, sizeof(*s));
    if (!s) return NULL;
    s->target = target;
    s->flash = calloc(1, target->caps.flash_size); s->ram = calloc(1, target->caps.ram_size);
    if (!s->flash || !s->ram) { sim_destroy(s); return NULL; }
    s->hz = hz; s->stack = target->caps.ram_base + target->caps.ram_size;
    s->entry = target->caps.flash_base | 1; s->vector_base = target->caps.flash_base;
    s->reason = SIM_NO_IMAGE;
    if (target->caps.execution_supported && sim_reset(s)) { sim_destroy(s); return NULL; }
    return s;
}

void sim_destroy(sim_t *s) {
    if (!s) return;
    if (sim_is_rp2350(s)) { sim_m33_close(s); sim_rp2350_close(s); }
    else sim_cpu_close(s);
    free(s->flash); free(s->ram); free(s->rom); free(s);
}

const char *sim_error(const sim_t *s) { return s ? s->error : "Invalid simulator handle"; }

int sim_reset(sim_t *s) {
    if (sim_require_execution(s, "Reset")) return -1;
    if (sim_is_rp2350(s)) {
        sim_m33_close(s);
        sim_scheduler_reset(s);
        sim_gpio_reset(s);
        if (sim_rp2350_reset(s)) return -1;
        s->sequence = s->dropped = s->trace_count = s->trace_head = 0;
        s->reason = s->loaded ? SIM_BUDGET : SIM_NO_IMAGE; s->error[0] = 0;
        s->request_pending = 0;
        s->break_count = 0;
        s->active_core = s->next_core = 0;
        return sim_m33_open(s);
    }
    sim_scheduler_reset(s);
    sim_cpu_reset(s);
    sim_gpio_reset(s);
    sim_peripherals_reset(s);
    sim_pio_reset(s);
    sim_dma_reset(s);
    sim_multicore_reset(s);
    sim_system_reset(s);
    sim_flash_reset(s);
    sim_rtc_reset(s);
    s->sequence = s->dropped = s->trace_count = s->trace_head = 0;
    s->reason = s->loaded ? SIM_BUDGET : SIM_NO_IMAGE; s->error[0] = 0;
    return sim_cpu_open(s);
}

int sim_snapshot(sim_t *s, sim_snapshot_t *out) {
    if (!s || !out) return -1;
    if (sim_is_rp2350(s)) { snprintf(s->error,sizeof(s->error),"RP2350 requires versioned snapshots"); return -1; }
    if (sim_require_execution(s, "ABI-1 snapshot; use sim_snapshot_v2")) return -1;
    memset(out, 0, sizeof(*out));
    out->time_ns = s->now; out->instructions = s->instructions; out->dropped_events = s->dropped;
    sim_cpu_snapshot(s, out);
    out->gpio_out = s->out; out->gpio_oe = s->oe; out->gpio_in = sim_gpio_sample(s);
    out->gpio_floating = s->floating; out->gpio_conflict = s->conflict;
    out->clock_hz = s->hz; out->stop_reason = s->reason; out->loaded = s->loaded;
    for (unsigned i = 0; i < 8; i++) {
        out->pwm[i][0] = s->pwm[i].csr; out->pwm[i][1] = s->pwm[i].div;
        out->pwm[i][2] = s->pwm[i].cc; out->pwm[i][3] = s->pwm[i].top;
    }
    return 0;
}

size_t sim_drain_events(sim_t *s, sim_event_t *out, size_t capacity) {
    if (!s || !out) return 0;
    size_t n = s->trace_count < capacity ? s->trace_count : capacity;
    for (size_t i = 0; i < n; i++) out[i] = s->trace[(s->trace_head + i) % TRACE_SIZE];
    s->trace_head = (s->trace_head + (unsigned)n) % TRACE_SIZE; s->trace_count -= (unsigned)n;
    return n;
}
