#ifndef SIM_RP2350_PWM_H
#define SIM_RP2350_PWM_H
#include "sim_internal.h"
SIM_INTERNAL int sim_rp2350_pwm_reset(sim_t *s);
SIM_INTERNAL void sim_rp2350_pwm_close(sim_t *s);
SIM_INTERNAL void sim_rp2350_pwm_advance(sim_t *s);
SIM_INTERNAL uint64_t sim_rp2350_pwm_next(sim_t *s, uint64_t next);
SIM_INTERNAL uint32_t sim_rp2350_pwm_read(sim_t *s, uint32_t off, bool *available);
SIM_INTERNAL bool sim_rp2350_pwm_write(sim_t *s, uint32_t off, uint32_t value, unsigned alias);
SIM_INTERNAL unsigned sim_rp2350_pwm_pin(sim_t *s, unsigned pin);
SIM_INTERNAL void sim_rp2350_pwm_snapshot(sim_t *s, unsigned slice, sim_pwm_snapshot_v2_t *out);
#endif
