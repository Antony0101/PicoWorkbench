#include "rp2040_sim.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void put32(unsigned char *p, unsigned v) {
    for (unsigned i = 0; i < 4; i++) p[i] = (unsigned char)(v >> (8 * i));
}

static void target_contract(void) {
    _Static_assert(SIM_ABI_VERSION == 1, "Target API must preserve ABI-1");
    _Static_assert(sizeof(sim_snapshot_t) == 256, "ABI-1 snapshot layout changed");
    _Static_assert(offsetof(sim_snapshot_t, pwm) == 124, "ABI-1 PWM offset changed");
    sim_capabilities_t rp2040, rp2350, untouched;
    memset(&untouched, 0xa5, sizeof(untouched));
    rp2040 = untouched;
    assert(sim_get_target_capabilities(99, &rp2040, sizeof(rp2040)) < 0);
    assert(memcmp(&rp2040, &untouched, sizeof(rp2040)) == 0);
    assert(sim_get_target_capabilities(SIM_TARGET_RP2040, &rp2040, sizeof(rp2040) - 1) < 0);
    assert(memcmp(&rp2040, &untouched, sizeof(rp2040)) == 0);
    assert(sim_get_target_capabilities(SIM_TARGET_RP2040, NULL, sizeof(rp2040)) < 0);
    assert(sim_get_target_capabilities(SIM_TARGET_RP2040, &rp2040, sizeof(rp2040)) == 0);
    assert(sim_get_target_capabilities(SIM_TARGET_RP2350A_ARM_S, &rp2350, sizeof(rp2350)) == 0);
    assert(rp2040.version == 1 && rp2040.struct_size == sizeof(rp2040));
    assert(rp2040.execution_supported && rp2040.target_id == SIM_TARGET_RP2040);
    assert(rp2040.flash_size == 0x200000 && rp2040.ram_size == 0x42000);
    assert(rp2040.irq_count == 32 && rp2040.irq_bank_count == 1);
    assert(rp2040.pwm_slice_count == 8 && rp2040.pio_count == 2 && rp2040.dma_channel_count == 12);
    assert(rp2350.execution_supported && rp2350.target_id == SIM_TARGET_RP2350A_ARM_S);
    assert(rp2350.flash_base == 0x10000000 && rp2350.flash_size == 0x400000);
    assert(rp2350.ram_base == 0x20000000 && rp2350.ram_size == 0x82000);
    assert(rp2350.gpio_count == 30 && rp2350.core_count == 2 && rp2350.irq_count == 52 && rp2350.irq_bank_count == 2);
    assert(rp2350.pwm_slice_count == 12 && rp2350.pio_count == 3 && rp2350.pio_sm_count == 4);
    assert(rp2350.dma_channel_count == 16 && rp2350.dma_irq_count == 4 && rp2350.timer_count == 2);
    assert(rp2350.clock_max_hz == 150000000);
    struct { sim_capabilities_t caps; uint64_t tail[2]; } large;
    memset(&large, 0x5a, sizeof(large));
    assert(sim_get_target_capabilities(1, &large.caps, sizeof(large)) == 0);
    assert(large.tail[0] == UINT64_C(0x5a5a5a5a5a5a5a5a) && large.tail[1] == large.tail[0]);

    assert(sim_create_target(99, 1000000) == NULL);
    assert(sim_create_target(SIM_TARGET_RP2040, 133000001) == NULL);
    assert(sim_create_target(SIM_TARGET_RP2350A_ARM_S, 150000001) == NULL);
    assert(sim_create_target(SIM_TARGET_RP2350A_ARM_S, 999) == NULL);
    sim_t *old = sim_create(1000000), *next = sim_create_target(SIM_TARGET_RP2350A_ARM_S, 150000000);
    assert(old && next);
    sim_capabilities_t actual;
    assert(sim_get_capabilities(old, &actual, sizeof(actual)) == 0 && memcmp(&actual, &rp2040, sizeof(actual)) == 0);
    assert(sim_get_capabilities(next, &actual, sizeof(actual)) == 0 && memcmp(&actual, &rp2350, sizeof(actual)) == 0);
    assert(sim_get_capabilities(NULL, &actual, sizeof(actual)) < 0);
    sim_snapshot_v2_t snapshot;
    assert(sim_snapshot_v2(next, &snapshot, sizeof(snapshot)) == 0);
    assert(snapshot.version == 2 && snapshot.struct_size == sizeof(snapshot));
    assert(snapshot.available && snapshot.target_id == 1 && !snapshot.loaded);
    assert(snapshot.clock_hz == 150000000 && snapshot.stop_reason == SIM_NO_IMAGE);
    sim_snapshot_v2_t protected_snapshot;
    memset(&snapshot, 0xa5, sizeof(snapshot)); protected_snapshot = snapshot;
    assert(sim_snapshot_v2(next, &snapshot, sizeof(snapshot) - 1) < 0);
    assert(memcmp(&snapshot, &protected_snapshot, sizeof(snapshot)) == 0);
    assert(sim_snapshot_v2(NULL, &snapshot, sizeof(snapshot)) < 0);
    assert(sim_snapshot_v2(next, NULL, sizeof(snapshot)) < 0);

    sim_pwm_snapshot_v2_t pwm;
    for (unsigned slice = 0; slice < 12; slice++) {
        assert(sim_pwm_snapshot_v2(next, slice, &pwm, sizeof(pwm)) == 0);
        assert(pwm.slice == slice && pwm.available && !pwm.csr && pwm.div == 16 && pwm.top == 65535);
    }
    assert(sim_pwm_snapshot_v2(next, 12, &pwm, sizeof(pwm)) < 0);
    assert(sim_pwm_snapshot_v2(next, 0, &pwm, sizeof(pwm) - 1) < 0);
    sim_pio_snapshot_v2_t pio;
    for (unsigned block = 0; block < 3; block++) {
        assert(sim_pio_snapshot_v2(next, block, &pio, sizeof(pio)) == 0);
        assert(pio.block == block && pio.available && !pio.state.sm[3].enabled);
    }
    assert(sim_pio_snapshot_v2(next, 3, &pio, sizeof(pio)) < 0);
    sim_dma_channel_snapshot_v2_t channel;
    for (unsigned number = 0; number < 16; number++) {
        assert(sim_dma_channel_snapshot_v2(next, number, &channel, sizeof(channel)) == 0);
        assert(channel.channel == number && channel.available && !channel.state.ctrl);
    }
    assert(sim_dma_channel_snapshot_v2(next, 16, &channel, sizeof(channel)) < 0);
    sim_dma_irq_snapshot_v2_t irq;
    for (unsigned number = 0; number < 4; number++) {
        assert(sim_dma_irq_snapshot_v2(next, number, &irq, sizeof(irq)) == 0);
        assert(irq.irq == number && irq.available && !irq.intr && !irq.ints);
    }
    assert(sim_dma_irq_snapshot_v2(next, 4, &irq, sizeof(irq)) < 0);
    sim_core_snapshot_v2_t core;
    sim_irq_bank_snapshot_v2_t bank;
    for (unsigned number = 0; number < 2; number++) {
        assert(sim_core_snapshot_v2(next, number, &core, sizeof(core)) == 0);
        assert(core.core == number && core.available);
        for (unsigned index = 0; index < 2; index++) {
            assert(sim_irq_bank_snapshot_v2(next, number, index, &bank, sizeof(bank)) == 0);
            assert(bank.core == number && bank.bank == index && bank.available && !bank.enabled);
        }
    }
    assert(sim_core_snapshot_v2(next, 2, &core, sizeof(core)) < 0);
    assert(sim_irq_bank_snapshot_v2(next, 0, 2, &bank, sizeof(bank)) < 0);
    assert(sim_irq_bank_snapshot_v2(next, 2, 0, &bank, sizeof(bank)) < 0);

    sim_mpu_snapshot_v2_t mpu, mpu_copy;
    for (unsigned i = 0; i < 2; i++) {
        assert(sim_mpu_snapshot_v2(next, i, &mpu, sizeof(mpu)) == 0);
        assert(mpu.available && mpu.core == i && mpu.region_count == 8 && mpu.type == 0x800);
        assert(!mpu.ctrl && !mpu.cfsr && !mpu.mmfar && !mpu.rbar[7] && !mpu.rlar[7]);
    }
    memset(&mpu, 0xa5, sizeof(mpu)); mpu_copy = mpu;
    assert(sim_mpu_snapshot_v2(next, 2, &mpu, sizeof(mpu)) < 0);
    assert(!memcmp(&mpu, &mpu_copy, sizeof(mpu)));
    assert(sim_mpu_snapshot_v2(next, 0, &mpu, sizeof(mpu)-1) < 0);
    assert(!memcmp(&mpu, &mpu_copy, sizeof(mpu)));
    assert(sim_mpu_snapshot_v2(old, 1, &mpu, sizeof(mpu)) == 0 && !mpu.available && !mpu.region_count);

    sim_fault_snapshot_v2_t faults, faults_copy;
    for (unsigned i = 0; i < 2; i++) {
        assert(!sim_fault_snapshot_v2(next, i, &faults, sizeof(faults)));
        assert(faults.available && faults.core == i && faults.struct_size == sizeof(faults));
        assert(!faults.cfsr && !faults.hfsr && !faults.mmfar && !faults.bfar && !faults.shcsr);
    }
    memset(&faults, 0xa5, sizeof(faults)); faults_copy = faults;
    assert(sim_fault_snapshot_v2(next, 2, &faults, sizeof(faults)) < 0);
    assert(!memcmp(&faults, &faults_copy, sizeof(faults)));
    assert(sim_fault_snapshot_v2(next, 0, &faults, sizeof(faults)-1) < 0);
    assert(!memcmp(&faults, &faults_copy, sizeof(faults)));
    assert(!sim_fault_snapshot_v2(old, 1, &faults, sizeof(faults)) && !faults.available);

    /* Fixed ABI-1 arrays must reject the larger target without touching output. */
    sim_snapshot_t legacy, legacy_copy;
    memset(&legacy, 0xa5, sizeof(legacy)); legacy_copy = legacy;
    assert(sim_snapshot(next, &legacy) < 0 && memcmp(&legacy, &legacy_copy, sizeof(legacy)) == 0);
    sim_dma_snapshot_t dma, dma_copy;
    memset(&dma, 0xa5, sizeof(dma)); dma_copy = dma;
    assert(sim_dma_snapshot(next, &dma) < 0 && memcmp(&dma, &dma_copy, sizeof(dma)) == 0);
    sim_pio_snapshot_t legacy_pio, pio_copy;
    memset(&legacy_pio, 0xa5, sizeof(legacy_pio)); pio_copy = legacy_pio;
    assert(sim_pio_snapshot(next, 0, &legacy_pio) < 0 && memcmp(&legacy_pio, &pio_copy, sizeof(legacy_pio)) == 0);
    sim_cores_snapshot_t cores, cores_copy;
    memset(&cores, 0xa5, sizeof(cores)); cores_copy = cores;
    assert(sim_cores_snapshot(next, &cores) < 0 && memcmp(&cores, &cores_copy, sizeof(cores)) == 0);
    unsigned char bytes[4] = {0};
    assert(sim_peek_memory(next, 0x20000000, bytes, sizeof(bytes)) == 0);
    assert(sim_load_elf(next, bytes, sizeof(bytes)) < 0);
    assert(sim_load_elf_sdk(next, bytes, sizeof(bytes)) < 0);
    assert(sim_load_flash(next, bytes, sizeof(bytes), bytes, sizeof(bytes)) < 0);
    assert(sim_load_uf2(next, bytes, sizeof(bytes), bytes, sizeof(bytes)) < 0);
    assert(sim_reset(next) == 0 && sim_run_until(next, 1, 1) == SIM_NO_IMAGE && sim_step(next) == SIM_NO_IMAGE);
    assert(sim_connect_gpio(next, 0, 0) == 0 && sim_breakpoint(next, 0x10000000, 1) == 0);
    assert(sim_schedule_gpio(next, 0, 0, SIM_LOW) == 0 && sim_schedule_uart(next, 0, 0, 'A') == 0);
    assert(sim_schedule_adc(next, 0, 5, 0) < 0);
    assert(sim_schedule_adc(next, 0, 4, 4095) == 0);
    assert(sim_reset(next) == 0);
    assert(sim_snapshot_v2(next, &snapshot, sizeof(snapshot)) == 0);
    assert(snapshot.stop_reason == SIM_NO_IMAGE && !snapshot.loaded && !snapshot.instructions && !snapshot.time_ns);

    /* RP2040 versioned results agree with unchanged legacy inspection. */
    assert(sim_snapshot(old, &legacy) == 0 && sim_snapshot_v2(old, &snapshot, sizeof(snapshot)) == 0);
    assert(snapshot.available && snapshot.target_id == 0);
    assert(memcmp(snapshot.registers, legacy.registers, sizeof(snapshot.registers)) == 0);
    for (unsigned slice = 0; slice < 8; slice++) {
        assert(sim_pwm_snapshot_v2(old, slice, &pwm, sizeof(pwm)) == 0 && pwm.available);
        assert(pwm.csr == legacy.pwm[slice][0] && pwm.div == legacy.pwm[slice][1]);
        assert(pwm.cc == legacy.pwm[slice][2] && pwm.top == legacy.pwm[slice][3]);
    }
    assert(sim_pwm_snapshot_v2(old, 8, &pwm, sizeof(pwm)) < 0);
    assert(sim_dma_snapshot(old, &dma) == 0);
    for (unsigned number = 0; number < 12; number++) {
        assert(sim_dma_channel_snapshot_v2(old, number, &channel, sizeof(channel)) == 0);
        assert(channel.available && memcmp(&channel.state, &dma.channels[number], sizeof(channel.state)) == 0);
    }
    assert(sim_dma_channel_snapshot_v2(old, 12, &channel, sizeof(channel)) < 0);
    assert(sim_dma_irq_snapshot_v2(old, 2, &irq, sizeof(irq)) < 0);
    assert(sim_pio_snapshot_v2(old, 2, &pio, sizeof(pio)) < 0);
    assert(sim_core_snapshot_v2(old, 0, &core, sizeof(core)) == 0 && core.available && core.state.launched);
    assert(sim_irq_bank_snapshot_v2(old, 0, 0, &bank, sizeof(bank)) == 0 && bank.available);
    assert(sim_irq_bank_snapshot_v2(old, 0, 1, &bank, sizeof(bank)) < 0);
    sim_destroy(old); sim_destroy(next);
}
static int fixture_smoke(const char *path, int sdk) {
    FILE *file = fopen(path, "rb");
    if (!file) { perror(path); return 1; }
    assert(fseek(file, 0, SEEK_END) == 0);
    long length = ftell(file);
    assert(length > 0 && length < 16 * 1024 * 1024);
    rewind(file);
    unsigned char *data = malloc((size_t)length);
    assert(data && fread(data, 1, (size_t)length, file) == (size_t)length);
    fclose(file);
    sim_t *s = sim_create(1000000);
    assert(s && (sdk ? sim_load_elf_sdk(s, data, (size_t)length) : sim_load_elf(s, data, (size_t)length)) == 0);
    free(data);
    assert(sim_schedule_gpio(s, 3000000, 14, SIM_LOW) == 0);
    assert(sim_schedule_adc(s, 0, 0, 2321) == 0);
    sim_event_t *events = malloc(8192 * sizeof(*events));
    assert(events);
    sim_snapshot_t state;
    for (;;) {
        int reason = sim_run_until(s, 1000000000, 10000);
        if (reason == SIM_FAULT) { fprintf(stderr, "%s\n", sim_error(s)); free(events); sim_destroy(s); return 1; }
        sim_drain_events(s, events, 8192);
        if (reason == SIM_DEVICE_REQUEST) {
            sim_device_request_t r;
            assert(sim_get_device_request(s, &r) == 1);
            assert(sim_complete_device_request(s, r.id, r.bus ? r.value : 0x42, r.bus || r.target == 0x48) == 0);
        }
        assert(sim_snapshot(s, &state) == 0 && state.dropped_events == 0);
        if (reason == SIM_BREAKPOINT || reason == SIM_IDLE || state.time_ns >= 1000000000) break;
    }
    printf("fixture passed: %s (%llu instructions)\n", path, (unsigned long long)state.instructions);
    free(events); sim_destroy(s); return 0;
}

