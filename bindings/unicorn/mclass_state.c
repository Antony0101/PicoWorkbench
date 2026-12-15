/* Appended to qemu/target/arm/unicorn_arm.c in the pinned private Arm backend.
 * This uses the pinned source's types and named fields, never opaque offsets.
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "mclass_backend.h"
#include "internals.h"
#include "exec/exec-all.h"

static bool probe_mclass_valid(uc_engine *uc, uint32_t version, uint32_t bank)
{
    return uc && version == UC_PROBE_MCLASS_VERSION && bank <= 1 &&
           uc->arch == UC_ARCH_ARM && uc->cpu_model == UC_CPU_ARM_CORTEX_M33 &&
           uc->init_done && uc->cpu && uc->nested_level == 0;
}

static uc_err probe_mclass_slot(uc_engine *uc, uint32_t version,
                               uint32_t field, uint32_t bank, uint32_t **slot)
{
    CPUARMState *env;
    if (!slot || !probe_mclass_valid(uc, version, bank)) {
        return UC_ERR_ARG;
    }
    env = (CPUARMState *)uc->cpu->env_ptr;
    switch (field) {
    case UC_PROBE_NSACR:
        if (bank) return UC_ERR_ARG;
        *slot = &env->v7m.nsacr; break;
    case UC_PROBE_SFSR:
        if (bank) return UC_ERR_ARG;
        *slot = &env->v7m.sfsr; break;
    case UC_PROBE_SFAR:
        if (bank) return UC_ERR_ARG;
        *slot = &env->v7m.sfar; break;
    case UC_PROBE_MSP:
    case UC_PROBE_PSP:
        if (bank != env->v7m.secure) {
            *slot = field == UC_PROBE_MSP ? &env->v7m.other_ss_msp : &env->v7m.other_ss_psp;
        } else {
            bool psp = field == UC_PROBE_PSP;
            *slot = psp == v7m_using_psp(env) ? &env->regs[13] : &env->v7m.other_sp;
        }
        break;
    case UC_PROBE_CONTROL: *slot = &env->v7m.control[bank]; break;
    case UC_PROBE_PRIMASK: *slot = &env->v7m.primask[bank]; break;
    case UC_PROBE_BASEPRI: *slot = &env->v7m.basepri[bank]; break;
    case UC_PROBE_FAULTMASK: *slot = &env->v7m.faultmask[bank]; break;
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
    if (field == UC_PROBE_FAULT_ADDRESS || field == UC_PROBE_FAULT_STATUS) {
        if (bank != 0 || !probe_mclass_valid(uc, version, bank)) return UC_ERR_ARG;
        CPUARMState *env = (CPUARMState *)uc->cpu->env_ptr;
        *value = field == UC_PROBE_FAULT_ADDRESS ? (uint32_t)env->exception.vaddress : env->exception.fsr;
        return UC_ERR_OK;
    }
    if (field == UC_PROBE_EXCLUSIVE_ADDRESS) {
        if (bank != 0 || !probe_mclass_valid(uc, version, bank)) return UC_ERR_ARG;
        *value = (uint32_t)((CPUARMState *)uc->cpu->env_ptr)->exclusive_addr;
        return UC_ERR_OK;
    }
    if (field == UC_PROBE_EXCEPTION) {
        if (bank != 0 || !probe_mclass_valid(uc, version, bank)) return UC_ERR_ARG;
        *value = uc->cpu->exception_index < 0 ? UC_PROBE_EXCEPTION_NONE :
                 uc->cpu->exception_index == EXCP_STKOF ? UC_PROBE_EXCEPTION_STACK_LIMIT :
                 uc->cpu->exception_index == EXCP_UDEF ? UC_PROBE_EXCEPTION_UNDEFINED :
                 uc->cpu->exception_index == EXCP_NOCP ? UC_PROBE_EXCEPTION_NO_COPROCESSOR :
                 uc->cpu->exception_index == EXCP_DATA_ABORT ? UC_PROBE_EXCEPTION_MEMORY_DATA :
                 uc->cpu->exception_index == EXCP_PREFETCH_ABORT ? UC_PROBE_EXCEPTION_MEMORY_FETCH :
                 UC_PROBE_EXCEPTION_OTHER;
        return UC_ERR_OK;
    }
    err = probe_mclass_slot(uc, version, field, bank, &slot);
    if (err == UC_ERR_OK) {
        *value = *slot;
        if (field==UC_PROBE_CONTROL && !bank) *value=(*value&~12u)|(((CPUARMState *)uc->cpu->env_ptr)->v7m.control[1]&4);
    }
    return err;
}

UNICORN_EXPORT uc_err uc_probe_mclass_write(uc_engine *uc, uint32_t version,
                                          uint32_t field, uint32_t bank,
                                          uint32_t value)
{
    uint32_t *slot = NULL;
    uc_err err;
    if (field == UC_PROBE_EXCLUSIVE_ADDRESS) {
        if (bank != 0 || value != UINT32_MAX || !probe_mclass_valid(uc, version, bank)) return UC_ERR_ARG;
        ((CPUARMState *)uc->cpu->env_ptr)->exclusive_addr = (uint64_t)-1;
        return UC_ERR_OK;
    }
    if (field == UC_PROBE_SECURE || field == UC_PROBE_EXCEPTION || field == UC_PROBE_FAULT_ADDRESS || field == UC_PROBE_FAULT_STATUS) return UC_ERR_ARG;
    err = probe_mclass_slot(uc, version, field, bank, &slot);
    if (err != UC_ERR_OK) return err;
    if (field == UC_PROBE_CONTROL && (value & ~15u)) return UC_ERR_ARG;
    /* Raw state changes can invalidate translated permission/FP assumptions.
     * This adapter trades performance for a simple, reliable stopped boundary.
     */
    err = uc_ctl_flush_tb(uc);
    if (err != UC_ERR_OK) return err;
    CPUARMState *env = (CPUARMState *)uc->cpu->env_ptr;
    bool before = v7m_using_psp(env);
    if (field==UC_PROBE_CONTROL && !bank) {
        env->v7m.control[1]=(env->v7m.control[1]&~4u)|(value&4);
        value&=~12u;
    }
    *slot = value;
    if (field == UC_PROBE_CONTROL && before != v7m_using_psp(env)) {
        uint32_t sp = env->regs[13];
        env->regs[13] = env->v7m.other_sp;
        env->v7m.other_sp = sp;
    }
    arm_rebuild_hflags(env);
    return UC_ERR_OK;
}

