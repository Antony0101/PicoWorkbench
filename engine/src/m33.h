#ifndef PICOWORKBENCH_M33_H
#define PICOWORKBENCH_M33_H
#include "rp2040_sim.h"
#include <stdbool.h>
typedef struct m33_state m33_t;
int sim_m33_open(sim_t *s);
void sim_m33_close(sim_t *s);
void sim_m33_reset(sim_t *s);
int sim_m33_select(sim_t *s, unsigned core);
int sim_m33_init_core(sim_t *s, unsigned core, uint32_t vtor, uint32_t sp, uint32_t entry);
void sim_m33_memory_write(sim_t *s, uint32_t address, size_t length, bool cpu);
int sim_m33_run(sim_t *s, uint64_t deadline, uint32_t budget);
void sim_m33_mpu_snapshot(sim_t *s, unsigned core, sim_mpu_snapshot_v2_t *out);
void sim_m33_fault_snapshot(sim_t *s, unsigned core, sim_fault_snapshot_v2_t *out);
void sim_m33_security_snapshot(sim_t *s, unsigned core, sim_security_snapshot_v2_t *out);
int sim_m33_check_write(sim_t *s, uint32_t address, unsigned length);
void sim_m33_bus_context(sim_t *s, bool *secure, bool *privileged);
void sim_m33_snapshot(sim_t *s, sim_snapshot_v2_t *out);
void sim_m33_core_snapshot(sim_t *s, unsigned core, sim_core_snapshot_v2_t *out);
void sim_m33_irq_snapshot(sim_t *s, unsigned core, unsigned bank, sim_irq_bank_snapshot_v2_t *out);
uint32_t sim_m33_read(sim_t *s, uint32_t address, bool peek, bool *available);
bool sim_m33_write(sim_t *s, uint32_t address, uint32_t value);
void sim_m33_irq_levels(sim_t *s, uint64_t levels);
void sim_m33_irq_levels_core(sim_t *s, unsigned core, uint64_t levels);
void sim_m33_set_irq(sim_t *s, unsigned irq, bool level);
#endif
