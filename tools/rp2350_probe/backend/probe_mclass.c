/* Appended to qemu/target/arm/unicorn_arm.c in an isolated source copy only.
 * This uses the pinned source's types and named fields, never opaque offsets.
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "probe_mclass.h"

static uc_err probe_mclass_slot(uc_engine *uc, uint32_t version,
                               uint32_t field, uint32_t bank, uint32_t **slot)
{
    CPUARMState *env;
    if (!uc || !slot || version != UC_PROBE_MCLASS_VERSION || bank > 1 ||
        uc->arch != UC_ARCH_ARM || uc->cpu_model != UC_CPU_ARM_CORTEX_M33 ||
        !uc->init_done || !uc->cpu || uc->nested_level != 0) {
        return UC_ERR_ARG;
    }
    env = (CPUARMState *)uc->cpu->env_ptr;
    switch (field) {
    case UC_PROBE_MSPLIM: *slot = &env->v7m.msplim[bank]; break;
    case UC_PROBE_PSPLIM: *slot = &env->v7m.psplim[bank]; break;
    case UC_PROBE_CPACR: *slot = &env->v7m.cpacr[bank]; break;
    case UC_PROBE_FPCCR: *slot = &env->v7m.fpccr[bank]; break;
    case UC_PROBE_FPCAR: *slot = &env->v7m.fpcar[bank]; break;
    case UC_PROBE_FPDSCR: *slot = &env->v7m.fpdscr[bank]; break;
    case UC_PROBE_CFSR: *slot = &env->v7m.cfsr[bank]; break;
    case UC_PROBE_HFSR:
        if (bank != 0) return UC_ERR_ARG;
        *slot = &env->v7m.hfsr; break;
    case UC_PROBE_SECURE:
        if (bank != 0) return UC_ERR_ARG;
        *slot = &env->v7m.secure; break;
    default: return UC_ERR_ARG;
    }
    return UC_ERR_OK;
}

UNICORN_EXPORT uc_err uc_probe_mclass_read(uc_engine *uc, uint32_t version,
                                         uint32_t field, uint32_t bank,
                                         uint32_t *value)
{
    uint32_t *slot = NULL;
    uc_err err;
    if (!value) return UC_ERR_ARG;
    err = probe_mclass_slot(uc, version, field, bank, &slot);
    if (err == UC_ERR_OK) *value = *slot;
    return err;
}

UNICORN_EXPORT uc_err uc_probe_mclass_write(uc_engine *uc, uint32_t version,
                                          uint32_t field, uint32_t bank,
                                          uint32_t value)
{
    uint32_t *slot = NULL;
    uc_err err;
    if (field == UC_PROBE_SECURE) return UC_ERR_ARG;
    err = probe_mclass_slot(uc, version, field, bank, &slot);
    if (err != UC_ERR_OK) return err;
    /* Raw state changes can invalidate translated permission/FP assumptions.
     * This prototype trades performance for a simple, reliable stopped boundary.
     */
    err = uc_ctl_flush_tb(uc);
    if (err != UC_ERR_OK) return err;
    *slot = value;
    arm_rebuild_hflags((CPUARMState *)uc->cpu->env_ptr);
    return UC_ERR_OK;
}