static void pico2_sdk_image(const char *path) {
    FILE *file = fopen(path, "rb"); assert(file);
    assert(fseek(file, 0, SEEK_END) == 0);
    long length = ftell(file); assert(length > 0);
    rewind(file);
    unsigned char *data = malloc((size_t)length); assert(data);
    assert(fread(data, 1, (size_t)length, file) == (size_t)length);
    fclose(file);
    sim_t *s = sim_create_target(SIM_TARGET_RP2350A_ARM_S, 1000000); assert(s);
    assert(sim_load_elf_sdk(s, data, (size_t)length) == 0); free(data);
    for (unsigned repeat = 0; repeat < 2; repeat++) {
        int reason = SIM_BUDGET;
        unsigned loops = 0, uart = 0;
        while (reason == SIM_BUDGET && loops++ < 1000) {
            reason = sim_run_until(s, 1100000000, repeat ? 257 : 4096);
            sim_event_t events[128]; size_t count;
            while ((count = sim_drain_events(s, events, 128)))
                for (size_t i = 0; i < count; i++) uart += events[i].kind == SIM_EVENT_UART;
        }
        if (reason != SIM_DEADLINE) fprintf(stderr, "%s\n", sim_error(s));
        assert(reason == SIM_DEADLINE && uart > 0);
        sim_core_snapshot_v2_t core;
        assert(sim_core_snapshot_v2(s, 0, &core, sizeof(core)) == 0 && core.available);
        assert(core.state.vtor >= 0x20000000 && core.state.vtor < 0x20082000);
        assert(core.msplim == 0); /* Upstream SDK default: guards off. */
        assert(sim_reset(s) == 0);
    }
    sim_destroy(s);
    puts("Pico 2 SDK native image contract passed");
}

