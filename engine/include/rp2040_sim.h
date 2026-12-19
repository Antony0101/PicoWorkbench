#ifndef RP2040_SIM_H
#define RP2040_SIM_H
#include <stddef.h>
#include <stdint.h>

/* CFFI BEGIN */
typedef struct sim sim_t;
enum { SIM_ABI_VERSION = 1, SIM_GPIO_COUNT = 30 };
enum { SIM_BUDGET = 0, SIM_DEADLINE = 1, SIM_BREAKPOINT = 2,
       SIM_IDLE = 3, SIM_FAULT = 4, SIM_NO_IMAGE = 5, SIM_DEVICE_REQUEST = 6 };
enum { SIM_EVENT_GPIO = 1, SIM_EVENT_UART = 2, SIM_EVENT_INPUT = 3 };
enum { SIM_LOW = 0, SIM_HIGH = 1, SIM_FLOATING = 2, SIM_CONFLICT = 3,
       SIM_PULL_LOW = 4, SIM_PULL_HIGH = 5 };
typedef struct {
    uint64_t time_ns;
    uint64_t sequence;
    uint32_t kind;
    uint32_t source;
    uint32_t value;
} sim_event_t;
typedef struct {
    uint64_t time_ns;
    uint64_t instructions;
    uint64_t dropped_events;
    uint32_t registers[16];
    uint32_t xpsr;
    uint32_t gpio_out;
    uint32_t gpio_oe;
    uint32_t gpio_in;
    uint32_t gpio_floating;
    uint32_t gpio_conflict;
    uint32_t clock_hz;
    uint32_t stop_reason;
    uint32_t loaded;
    uint32_t pwm[8][4];
} sim_snapshot_t;
typedef struct {
    uint64_t id;
    uint64_t time_ns;
    uint32_t bus;
    uint32_t controller;
    uint32_t target;
    uint32_t value;
    uint32_t flags;
} sim_device_request_t;
enum { SIM_PIO_STALL_NONE = 0, SIM_PIO_STALL_WAIT = 1,
       SIM_PIO_STALL_TX = 2, SIM_PIO_STALL_RX = 3, SIM_PIO_STALL_IRQ = 4 };
