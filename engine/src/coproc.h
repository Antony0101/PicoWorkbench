/* RP2350 coprocessors in the single Secure privileged Arm profile. */
#ifndef SIM_RP2350_COPROC_H
#define SIM_RP2350_COPROC_H
#include "sim_internal.h"

typedef struct {
    uint64_t xm, ym;
    int32_t xe, ye;
    uint32_t xf, yf, status;
} dcp_t;
typedef struct {
    dcp_t dcp;
    uint64_t salt[2];
    bool salt_valid[2], rcp_faulted;
    uint8_t count;
} coproc_t;

/* 0: rejected with diagnostic, 1: completed, 2: RCP NMI trigger.
 * Core register/flag transfers are included; PC/IT retirement belongs to M33.
 */
int sim_coproc_execute(sim_t *s, coproc_t *state, uint16_t first, uint16_t second);
#endif