static void pico2_math_image(const char *path, uint32_t results, uint32_t nested) {
    FILE *file = fopen(path, "rb"); assert(file);
    assert(fseek(file, 0, SEEK_END) == 0);
    long length = ftell(file); assert(length > 0); rewind(file);
    uint8_t *data = malloc((size_t)length); assert(data);
    assert(fread(data, 1, (size_t)length, file) == (size_t)length); fclose(file);
    sim_t *s = sim_create_target(SIM_TARGET_RP2350A_ARM_S, 1000000); assert(s);
    assert(sim_load_elf_sdk(s, data, (size_t)length) == 0); free(data);
    const double expected[7] = {3.75, -1.25, 3.125, .5, 1.5811388300841898, 3.25, 3.75};
    for (unsigned repeat = 0; repeat < 2; repeat++) {
        int reason = SIM_BUDGET;
        unsigned loops = 0;
        while (reason == SIM_BUDGET && loops++ < 1000)
            reason = sim_run_until(s, 100000000, repeat ? 257 : 4096);
        if (reason != SIM_BREAKPOINT) fprintf(stderr, "%s\n", sim_error(s));
        assert(reason == SIM_BREAKPOINT);
        double actual[7], inner;
        assert(sim_peek_memory(s, results, (uint8_t *)actual, sizeof(actual)) == 0);
        assert(memcmp(actual, expected, sizeof(actual)) == 0);
        assert(sim_peek_memory(s, nested, (uint8_t *)&inner, sizeof(inner)) == 0 && inner == 3.125);
        assert(sim_reset(s) == 0);
    }
    sim_destroy(s);
    puts("Pico 2 SDK DCP interrupted math native contract passed");
}