typedef struct {
    uint32_t enabled, pc, x, y, isr, osr, in_count, out_count;
    uint32_t clkdiv, execctrl, shiftctrl, pinctrl, delay, stalled, exec_pending;
    uint32_t tx_count, rx_count, tx[8], rx[8];
} sim_pio_sm_snapshot_t;
typedef struct {
    uint32_t irq, fdebug, out, oe;
    uint32_t instructions[32];
    sim_pio_sm_snapshot_t sm[4];
} sim_pio_snapshot_t;
typedef struct {
    uint32_t read_addr, write_addr, remaining, reload, ctrl, waiting;
} sim_dma_channel_snapshot_t;
typedef struct {
    uint32_t intr, inte[2], intf[2], ints[2], timers[4];
    sim_dma_channel_snapshot_t channels[12];
} sim_dma_snapshot_t;
typedef struct {
    uint64_t instructions;
    uint32_t launched, sleeping, registers[16], xpsr, msp, psp, control, primask;
    uint32_t nvic_enable, nvic_pending, irq_levels, vtor, scr;
    uint32_t systick_ctrl, systick_load, systick_value, event_flag;
    uint32_t fifo_status, rx_count, rx[8];
} sim_core_snapshot_t;
typedef struct {
    sim_core_snapshot_t core[2];
    uint32_t spinlocks, spinlock_owner[32], boot_stage, proc1_off, next_core, active_core;
} sim_cores_snapshot_t;
/* Additive target API. ABI-1 structs above retain their exact layouts. */
enum { SIM_TARGET_RP2040 = 0, SIM_TARGET_RP2350A_ARM_S = 1 };
enum { SIM_CAPABILITIES_VERSION = 1, SIM_SNAPSHOT_VERSION = 2 };
typedef struct {
    uint32_t version, struct_size, target_id, execution_supported;
    uint32_t flash_base, flash_size, ram_base, ram_size;
    uint32_t gpio_count, core_count, irq_count, irq_bank_count;
    uint32_t pwm_slice_count, pio_count, pio_sm_count;
    uint32_t dma_channel_count, dma_irq_count, timer_count, clock_max_hz;
} sim_capabilities_t;
typedef struct {
    uint32_t version, struct_size, target_id, available;
    uint64_t time_ns, instructions, dropped_events;
    uint32_t registers[16], xpsr;
    uint32_t gpio_out, gpio_oe, gpio_in, gpio_floating, gpio_conflict;
    uint32_t clock_hz, stop_reason, loaded;
} sim_snapshot_v2_t;
typedef struct {
    uint32_t version, struct_size, available, slice;
    uint32_t csr, div, ctr, cc, top;
} sim_pwm_snapshot_v2_t;
typedef struct {
    uint32_t version, struct_size, available, block;
    sim_pio_snapshot_t state;
} sim_pio_snapshot_v2_t;
typedef struct {
    uint32_t version, struct_size, available, channel;
    sim_dma_channel_snapshot_t state;
} sim_dma_channel_snapshot_v2_t;
typedef struct {
    uint32_t version, struct_size, available, irq;
    uint32_t intr, inte, intf, ints;
} sim_dma_irq_snapshot_v2_t;
typedef struct {
    uint32_t version, struct_size, available, core;
    sim_core_snapshot_t state;
    uint32_t basepri, faultmask, msplim, psplim;
    uint32_t fp_registers[32], fpscr;
} sim_core_snapshot_v2_t;
typedef struct {
    uint32_t version, struct_size, available, core, bank;
    uint32_t enabled, pending, active, levels;
} sim_irq_bank_snapshot_v2_t;
typedef struct {
    uint32_t version, struct_size, available;
    uint32_t active_core, next_core, proc1_off, boot_stage, spinlocks;
    uint32_t spinlock_owner[32], doorbells[2];
} sim_multicore_snapshot_v2_t;
int sim_multicore_snapshot_v2(sim_t *sim, sim_multicore_snapshot_v2_t *out, size_t out_size);
typedef struct {
    uint32_t version, struct_size, available, core, region_count;
    uint32_t type, ctrl, rnr, mair[2], rbar[8], rlar[8];
    uint32_t cfsr, mmfar, hfsr, shcsr;
} sim_mpu_snapshot_v2_t;
int sim_mpu_snapshot_v2(sim_t *sim, uint32_t core, sim_mpu_snapshot_v2_t *out, size_t out_size);
typedef struct {
    uint32_t version, struct_size, available, core;
    uint32_t cfsr, hfsr, mmfar, bfar, shcsr;
} sim_fault_snapshot_v2_t;
int sim_fault_snapshot_v2(sim_t *sim, uint32_t core, sim_fault_snapshot_v2_t *out, size_t out_size);
typedef struct {
    uint32_t msp, psp, msplim, psplim, control, primask, basepri, faultmask;
    uint32_t vtor, cpacr, mpu_ctrl, mpu_rnr, mair[2], rbar[8], rlar[8];
    uint32_t cfsr, hfsr, mmfar, bfar, shcsr;
} sim_security_bank_v2_t;
typedef struct {
    uint32_t version, struct_size, available, core, secure;
    uint32_t sau_ctrl, sau_rnr, sau_rbar[8], sau_rlar[8];
    uint32_t nsacr, sfsr, sfar, aircr, itns[2];
    sim_security_bank_v2_t bank[2]; /* 0 Non-secure, 1 Secure */
} sim_security_snapshot_v2_t;
int sim_security_snapshot_v2(sim_t *sim, uint32_t core, sim_security_snapshot_v2_t *out, size_t out_size);
int sim_get_target_capabilities(uint32_t target_id, sim_capabilities_t *out, size_t out_size);
int sim_get_capabilities(sim_t *sim, sim_capabilities_t *out, size_t out_size);
sim_t *sim_create_target(uint32_t target_id, uint32_t clock_hz);
int sim_snapshot_v2(sim_t *sim, sim_snapshot_v2_t *out, size_t out_size);
int sim_pwm_snapshot_v2(sim_t *sim, uint32_t slice, sim_pwm_snapshot_v2_t *out, size_t out_size);
int sim_pio_snapshot_v2(sim_t *sim, uint32_t block, sim_pio_snapshot_v2_t *out, size_t out_size);
int sim_dma_channel_snapshot_v2(sim_t *sim, uint32_t channel, sim_dma_channel_snapshot_v2_t *out, size_t out_size);
int sim_dma_irq_snapshot_v2(sim_t *sim, uint32_t irq, sim_dma_irq_snapshot_v2_t *out, size_t out_size);
int sim_core_snapshot_v2(sim_t *sim, uint32_t core, sim_core_snapshot_v2_t *out, size_t out_size);
int sim_irq_bank_snapshot_v2(sim_t *sim, uint32_t core, uint32_t bank, sim_irq_bank_snapshot_v2_t *out, size_t out_size);
uint32_t sim_abi_version(void);
const char *sim_backend_identity(void);
sim_t *sim_create(uint32_t clock_hz);
void sim_destroy(sim_t *sim);
const char *sim_error(const sim_t *sim);
int sim_load_elf(sim_t *sim, const uint8_t *data, size_t length);
/* SDK 2.2.0 profile: flash+256 vectors, physical load addresses, ROM ABI shims.
 * Executes crt0/runtime, skips ROM boot/boot2. Reset retains the selected mode. */
int sim_load_elf_sdk(sim_t *sim, const uint8_t *data, size_t length);
/* Execute an external target-specific pinned ROM from its reset vectors. */
int sim_load_flash(sim_t *sim, const uint8_t *data, size_t length, const uint8_t *rom, size_t rom_length);
int sim_load_uf2(sim_t *sim, const uint8_t *data, size_t length, const uint8_t *rom, size_t rom_length);
int sim_reset(sim_t *sim);
int sim_run_until(sim_t *sim, uint64_t deadline_ns, uint32_t instruction_budget);
int sim_step(sim_t *sim);
int sim_snapshot(sim_t *sim, sim_snapshot_t *out);
int sim_peek_memory(sim_t *sim, uint32_t address, uint8_t *out, size_t length);
int sim_breakpoint(sim_t *sim, uint32_t address, int enabled);
int sim_connect_gpio(sim_t *sim, uint32_t pin, uint32_t net);
uint32_t sim_gpio_revision(sim_t *s, unsigned pin);
int sim_get_device_request(sim_t *sim, sim_device_request_t *out);
int sim_complete_device_request(sim_t *sim, uint64_t id, uint32_t value, int acknowledged);
int sim_schedule_gpio(sim_t *sim, uint64_t time_ns, uint32_t pin, uint32_t drive);
int sim_schedule_uart(sim_t *sim, uint64_t time_ns, uint32_t uart, uint32_t value);
int sim_schedule_adc(sim_t *sim, uint64_t time_ns, uint32_t channel, uint32_t value);
size_t sim_drain_events(sim_t *sim, sim_event_t *out, size_t capacity);
int sim_pio_snapshot(sim_t *sim, uint32_t block, sim_pio_snapshot_t *out);
int sim_dma_snapshot(sim_t *sim, sim_dma_snapshot_t *out);
int sim_cores_snapshot(sim_t *sim, sim_cores_snapshot_t *out);
/* CFFI END */
#endif
