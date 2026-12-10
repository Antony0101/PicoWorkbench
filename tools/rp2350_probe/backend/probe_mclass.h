/* Phase 0 prototype API, built only into the isolated pinned Unicorn copy.
 * Raw backend-state access while stopped, not architectural PPB register writes.
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#ifndef UC_PROBE_MCLASS_H
#define UC_PROBE_MCLASS_H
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
    UC_PROBE_SECURE
};
/* Bank: 0 Non-secure, 1 Secure. HFSR/SECURE are unbanked and require bank 0.
 * SECURE is read-only. This API never changes security state. Call an ordinary
 * register API first to initialize the engine; calls during emulation fail.
 * Existing uc_reg_read/write remains the interface for general regs/stacks/masks.
 */
UNICORN_EXPORT uc_err uc_probe_mclass_read(uc_engine *, uint32_t version,
                                         uint32_t field, uint32_t bank,
                                         uint32_t *value);
UNICORN_EXPORT uc_err uc_probe_mclass_write(uc_engine *, uint32_t version,
                                          uint32_t field, uint32_t bank,
                                          uint32_t value);
#endif