static void pico2_late_phase_image(const char *path, int multicore) {
    FILE *file = fopen(path, "rb"); assert(file);
    assert(fseek(file, 0, SEEK_END) == 0); long length = ftell(file); rewind(file);
    unsigned char *bytes = malloc((size_t)length); assert(bytes);
    assert(fread(bytes, 1, (size_t)length, file) == (size_t)length); fclose(file);
    sim_t *s = sim_create_target(SIM_TARGET_RP2350A_ARM_S, 150000000); assert(s);
    assert(sim_load_elf_sdk(s, bytes, (size_t)length) == 0); free(bytes);
    unsigned lines = 0, edges = 0; int reason = SIM_BUDGET;
    for (unsigned n = 0; n < 100000 && reason == SIM_BUDGET; n++) {
        reason = sim_run_until(s, 3000000000ull, 257);
        if (reason == SIM_FAULT) fprintf(stderr, "%s\n", sim_error(s));
        assert(reason == SIM_BUDGET || reason == SIM_BREAKPOINT);
        sim_event_t events[4096]; size_t count = sim_drain_events(s, events, 4096);
        for (size_t i = 0; i < count; i++) {
            if (events[i].kind == SIM_EVENT_UART && events[i].value == 10) lines++;
            if (events[i].kind == SIM_EVENT_GPIO && events[i].source == 25 && events[i].value <= 1) edges++;
        }
    }
    assert(reason == SIM_BREAKPOINT && edges >= 5);
    sim_multicore_snapshot_v2_t meta;
    assert(sim_multicore_snapshot_v2(s, &meta, sizeof(meta)) == 0 && meta.available && !meta.spinlocks);
    sim_core_snapshot_v2_t core;
    assert(sim_core_snapshot_v2(s, 1, &core, sizeof(core)) == 0 && core.available);
    if (multicore) assert(core.state.launched && core.state.instructions && meta.boot_stage == 6 && lines == 8);
    else {
        assert(!core.state.launched);
        for (unsigned ch = 13; ch <= 15; ch += 2) {
            sim_dma_channel_snapshot_v2_t dma;
            assert(sim_dma_channel_snapshot_v2(s, ch, &dma, sizeof(dma)) == 0 && dma.available);
            assert(!dma.state.remaining && !(dma.state.ctrl & (1u << 26)));
        }
        sim_pio_snapshot_v2_t pio;
        assert(sim_pio_snapshot_v2(s, 2, &pio, sizeof(pio)) == 0 && pio.available && !pio.state.sm[3].enabled);
    }
    assert(sim_reset(s) == 0);
    assert(sim_multicore_snapshot_v2(s, &meta, sizeof(meta)) == 0 && meta.boot_stage == 0 && !meta.doorbells[0] && !meta.doorbells[1]);
    assert(sim_core_snapshot_v2(s, 1, &core, sizeof(core)) == 0 && !core.state.launched);
    sim_destroy(s); puts("Pico 2 PIO/DMA or two-core SDK native oracle passed");
}