static bool probe_mpu_valid(uc_engine *uc, uint32_t version, uint32_t bank) {
    return probe_mclass_valid(uc, version, bank) &&
           ARM_CPU(uc->cpu)->pmsav7_dregion >= UC_PROBE_MPU_REGIONS;
}
UNICORN_EXPORT uc_err uc_probe_mclass_mpu_read(uc_engine *uc, uint32_t version,
    uint32_t bank, uc_probe_mclass_mpu_t *out) {
    if (!out || !probe_mpu_valid(uc, version, bank)) return UC_ERR_ARG;
    CPUARMState *env = (CPUARMState *)uc->cpu->env_ptr;
    out->ctrl = env->v7m.mpu_ctrl[bank]; out->rnr = env->pmsav7.rnr[bank];
    out->mair[0] = env->pmsav8.mair0[bank]; out->mair[1] = env->pmsav8.mair1[bank];
    memcpy(out->rbar, env->pmsav8.rbar[bank], sizeof(out->rbar));
    memcpy(out->rlar, env->pmsav8.rlar[bank], sizeof(out->rlar));
    return UC_ERR_OK;
}
UNICORN_EXPORT uc_err uc_probe_mclass_mpu_write(uc_engine *uc, uint32_t version,
    uint32_t bank, const uc_probe_mclass_mpu_t *in) {
    if (!in || !probe_mpu_valid(uc, version, bank) || in->rnr >= 8 ||
        (in->ctrl & ~7u) || ((in->ctrl & 3) == 2)) return UC_ERR_ARG;
    for (unsigned i = 0; i < 8; i++)
        if ((in->rlar[i] & 16) || ((in->rbar[i] >> 3) & 3) == 1) return UC_ERR_ARG;
    uc_err err = uc_ctl_flush_tb(uc);
    if (!err) err = uc_ctl_flush_tlb(uc);
    if (err) return err;
    CPUARMState *env = (CPUARMState *)uc->cpu->env_ptr;
    env->v7m.mpu_ctrl[bank] = in->ctrl; env->pmsav7.rnr[bank] = in->rnr;
    env->pmsav8.mair0[bank] = in->mair[0]; env->pmsav8.mair1[bank] = in->mair[1];
    /* Cortex-M33's generic backend has sixteen slots. RP2350 exposes eight;
     * keep the unexposed slots disabled instead of accepting phantom regions. */
    memset(env->pmsav8.rbar[bank], 0, ARM_CPU(uc->cpu)->pmsav7_dregion * sizeof(uint32_t));
    memset(env->pmsav8.rlar[bank], 0, ARM_CPU(uc->cpu)->pmsav7_dregion * sizeof(uint32_t));
    memcpy(env->pmsav8.rbar[bank], in->rbar, sizeof(in->rbar));
    memcpy(env->pmsav8.rlar[bank], in->rlar, sizeof(in->rlar));
    arm_rebuild_hflags(env);
    return UC_ERR_OK;
}
UNICORN_EXPORT uc_err uc_probe_mclass_mpu_access(uc_engine *uc, uint32_t version,
    uint32_t address, uint32_t length, uint32_t access, uint32_t *fault_address) {
    if (!probe_mpu_valid(uc, version, 1)) return UC_ERR_ARG;
    CPUARMState *env = (CPUARMState *)uc->cpu->env_ptr;
    return uc_probe_mclass_mpu_access_as(uc, version, address, length, access,
        arm_current_el(env) != 0, fault_address);
}
UNICORN_EXPORT uc_err uc_probe_mclass_mpu_access_as(uc_engine *uc, uint32_t version,
    uint32_t address, uint32_t length, uint32_t access, uint32_t privileged,
    uint32_t *fault_address) {
    if (!fault_address || !probe_mpu_valid(uc, version, 1) || !length || length > 512 ||
        access > 2 || privileged > 1 || (uint64_t)address + length > UINT64_C(0x100000000)) return UC_ERR_ARG;
    CPUARMState *env = (CPUARMState *)uc->cpu->env_ptr;
    ARMMMUIdx idx = arm_v7m_mmu_idx_for_secstate_and_priv(env, env->v7m.secure, privileged);
    for (unsigned i = 0; i < length; i++) {
        hwaddr physical; MemTxAttrs attrs = {0}; int prot; bool subpage;
        ARMMMUFaultInfo fault = {0};
        if (pmsav8_mpu_lookup(env, address+i, (MMUAccessType)access, idx,
                             &physical, &attrs, &prot, &subpage, &fault, NULL)) {
            *fault_address = address+i;
            return access == 0 ? UC_ERR_READ_PROT : access == 1 ? UC_ERR_WRITE_PROT : UC_ERR_FETCH_PROT;
        }
    }
    *fault_address = 0;
    return UC_ERR_OK;
}

