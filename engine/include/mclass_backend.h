/* Stopped-state API for the pinned private Arm backend.
 * Raw backend-state access while stopped, not architectural PPB register writes.
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#ifndef PICOWORKBENCH_MCLASS_BACKEND_H
#define PICOWORKBENCH_MCLASS_BACKEND_H
#include "unicorn/unicorn.h"
#define UC_PROBE_MCLASS_VERSION 1u
enum uc_probe_mclass_field {
    UC_PROBE_MSPLIM = 1,
    UC_PROBE_PSPLIM,
    UC_PROBE_CPACR,
    UC_PROBE_FPCCR,
    UC_PROBE_FPCAR,
    UC_PROBE_FPDSCR,
    UC_PROBE_CFSR,
    UC_PROBE_HFSR,
    UC_PROBE_SECURE,
    UC_PROBE_EXCEPTION,
    UC_PROBE_EXCLUSIVE_ADDRESS, /* bank 0; writing UINT32_MAX clears monitor */
    UC_PROBE_FAULT_ADDRESS, /* bank 0, read-only normalized abort address */
    /* Raw stopped-state access, unaffected by guest MRS/MSR privilege rules. */
    UC_PROBE_MSP,
    UC_PROBE_PSP,
    UC_PROBE_CONTROL,
    UC_PROBE_PRIMASK,
    UC_PROBE_BASEPRI,
    UC_PROBE_FAULTMASK,
    UC_PROBE_NSACR, /* unbanked, bank 0 */
    UC_PROBE_SFSR,
    UC_PROBE_SFAR,
    UC_PROBE_FAULT_STATUS /* unbanked, normalized backend abort FSR */
};
/* Stable normalized trap values; QEMU exception numbers stay private. */
enum uc_probe_mclass_exception {
    UC_PROBE_EXCEPTION_NONE = 0,
    UC_PROBE_EXCEPTION_STACK_LIMIT,
    UC_PROBE_EXCEPTION_OTHER,
    UC_PROBE_EXCEPTION_UNDEFINED,
    UC_PROBE_EXCEPTION_NO_COPROCESSOR,
    UC_PROBE_EXCEPTION_MEMORY_DATA,
    UC_PROBE_EXCEPTION_MEMORY_FETCH
};
/* Bank: 0 Non-secure, 1 Secure. HFSR/SECURE are unbanked and require bank 0.
 * EXCEPTION is unbanked and requires bank 0. SECURE/EXCEPTION are read-only.
 * This API never changes security state. Call an ordinary
 * register API first to initialize the engine; calls during emulation fail.
 * General regs/XPSR/FP use uc_reg_read/write. Raw stacks/control/masks use
 * the appended fields: the public API applies guest privilege restrictions.
 */
UNICORN_EXPORT uc_err uc_probe_mclass_read(uc_engine *, uint32_t version,
                                         uint32_t field, uint32_t bank,
                                         uint32_t *value);
UNICORN_EXPORT uc_err uc_probe_mclass_write(uc_engine *, uint32_t version,
                                          uint32_t field, uint32_t bank,
                                          uint32_t value);
/* RP2350's eight-region PMSAv8 subset. Calls are stopped-state only. Native
 * backend contexts preserve the region arrays in both security banks. */
#define UC_PROBE_MPU_REGIONS 8u
typedef struct {
    uint32_t ctrl, rnr, mair[2], rbar[8], rlar[8];
} uc_probe_mclass_mpu_t;
UNICORN_EXPORT uc_err uc_probe_mclass_mpu_read(uc_engine *, uint32_t version,
    uint32_t bank, uc_probe_mclass_mpu_t *);
UNICORN_EXPORT uc_err uc_probe_mclass_mpu_write(uc_engine *, uint32_t version,
    uint32_t bank, const uc_probe_mclass_mpu_t *);
/* Access: 0 read, 1 write, 2 fetch. UC_ERR_*_PROT and first denied address on
 * permission failure; UC_ERR_OK on success; UC_ERR_ARG for invalid input.
 * This is a side-effect-free MPU query, not a guest read or SAU transition. */
UNICORN_EXPORT uc_err uc_probe_mclass_mpu_access(uc_engine *, uint32_t version,
    uint32_t address, uint32_t length, uint32_t access, uint32_t *fault_address);
/* Explicit destination privilege for host-owned exception unstacking. */
UNICORN_EXPORT uc_err uc_probe_mclass_mpu_access_as(uc_engine *, uint32_t version,
    uint32_t address, uint32_t length, uint32_t access, uint32_t privileged,
    uint32_t *fault_address);
typedef struct {
    uint32_t ctrl, rnr, rbar[8], rlar[8];
} uc_probe_mclass_sau_t;
UNICORN_EXPORT uc_err uc_probe_mclass_sau_read(uc_engine *, uint32_t version, uc_probe_mclass_sau_t *);
UNICORN_EXPORT uc_err uc_probe_mclass_sau_write(uc_engine *, uint32_t version, const uc_probe_mclass_sau_t *);
/* Security switch only; the controller validates the originating instruction. */
UNICORN_EXPORT uc_err uc_probe_mclass_security(uc_engine *, uint32_t version, uint32_t secure);
/* Attribute bits: 0 Non-secure, 1 NSC, 2 SAU region valid, 3 IDAU exempt.
 * Region number in bits 15:8. Lookup is side-effect-free. */
UNICORN_EXPORT uc_err uc_probe_mclass_attribution(uc_engine *, uint32_t version,
    uint32_t address, uint32_t fetch, uint32_t *attributes);
typedef struct {
    uint32_t enabled, core, force, xip, permission[64];
} uc_probe_mclass_bus_t;
UNICORN_EXPORT uc_err uc_probe_mclass_bus_write(uc_engine *, uint32_t version, const uc_probe_mclass_bus_t *);
/* Only from a native C MMIO callback while the CPU is executing. A valid call
 * raises a precise external abort and does not return to the callback. */
UNICORN_EXPORT uc_err uc_probe_mclass_bus_fault(uc_engine *, uint32_t version, uint32_t address);
/* Full CPU translation for host-owned frame/shortcut accesses. Fault kind:
 * 1 MPU, 2 security attribution, 3 bus, 4 NSC instruction entry. */
UNICORN_EXPORT uc_err uc_probe_mclass_access(uc_engine *, uint32_t version,
    uint32_t address,uint32_t length,uint32_t access,uint32_t secure,uint32_t privileged,
    uint32_t *fault_address,uint32_t *fault_kind);
#endif