static void pico2_mpu_image(const char *path, int sdk) {
    FILE *file = fopen(path, "rb"); assert(file);
    assert(!fseek(file, 0, SEEK_END)); long length = ftell(file); rewind(file);
    unsigned char *data = malloc((size_t)length); assert(data);
    assert(fread(data, 1, (size_t)length, file) == (size_t)length); fclose(file);
    for (unsigned run = 0; run < 2; run++) {
        sim_t *s = sim_create_target(SIM_TARGET_RP2350A_ARM_S, 150000000); assert(s);
        assert((sdk ? sim_load_elf_sdk(s, data, (size_t)length) : sim_load_elf(s, data, (size_t)length)) == 0);
        int reason = SIM_BUDGET;
        unsigned budget = run ? 4096 : 7;
        for (unsigned n = 0; n < 100000 && reason == SIM_BUDGET; n++) reason = sim_run_until(s, 100000000, budget);
        if (reason == SIM_FAULT) fprintf(stderr, "%s\n", sim_error(s));
        assert(reason == SIM_BREAKPOINT);
        sim_mpu_snapshot_v2_t mpu;
        assert(!sim_mpu_snapshot_v2(s, 0, &mpu, sizeof(mpu)) && mpu.available && mpu.ctrl == 5);
        assert(mpu.type == 0x800 && mpu.region_count == 8 && mpu.cfsr == 0x82 && !mpu.hfsr);
        assert((mpu.rbar[7] & 5) == 5 && mpu.mmfar == (mpu.rbar[7] & ~31u));
        uint8_t bytes[4]; assert(!sim_peek_memory(s, mpu.mmfar, bytes, 4));
        assert(bytes[0] == 0xdd && bytes[1] == 0xcc && bytes[2] == 0xbb && bytes[3] == 0xaa);
        assert(!sim_mpu_snapshot_v2(s, 1, &mpu, sizeof(mpu)) && !mpu.ctrl && !mpu.cfsr);
        assert(!sim_reset(s));
        assert(!sim_mpu_snapshot_v2(s, 0, &mpu, sizeof(mpu)) && !mpu.ctrl && !mpu.rbar[7] && !mpu.cfsr);
        sim_destroy(s);
    }
    free(data); puts("Pico 2 Secure MPU native recovery and reset oracle passed");
}