UNICORN_EXPORT uc_err uc_probe_mclass_sau_read(uc_engine *uc, uint32_t version, uc_probe_mclass_sau_t *out) {
    if (!out || !probe_mclass_valid(uc, version, 0) || ARM_CPU(uc->cpu)->sau_sregion < 8) return UC_ERR_ARG;
    CPUARMState *env = (CPUARMState *)uc->cpu->env_ptr;
    out->ctrl = env->sau.ctrl; out->rnr = env->sau.rnr;
    memcpy(out->rbar, env->sau.rbar, sizeof(out->rbar));
    memcpy(out->rlar, env->sau.rlar, sizeof(out->rlar));
    return UC_ERR_OK;
}
UNICORN_EXPORT uc_err uc_probe_mclass_sau_write(uc_engine *uc, uint32_t version, const uc_probe_mclass_sau_t *in) {
    if (!in || !probe_mclass_valid(uc, version, 0) || ARM_CPU(uc->cpu)->sau_sregion < 8 || in->ctrl > 3 || in->rnr > 7) return UC_ERR_ARG;
    uc_err err = uc_ctl_flush_tb(uc);
    if (!err) err = uc_ctl_flush_tlb(uc);
    if (err) return err;
    CPUARMState *env = (CPUARMState *)uc->cpu->env_ptr;
    env->sau.ctrl = in->ctrl; env->sau.rnr = in->rnr;
    memcpy(env->sau.rbar, in->rbar, sizeof(in->rbar));
    memcpy(env->sau.rlar, in->rlar, sizeof(in->rlar));
    return UC_ERR_OK;
}
UNICORN_EXPORT uc_err uc_probe_mclass_security(uc_engine *uc, uint32_t version, uint32_t secure) {
    if (!probe_mclass_valid(uc, version, 0) || secure > 1) return UC_ERR_ARG;
    uc_err err = uc_ctl_flush_tb(uc);
    if (!err) err = uc_ctl_flush_tlb(uc);
    if (err) return err;
    CPUARMState *env = (CPUARMState *)uc->cpu->env_ptr;
    if (secure != env->v7m.secure) {
        uint32_t msp = v7m_using_psp(env) ? env->v7m.other_sp : env->regs[13];
        uint32_t psp = v7m_using_psp(env) ? env->regs[13] : env->v7m.other_sp;
        uint32_t next_msp = env->v7m.other_ss_msp, next_psp = env->v7m.other_ss_psp;
        env->v7m.secure = secure;
        env->v7m.other_ss_msp = msp; env->v7m.other_ss_psp = psp;
        env->regs[13] = v7m_using_psp(env) ? next_psp : next_msp;
        env->v7m.other_sp = v7m_using_psp(env) ? next_msp : next_psp;
        arm_rebuild_hflags(env);
    }
    return UC_ERR_OK;
}
UNICORN_EXPORT uc_err uc_probe_mclass_attribution(uc_engine *uc, uint32_t version,
    uint32_t address, uint32_t fetch, uint32_t *attributes) {
    if (!attributes || !probe_mclass_valid(uc, version, 0) || fetch > 1) return UC_ERR_ARG;
    CPUARMState *env = (CPUARMState *)uc->cpu->env_ptr;
    V8M_SAttributes a = {0};
    v8m_security_lookup(env, address, fetch ? MMU_INST_FETCH : MMU_DATA_LOAD,
        arm_v7m_mmu_idx_for_secstate(env, env->v7m.secure), &a);
    *attributes = a.ns | (a.nsc << 1) | (a.srvalid << 2) | (!a.irvalid << 3) | (a.sregion << 8);
    return UC_ERR_OK;
}

