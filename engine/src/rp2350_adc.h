#ifndef SIM_RP2350_ADC_H
#define SIM_RP2350_ADC_H
#include "sim_internal.h"
SIM_INTERNAL int sim_rp2350_adc_reset(sim_t *s, bool clear_inputs);
SIM_INTERNAL void sim_rp2350_adc_close(sim_t *s);
SIM_INTERNAL void sim_rp2350_adc_clock(sim_t *s, bool enabled);
SIM_INTERNAL void sim_rp2350_adc_advance(sim_t *s);
SIM_INTERNAL uint64_t sim_rp2350_adc_next(sim_t *s, uint64_t next);
SIM_INTERNAL uint32_t sim_rp2350_adc_read(sim_t *s, uint32_t off, bool peek, bool *available);
SIM_INTERNAL bool sim_rp2350_adc_write(sim_t *s, uint32_t off, uint32_t value, unsigned alias);
SIM_INTERNAL void sim_rp2350_adc_input(sim_t *s, unsigned channel, unsigned value);
SIM_INTERNAL bool sim_rp2350_adc_irq(sim_t *s);
SIM_INTERNAL unsigned sim_rp2350_adc_dreq(sim_t *s);
#endif