static void pico2_user_image(const char *path, int sdk) {
    FILE *file = fopen(path, "rb"); assert(file);
    assert(!fseek(file, 0, SEEK_END)); long length = ftell(file); rewind(file);
    unsigned char *data = malloc((size_t)length); assert(data);
    assert(fread(data, 1, (size_t)length, file) == (size_t)length); fclose(file);
    for (unsigned run = 0; run < 2; run++) {
        sim_t *s = sim_create_target(SIM_TARGET_RP2350A_ARM_S, 150000000); assert(s);
        assert(!(sdk ? sim_load_elf_sdk(s, data, (size_t)length) : sim_load_elf(s, data, (size_t)length)));
        int reason = SIM_BUDGET;
        for (unsigned n = 0; n < 100000 && reason == SIM_BUDGET; n++) reason = sim_run_until(s, 100000000, run ? 4096 : 7);
        if (reason == SIM_FAULT) fprintf(stderr, "%s\n", sim_error(s));
        assert(reason == SIM_BREAKPOINT);
        sim_mpu_snapshot_v2_t mpu; sim_core_snapshot_v2_t core; sim_fault_snapshot_v2_t faults;
        assert(!sim_mpu_snapshot_v2(s, 0, &mpu, sizeof(mpu)) && mpu.ctrl == 5 && mpu.cfsr == 0x82);
        assert(mpu.mmfar == (mpu.rbar[2] & ~31u) && (mpu.rbar[2] & 7) == 1);
        assert(!sim_core_snapshot_v2(s, 0, &core, sizeof(core)) && !(core.state.control & 1));
        assert(!sim_fault_snapshot_v2(s, 0, &faults, sizeof(faults)) && faults.cfsr == 0x82 && !faults.bfar && !faults.hfsr);
        uint8_t bytes[4]; assert(!sim_peek_memory(s, mpu.mmfar, bytes, 4));
        assert(bytes[0] == 0x88 && bytes[1] == 0x77 && bytes[2] == 0x66 && bytes[3] == 0x55);
        sim_snapshot_v2_t state; assert(!sim_snapshot_v2(s, &state, sizeof(state)) && (state.gpio_out & (1u << 25)));
        assert(!sim_reset(s));
        for (unsigned c = 0; c < 2; c++) {
            assert(!sim_fault_snapshot_v2(s, c, &faults, sizeof(faults)) && !faults.cfsr && !faults.bfar && !faults.hfsr);
            assert(!sim_core_snapshot_v2(s, c, &core, sizeof(core)) && !core.state.control);
        }
        sim_destroy(s);
    }
    free(data); puts("Pico 2 Secure user mode, SVC and MPU native oracle passed");
}