UNICORN_EXPORT uc_err uc_probe_mclass_bus_write(uc_engine *uc, uint32_t version, const uc_probe_mclass_bus_t *in) {
    if (!in || !probe_mclass_valid(uc,version,0) || in->enabled>1 || in->core>1 || (in->force&~2u)) return UC_ERR_ARG;
    for (unsigned i=0;i<64;i++) if (in->permission[i]>255) return UC_ERR_ARG;
    uc_err err=uc_ctl_flush_tb(uc);
    if (!err) err=uc_ctl_flush_tlb(uc);
    if (err) return err;
    CPUARMState *env=(CPUARMState *)uc->cpu->env_ptr;
    _Static_assert(sizeof(env->probe_bus)==sizeof(*in),"Private bus state size");
    memcpy(&env->probe_bus,in,sizeof(*in));
    return UC_ERR_OK;
}
UNICORN_EXPORT uc_err uc_probe_mclass_bus_fault(uc_engine *uc, uint32_t version, uint32_t address) {
    if (!uc || version!=UC_PROBE_MCLASS_VERSION || uc->arch!=UC_ARCH_ARM ||
        uc->cpu_model!=UC_CPU_ARM_CORTEX_M33 || !uc->cpu || !uc->nested_level || !uc->cpu->mem_io_pc) return UC_ERR_ARG;
    CPUARMState *env=(CPUARMState *)uc->cpu->env_ptr;
    cpu_restore_state(uc->cpu,uc->cpu->mem_io_pc,true);
    env->exception.vaddress=address;env->exception.fsr=8;
    raise_exception(env,EXCP_DATA_ABORT,0,1);
}
UNICORN_EXPORT uc_err uc_probe_mclass_access(uc_engine *uc,uint32_t version,
    uint32_t address,uint32_t length,uint32_t access,uint32_t secure,uint32_t privileged,
    uint32_t *fault_address,uint32_t *fault_kind) {
    if (!fault_address || !fault_kind || !probe_mclass_valid(uc,version,0) || !length || length>512 ||
        access>2 || secure>1 || privileged>1 || (uint64_t)address+length>UINT64_C(0x100000000)) return UC_ERR_ARG;
    CPUARMState *env=(CPUARMState *)uc->cpu->env_ptr;
    ARMMMUIdx index=arm_v7m_mmu_idx_for_secstate_and_priv(env,secure,privileged);
    *fault_kind=0;*fault_address=0;
    for (unsigned i=0;i<length;i++) {
        hwaddr physical;MemTxAttrs attrs={0};int prot;target_ulong page;
        ARMMMUFaultInfo fault={0};
        if (get_phys_addr(env,address+i,(MMUAccessType)access,index,&physical,&attrs,&prot,&page,&fault,NULL)) {
            *fault_address=address+i;
            *fault_kind=fault.type==ARMFault_QEMU_SFault ? 2 : fault.type==ARMFault_QEMU_NSCExec ? 4 :
                fault.type==ARMFault_SyncExternal || (!privileged && address+i>=0xe0000000u && address+i<0xe0100000u) ? 3 : 1;
            return access==0 ? UC_ERR_READ_PROT : access==1 ? UC_ERR_WRITE_PROT : UC_ERR_FETCH_PROT;
        }
    }
    return UC_ERR_OK;
}
