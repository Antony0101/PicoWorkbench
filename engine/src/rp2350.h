#ifndef RP2350_PREVIEW_H
#define RP2350_PREVIEW_H
#include "sim_internal.h"
#include "mclass_backend.h"

/* Functional RP2350A peripheral, protection and ordinary A2 boot profile. */
int sim_rp2350_reset(sim_t *s);
void sim_rp2350_close(sim_t *s);
uc_err sim_rp2350_map(sim_t *s);
uint32_t sim_rp2350_read(sim_t *s, uint32_t address, bool peek, bool *available);
bool sim_rp2350_write(sim_t *s, uint32_t address, uint32_t value);
void sim_rp2350_service(sim_t *s);
void sim_rp2350_peripheral_ticks(sim_t *s);
uint64_t sim_rp2350_next_event(sim_t *s, uint64_t next);
uint64_t sim_rp2350_proc_ticks(sim_t *s, unsigned core, uint64_t before);
uint64_t sim_rp2350_proc_deadline(sim_t *s, unsigned core, uint64_t ticks);
int sim_rp2350_input(sim_t *s, const input_t *input);
void sim_rp2350_gpio_resolve(sim_t *s);
uint32_t sim_rp2350_gpio_sample(sim_t *s);
uint32_t sim_rp2350_pio_sample(sim_t *s,unsigned block);
bool sim_rp2350_sio_ns(sim_t *s, uint32_t address, bool peek);
uint32_t sim_rp2350_gpio_mask(sim_t *s, uint32_t address, unsigned bank, bool peek);
void sim_rp2350_restore_rom(sim_t *s);
/* Bounded SDK shortcut services, not authentic ROM execution. */
int sim_rp2350_sdk_call(sim_t *s, uint32_t address);
uint32_t sim_rp2350_bus_epoch(sim_t *s);
void sim_rp2350_bus_policy(sim_t *s, uc_probe_mclass_bus_t *out);
bool sim_rp2350_bus_access(sim_t *s, uint32_t address, bool write, unsigned master, bool secure, bool privileged);
int sim_rp2350_load_flash(sim_t *s, const uint8_t *data, size_t size, const uint8_t *rom, size_t rom_size);
int sim_rp2350_load_uf2(sim_t *s, const uint8_t *data, size_t size, const uint8_t *rom, size_t rom_size);
#endif