int main(int argc, char **argv) {
    if (argc == 3 && strcmp(argv[1], "--pico2-user") == 0) { pico2_user_image(argv[2], 0); return 0; }
    if (argc == 3 && strcmp(argv[1], "--pico2-sdk-user") == 0) { pico2_user_image(argv[2], 1); return 0; }
    if (argc == 3 && strcmp(argv[1], "--pico2-mpu") == 0) { pico2_mpu_image(argv[2], 0); return 0; }
    if (argc == 3 && strcmp(argv[1], "--pico2-sdk-mpu") == 0) { pico2_mpu_image(argv[2], 1); return 0; }
    if (argc == 3 && strcmp(argv[1], "--pico2-multicore") == 0) { pico2_late_phase_image(argv[2], 1); return 0; }
    if (argc == 3 && strcmp(argv[1], "--pico2-pio-dma") == 0) { pico2_late_phase_image(argv[2], 0); return 0; }
    if (argc == 5 && strcmp(argv[1], "--pico2-math") == 0) {
        pico2_math_image(argv[2], (uint32_t)strtoul(argv[3], NULL, 0), (uint32_t)strtoul(argv[4], NULL, 0)); return 0;
    }
    if (argc == 3 && strcmp(argv[1], "--pico2-sdk") == 0) { pico2_sdk_image(argv[2]); return 0; }
    if (argc == 2) return fixture_smoke(argv[1], 0);
    if (argc == 3 && strcmp(argv[1], "--sdk") == 0) return fixture_smoke(argv[2], 1);
    target_contract();
    unsigned char elf[268] = {0};
    memcpy(elf, "\177ELF\1\1\1", 7);
    elf[16] = 2; elf[18] = 40; elf[20] = 1;
    put32(elf + 24, 0x10000009); put32(elf + 28, 52);
    elf[40] = 52; elf[42] = 32; elf[44] = 1;
    put32(elf + 52, 1); put32(elf + 56, 256);
    put32(elf + 60, 0x10000000); put32(elf + 64, 0x10000000);
    put32(elf + 68, 12); put32(elf + 72, 12); put32(elf + 76, 5);
    put32(elf + 256, 0x20042000); put32(elf + 260, 0x10000009);
    elf[264] = 42; elf[265] = 0x20; /* movs r0, #42 */
    elf[266] = 0xfe; elf[267] = 0xe7; /* b . */
    assert(sim_abi_version() == 1);
    assert(sim_create(0) == NULL);
    sim_t *s = sim_create(1000000), *other = sim_create(1000000);
    assert(s && other);
    sim_pio_snapshot_t pio;
    assert(sim_pio_snapshot(s, 0, &pio) == 0);
    assert(pio.irq == 0 && pio.out == 0 && pio.oe == 0);
    for (unsigned i = 0; i < 4; i++) {
        assert(pio.sm[i].clkdiv == 0x10000 && pio.sm[i].out_count == 32);
        assert(!pio.sm[i].enabled && !pio.sm[i].tx_count && !pio.sm[i].rx_count);
    }
    assert(sim_pio_snapshot(s, 1, &pio) == 0);
    assert(sim_pio_snapshot(s, 2, &pio) < 0);
    assert(sim_pio_snapshot(NULL, 0, &pio) < 0);
    assert(sim_pio_snapshot(s, 0, NULL) < 0);
    sim_dma_snapshot_t dma;
    assert(sim_dma_snapshot(s, &dma) == 0 && dma.intr == 0);
    for (unsigned i = 0; i < 12; i++) {
        assert(dma.channels[i].ctrl == 0 && dma.channels[i].reload == 0);
        assert(dma.channels[i].remaining == 0 && !dma.channels[i].waiting);
    }
    assert(sim_dma_snapshot(NULL, &dma) < 0);
    assert(sim_dma_snapshot(s, NULL) < 0);
    sim_cores_snapshot_t cores;
    assert(sim_cores_snapshot(s, &cores) == 0);
    assert(cores.core[0].launched && !cores.core[1].launched);
    assert(cores.core[0].registers[13] == 0x20042000 && !cores.spinlocks);
    assert(cores.core[0].fifo_status == 2 && cores.core[1].fifo_status == 2);
    assert(sim_cores_snapshot(NULL, &cores) < 0);
    assert(sim_cores_snapshot(s, NULL) < 0);
    assert(sim_run_until(s, 10000, 10) == SIM_NO_IMAGE);
    assert(sim_load_elf(s, elf, sizeof(elf)) == 0);
    assert(sim_step(s) == SIM_BUDGET);
    sim_snapshot_t state;
    assert(sim_snapshot(s, &state) == 0);
    assert(state.registers[0] == 42 && state.instructions == 1 && state.time_ns == 1000);
    assert(sim_snapshot(other, &state) == 0 && state.registers[0] == 0);
    unsigned char value[4];
    assert(sim_peek_memory(s, 0x40034000, value, 4) == 0);
    assert(sim_schedule_uart(s, 1000, 0, 'A') == 0);
    assert(sim_run_until(s, 1000, 0) == SIM_DEADLINE);
    assert(sim_peek_memory(s, 0x40034000, value, 4) == 0 && value[0] == 'A');
    assert(sim_peek_memory(s, 0x40034000, value, 4) == 0 && value[0] == 'A');
    assert(sim_peek_memory(s, 0x40034004, value, 4) < 0);
    assert(sim_breakpoint(s, 0x1000000a, 1) == 0);
    assert(sim_run_until(s, 10000, 10) == SIM_BREAKPOINT);
    assert(sim_reset(s) == 0);
    assert(sim_snapshot(s, &state) == 0 && state.instructions == 0);
    assert(sim_load_elf(s, elf, 20) < 0);
    assert(sim_reset(s) == 0);
    assert(sim_step(s) == SIM_BUDGET);
    unsigned char sdk[524] = {0};
    memcpy(sdk, elf, 256); memcpy(sdk + 512, elf + 256, 12);
    put32(sdk + 24, 0x10000109); put32(sdk + 516, 0x10000109);
    put32(sdk + 68, 268); put32(sdk + 72, 268);
    assert(sim_load_elf_sdk(NULL, sdk, sizeof(sdk)) < 0);
    assert(sim_load_elf_sdk(s, NULL, sizeof(sdk)) < 0);
    assert(sim_load_elf_sdk(s, sdk, sizeof(sdk)) == 0);
    assert(sim_step(s) == SIM_BUDGET);
    assert(sim_snapshot(s, &state) == 0 && state.registers[0] == 42);
    assert(sim_peek_memory(s, 0x10, value, 4) == 0 && value[0] == 'M' && value[1] == 'u');
    assert(sim_peek_memory(s, 0x7fe, value, 1) == 0 && value[0] == 32);
    assert(sim_peek_memory(s, 0x800, value, 4) == 0 && value[0] == 1 && value[1] == 4);
    assert(sim_peek_memory(s, 0x900, value, 4) == 0 && value[0] == 1 && value[1] == 5);
    sim_destroy(other); sim_destroy(s); sim_destroy(NULL);
    puts("engine contract passed");
    return 0;
}
