/* Banked Cortex-M33 controller for bounded Secure/Non-secure execution.
 * Unicorn owns instruction state; this module owns exception/PPB semantics.
 * All backend state bridge calls occur outside uc_emu_start. */
#include "sim_internal.h"
#include "m33.h"
#include "coproc.h"
#include "rp2350_pwm.h"
#include "rp2350_adc.h"
#include "mclass_backend.h"
#include <stdlib.h>
#include <string.h>

#define T_BIT (1u << 24)
#define IRQ_MASK ((UINT64_C(1) << 52) - 1)
#define CFSR_UNDEFINSTR (1u << 16)
#define CFSR_NOCP (1u << 19)
#define CFSR_STKOF (1u << 20)
#define PRIORITY_MASK 0xf0u

static const int regs[16] = {UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
    UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8,
    UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11, UC_ARM_REG_R12,
    UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC};
static const int stacked[6] = {UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2,
    UC_ARM_REG_R3, UC_ARM_REG_R12, UC_ARM_REG_LR};
typedef struct {
    uint32_t token, sp, control, previous_exception;
    unsigned exception;
    bool fp, source_secure, handler_secure, callee;
} frame_t;
typedef struct {
    uint64_t enabled, pending, levels;
    uint8_t priority[52], system_priority[16];
    uint32_t vtor, scr, ccr, shcsr, cfsr, hfsr, cpacr, fpccr, fpcar, fpdscr, actlr;
    uint32_t dirty, systick_ctrl, systick_load, systick_value;
    uc_probe_mclass_mpu_t mpu;
    uint32_t mpu_backend_ctrl, mmfar, bfar;
    bool mpu_dirty;
    bool systick_flag, systick_pending, pendsv_pending;
} m33_bank_t;
struct m33_state {
    m33_bank_t bank[2], *b;
    uc_probe_mclass_sau_t sau;
    uint32_t nsacr, sfsr, sfar;
    bool sau_dirty, security_dirty, secure;
    uint64_t itns;
    uint32_t bus_epoch;
    uint32_t aircr, protection_kind;
    struct {uint32_t sp,pc,ipsr;} calls[16];
    unsigned call_depth;
    frame_t frames[16];
    unsigned depth;
    uint32_t exclusive_address;
    bool exclusive_invalid;
    bool basepri_operand_pending;
    coproc_t coproc;
    int basepri_operand_reg;
    uint32_t basepri_operand_value;
};

static uint32_t hidden(sim_t *s, unsigned field);
static void put_hidden(sim_t *s, unsigned field, uint32_t value);
static void sync_state(sim_t *s);
static void refresh_security(sim_t *s) {
    m33_t *m=s->m33;
    m->secure=hidden(s,UC_PROBE_SECURE)!=0;
    m->b=&m->bank[m->secure];
}
static int switch_security(sim_t *s,bool secure) {
    sync_state(s);
    uc_err err=uc_probe_mclass_security(s->cpu,UC_PROBE_MCLASS_VERSION,secure);
    if (err) return sim_fail(s,"M33 security transition: %s",uc_strerror(err));
    refresh_security(s);return 0;
}
static unsigned raw_field(int id) {
    switch (id) {
    case UC_ARM_REG_MSP: return UC_PROBE_MSP;
    case UC_ARM_REG_PSP: return UC_PROBE_PSP;
    case UC_ARM_REG_CONTROL: return UC_PROBE_CONTROL;
    case UC_ARM_REG_PRIMASK: return UC_PROBE_PRIMASK;
    case UC_ARM_REG_BASEPRI: return UC_PROBE_BASEPRI;
    case UC_ARM_REG_FAULTMASK: return UC_PROBE_FAULTMASK;
    default: return 0;
    }
}
/* Unicorn's special-register API uses guest MRS/MSR helpers, which hide
 * stacks/masks and ignore writes in unprivileged Thread mode. The host
 * exception controller/debugger needs raw stopped-state access instead. */
static uint32_t reg(sim_t *s, int id) {
    unsigned field = raw_field(id);
    if (field) return hidden(s, field);
    uint32_t value = 0; uc_reg_read(s->cpu, id, &value); return value;
}
static void setreg(sim_t *s, int id, uint32_t value) {
    unsigned field = raw_field(id);
    if (field) { if (hidden(s, field) != value) put_hidden(s, field, value); }
    else {
        uc_reg_write(s->cpu, id, &value);
        /* Public XPSR writes switch Handler/Thread mode but leave cached
         * translation flags stale. Rebuild after the host-owned transition. */
        if (id == UC_ARM_REG_XPSR) put_hidden(s, UC_PROBE_CONTROL, hidden(s, UC_PROBE_CONTROL));
    }
}
static bool privileged(sim_t *s) {
    return reg(s, UC_ARM_REG_IPSR) || !(reg(s, UC_ARM_REG_CONTROL) & 1);
}
void sim_m33_bus_context(sim_t *s, bool *secure, bool *priv) {
    uint32_t control=0,ipsr=0;
    uc_reg_read(s->cpu,UC_ARM_REG_CONTROL,&control);
    uc_reg_read(s->cpu,UC_ARM_REG_IPSR,&ipsr);
    *secure=s->m33->secure;*priv=ipsr || !(control&1);
}
static unsigned itstate(uint32_t xpsr) { return ((xpsr >> 25) & 3) | ((xpsr >> 8) & 0xfc); }
static void set_itstate(sim_t *s, unsigned state) {
    uint32_t xpsr = reg(s, UC_ARM_REG_XPSR) & ~0x0600fc00u;
    setreg(s, UC_ARM_REG_XPSR, xpsr | ((state & 3) << 25) | ((state & 0xfc) << 8));
}
static void advance_it(sim_t *s, unsigned state) {
    if (state) set_itstate(s, (state & 7) ? (state & 0xe0) | ((state << 1) & 31) : 0);
}
static bool condition_passed(unsigned condition, uint32_t xpsr) {
    bool n = xpsr >> 31, z = (xpsr >> 30) & 1, c = (xpsr >> 29) & 1, v = (xpsr >> 28) & 1;
    bool result;
    switch (condition >> 1) {
    case 0: result = z; break;
    case 1: result = c; break;
    case 2: result = n; break;
    case 3: result = v; break;
    case 4: result = c && !z; break;
    case 5: result = n == v; break;
    case 6: result = !z && n == v; break;
    default: result = true; break;
    }
    return condition < 14 && (condition & 1) ? !result : result;
}
static void restore_basepri_operand(sim_t *s) {
    m33_t *m = s->m33;
    if (!m->basepri_operand_pending) return;
    setreg(s, m->basepri_operand_reg, m->basepri_operand_value);
    m->basepri_operand_pending = false;
}
static void basepri_operand(uc_engine *cpu, uint64_t address, uint32_t size, void *data) {
    sim_t *s = data;
    restore_basepri_operand(s);
    uint16_t instruction[2];
    if (size != 4 || uc_mem_read(cpu, address, instruction, sizeof(instruction))) return;
    if ((instruction[0] & 0xfff0) != 0xf380 ||
        (instruction[1] != 0x8811 && instruction[1] != 0x8812)) return;
    unsigned source = instruction[0] & 15;
    if (source == 15) return; /* Invalid PC operand remains a backend fault. */
    uint32_t value = reg(s, regs[source]);
    if (value == (value & PRIORITY_MASK)) return;
    /* RP2350 implements only four priority bits. Mask before BASEPRI_MAX's
     * comparison, including MSR within an IT block; preserve the source GPR.
     * These ordinary GPR accesses do not use the stopped-state bridge. */
    s->m33->basepri_operand_reg = regs[source];
    s->m33->basepri_operand_value = value;
    s->m33->basepri_operand_pending = true;
    setreg(s, regs[source], value & PRIORITY_MASK);
}
static uint32_t hidden(sim_t *s, unsigned field) {
    uint32_t value = 0;
    uc_err error = uc_probe_mclass_read(s->cpu, UC_PROBE_MCLASS_VERSION, field,
                                      field == UC_PROBE_HFSR || field == UC_PROBE_SECURE || field == UC_PROBE_EXCEPTION || field == UC_PROBE_EXCLUSIVE_ADDRESS || field == UC_PROBE_FAULT_ADDRESS || field >= UC_PROBE_NSACR ? 0 : s->m33->b == &s->m33->bank[1], &value);
    if (error) sim_fail(s, "M33 backend state read failed: %s", uc_strerror(error));
    return value;
}
static void put_hidden(sim_t *s, unsigned field, uint32_t value) {
    uc_err error = uc_probe_mclass_write(s->cpu, UC_PROBE_MCLASS_VERSION, field,
                                       field == UC_PROBE_HFSR || field == UC_PROBE_EXCLUSIVE_ADDRESS || field == UC_PROBE_FAULT_ADDRESS || field >= UC_PROBE_NSACR ? 0 : s->m33->b == &s->m33->bank[1], value);
    if (error) sim_fail(s, "M33 backend state write failed: %s", uc_strerror(error));
}
static void sync_mpu_at(sim_t *s, unsigned exception, uint32_t faultmask) {
    m33_t *m = s->m33;
    if (!m->b->mpu_dirty && !(m->b->mpu.ctrl & 1)) return;
    uint32_t effective = m->b->mpu.ctrl;
    /* The pinned backend has no NVIC model. Supply its missing negative-
     * priority MPU bypass without changing the guest-visible MPU_CTRL. */
    if (!(effective & 2) && (exception == 2 || exception == 3 || faultmask)) effective = 0;
    if (!m->b->mpu_dirty && effective == m->b->mpu_backend_ctrl) return;
    uc_probe_mclass_mpu_t state = m->b->mpu; state.ctrl = effective;
    uc_err err = uc_probe_mclass_mpu_write(s->cpu, UC_PROBE_MCLASS_VERSION, m->b == &m->bank[1], &state);
    if (err) { sim_fail(s, "M33 MPU backend update: %s", uc_strerror(err)); return; }
    m->b->mpu_backend_ctrl = effective; m->b->mpu_dirty = false;
}
static void sync_mpu(sim_t *s) {
    sync_mpu_at(s, reg(s, UC_ARM_REG_IPSR), reg(s, UC_ARM_REG_FAULTMASK));
}
static void sync_state(sim_t *s) {
    m33_t *m = s->m33;
    if (m->bus_epoch != sim_rp2350_bus_epoch(s)) {
        uc_probe_mclass_bus_t bus;sim_rp2350_bus_policy(s,&bus);
        uc_err err=uc_probe_mclass_bus_write(s->cpu,UC_PROBE_MCLASS_VERSION,&bus);
        if (err) sim_fail(s,"RP2350 bus policy update: %s",uc_strerror(err));
        m->bus_epoch=sim_rp2350_bus_epoch(s);
    }
    m33_bank_t *saved = m->b;
    for (unsigned bank = 0; bank < 2; bank++) {
    m->b = &m->bank[bank];
    if (m->b->dirty & 1) put_hidden(s, UC_PROBE_CPACR, m->b->cpacr);
    if (m->b->dirty & 2) put_hidden(s, UC_PROBE_FPCCR, m->b->fpccr);
    if (m->b->dirty & 4) put_hidden(s, UC_PROBE_FPCAR, m->b->fpcar);
    if (m->b->dirty & 8) put_hidden(s, UC_PROBE_FPDSCR, m->b->fpdscr);
    if (m->b->dirty & 16) put_hidden(s, UC_PROBE_CFSR, m->b->cfsr);
    if (m->b->dirty & 32) put_hidden(s, UC_PROBE_HFSR, m->b->hfsr);
    m->b->dirty = 0;
    sync_mpu(s);
    }
    m->b = saved;
    if (m->sau_dirty) {
        uc_err err = uc_probe_mclass_sau_write(s->cpu, UC_PROBE_MCLASS_VERSION, &m->sau);
        if (err) sim_fail(s, "M33 SAU backend update: %s", uc_strerror(err));
        m->sau_dirty = false;
    }
    if (m->security_dirty) {
        put_hidden(s, UC_PROBE_NSACR, m->nsacr);
        put_hidden(s, UC_PROBE_SFSR, m->sfsr);
        put_hidden(s, UC_PROBE_SFAR, m->sfar);
        m->security_dirty = false;
    }
}
static bool in_ram(sim_t *s, uint32_t address, unsigned length) {
    if (s->rom_mode && address >= 0x400e0000u && (uint64_t)address + length <= 0x400e0400u) return true;
    return address >= RAM_BASE && (uint64_t)address + length <= (uint64_t)RAM_BASE + s->target->caps.ram_size;
}
static bool executable(sim_t *s, uint32_t address, unsigned size) {
    if (s->rom_mode && (uint64_t)address + size <= 0x8000u) return true;
    if (s->sdk_mode && size <= 2 && (address == 0x200 || address == 0x300 || address == 0x400)) return true;
    for (unsigned i = 0; i < s->segment_count; i++) {
        segment_t seg = s->segments[i];
        if ((seg.flags & 1) && address >= seg.start && (uint64_t)address + size <= (uint64_t)seg.start + seg.size) return true;
    }
    return false;
}
static bool memory_allowed(sim_t *s, uint32_t address, unsigned length, unsigned access, uint32_t *bad) {
    uc_err err = uc_probe_mclass_access(s->cpu,UC_PROBE_MCLASS_VERSION,address,length,access,
        s->m33->secure,privileged(s),bad,&s->m33->protection_kind);
    if (!err) return true;
    if (err != UC_ERR_READ_PROT && err != UC_ERR_WRITE_PROT && err != UC_ERR_FETCH_PROT)
        sim_fail(s, "M33 MPU backend permission query: %s", uc_strerror(err));
    return false;
}
static bool unstack_allowed(sim_t *s, uint32_t address, unsigned length, bool priv, uint32_t *bad) {
    uc_err err=uc_probe_mclass_access(s->cpu,UC_PROBE_MCLASS_VERSION,address,length,0,s->m33->secure,priv,bad,&s->m33->protection_kind);
    if (!err) return true;
    if (err != UC_ERR_READ_PROT) sim_fail(s, "M33 MPU unstack permission query: %s", uc_strerror(err));
    return false;
}
static uint32_t shcsr_value(m33_t *m) {
    uint32_t value = m->b->shcsr;
    for (unsigned i = 0; i < m->depth; i++) {
        if (m->frames[i].handler_secure!=(m->b==&m->bank[1])) continue;
        switch (m->frames[i].exception) {
        case 2: value |= 1u << 5; break;
        case 3: value |= 1u << 2; break;
        case 4: value |= 1; break;
        case 5: value |= 1u << 1; break;
        case 6: value |= 1u << 3; break;
        case 7: value |= 1u << 4; break;
        case 11: value |= 1u << 7; break;
        case 14: value |= 1u << 10; break;
        case 15: value |= 1u << 11; break;
        }
    }
    return value;
}
static uint64_t visible_irqs(m33_t *m) {return m->b==&m->bank[1] ? IRQ_MASK : m->itns;}
void sim_m33_irq_levels_core(sim_t *s, unsigned core, uint64_t levels) {
    m33_t *m = s->m33_core[core];
    if (!m) return;
    levels &= IRQ_MASK;
    uint64_t rising=levels&~m->bank[1].levels;m->bank[1].pending|=rising;
    if (((rising&m->itns) && (m->bank[0].scr&16)) || ((rising&~m->itns) && (m->bank[1].scr&16))) s->core[core].event_flag=1;
    m->bank[1].levels=levels;
}
void sim_m33_irq_levels(sim_t *s, uint64_t levels) {
    sim_m33_irq_levels_core(s, s->active_core, levels);
}
void sim_m33_set_irq(sim_t *s, unsigned irq, bool level) {
    if (irq >= 52) return;
    uint64_t mask = UINT64_C(1) << irq;
    for (unsigned core = 0; core < 2; core++) {
        m33_t *m = s->m33_core[core];
        if (m) {uint64_t levels=m->bank[1].levels;sim_m33_irq_levels_core(s,core,level ? levels|mask : levels&~mask);}
    }
}
/* The backend saves each local exclusive monitor. Invalidate reservations on
 * writes by the other core or DMA, including an intervening ABA write. Use an
 * eight-byte granule; all accepted SRAM exclusive sizes fit this granule. */
void sim_m33_memory_write(sim_t *s, uint32_t address, size_t length, bool cpu) {
    for (unsigned core = 0; core < 2; core++) {
        m33_t *m = s->m33_core[core];
        if (!m || (cpu && core == s->active_core) || m->exclusive_address == UINT32_MAX) continue;
        uint32_t granule = m->exclusive_address & ~7u;
        if ((uint64_t)address < (uint64_t)granule + 8 && (uint64_t)address + length > granule)
            m->exclusive_invalid = true;
    }
}
static void memory_write(uc_engine *cpu, uc_mem_type type, uint64_t address, int size, int64_t value, void *data) {
    (void)cpu; (void)type; (void)value;
    sim_m33_memory_write(data, (uint32_t)address, (size_t)size, true);
}
int sim_m33_select(sim_t *s, unsigned core) {
    if (core > 1 || !s->cpu || !s->contexts[core]) return -1;
    if (core != s->active_core) {
        restore_basepri_operand(s); sync_state(s);
        uc_err err = uc_context_save(s->cpu, s->contexts[s->active_core]);
        if (!err) err = uc_context_restore(s->cpu, s->contexts[core]);
        /* CPACR and stack-limit assumptions can differ between contexts. */
        if (!err) err = uc_ctl_flush_tb(s->cpu);
        if (!err) err = uc_ctl_flush_tlb(s->cpu);
        if (err) return sim_fail(s, "M33 context switch: %s", uc_strerror(err));
        s->active_core = core; s->m33 = s->m33_core[core];
        refresh_security(s);
    }
    if (s->m33->exclusive_invalid) {
        put_hidden(s, UC_PROBE_EXCLUSIVE_ADDRESS, UINT32_MAX);
        s->m33->exclusive_address = UINT32_MAX; s->m33->exclusive_invalid = false;
    }
    sync_state(s);
    return 0;
}
static int priority(sim_t *s, unsigned exception) {
    if (exception == 2) return s->m33->b==&s->m33->bank[1] ? -4 : -3;
    if (exception == 3) return s->m33->b==&s->m33->bank[1] ? -2 : -1;
    if (!exception) return 512;
    int result=exception>=16 ? s->m33->bank[1].priority[exception-16] : s->m33->b->system_priority[exception];
    if (s->m33->b==&s->m33->bank[0] && (s->m33->aircr&(1u<<14))) result=(result>>1)|128;
    return result*2+(s->m33->b==&s->m33->bank[0]);
}
static int mask_priority(sim_t *s,uint32_t value) {
    bool ns=s->m33->b==&s->m33->bank[0];
    if (ns && (s->m33->aircr&(1u<<14))) value=(value>>1)|128;
    return (int)value*2+ns;
}
static unsigned pending(sim_t *s) {
    m33_t *m = s->m33;
    unsigned best = 0;
    int best_priority = priority(s, reg(s, UC_ARM_REG_IPSR));
    m33_bank_t *saved=m->b;
    m->b=&m->bank[1];bool secure_mask=reg(s,UC_ARM_REG_PRIMASK)||reg(s,UC_ARM_REG_FAULTMASK);
    for (int bank=1;bank>=0;bank--) {
        m->b=&m->bank[bank];
        if (secure_mask || reg(s,UC_ARM_REG_PRIMASK) || reg(s,UC_ARM_REG_FAULTMASK)) continue;
        uint32_t basepri = reg(s, UC_ARM_REG_BASEPRI);
        for (unsigned exception = 14; exception < 68; exception++) {
            bool requested = exception == 14 ? m->b->pendsv_pending : exception == 15 ? m->b->systick_pending :
                             ((m->bank[1].pending&m->bank[1].enabled&(bank ? ~m->itns : m->itns)) & (UINT64_C(1) << (exception-16))) != 0;
            int p = priority(s, exception);
            if (requested && (!basepri || p < mask_priority(s,basepri)) && p < best_priority) {
                best=exception|(bank ? 256u : 0);best_priority=p;
            }
        }
    }
    m->b=saved;
    return best;
}

static int enter_as(sim_t *s, unsigned exception, uint32_t return_pc,bool secure) {
    m33_t *m = s->m33;
    bool source_secure=m->secure;
    if (source_secure && !secure && (reg(s,UC_ARM_REG_CONTROL)&12))
        return sim_fail(s,"M33 cross-domain exception with live floating-point context is unsupported");
    m33_bank_t *target=&m->bank[secure];
    if (m->depth == 16) return sim_fail(s, "M33 exception nesting limit");
    uint32_t xpsr = reg(s, UC_ARM_REG_XPSR), control = reg(s, UC_ARM_REG_CONTROL);
    bool thread = !(xpsr & 0x1ff), psp = thread && (control & 2), fp = (control & 4) != 0;
    unsigned bytes = fp ? 104 : 32;
    uint32_t sp = reg(s, psp ? UC_ARM_REG_PSP : UC_ARM_REG_MSP), at = (sp - bytes) & ~7u;
    uint32_t limit = hidden(s, psp ? UC_PROBE_PSPLIM : UC_PROBE_MSPLIM);
    if (sp < bytes || !in_ram(s, at, bytes + ((sp & 4) ? 4 : 0))) return sim_fail(s, "M33 exception stack outside SRAM");
    if (at < limit) {
        m->b->cfsr |= CFSR_STKOF; m->b->dirty |= 16;
        return sim_fail(s, "M33 stack-limit recovery during exception stacking is unsupported (CFSR.STKOF)");
    }
    uint32_t bad = 0;
    bool bypass = (exception == 2 || exception == 3) && !(m->b->mpu.ctrl & 2);
    if (!bypass && !memory_allowed(s, at, bytes, 1, &bad)) {
        m->b->cfsr |= 1u << 4; m->b->dirty |= 16;
        return sim_fail(s, "M33 MPU exception stacking fault at 0x%08x (CFSR.MSTKERR); derived recovery is unsupported", bad);
    }
    uint32_t handler = 0;
    if (uc_mem_read(s->cpu, (uint64_t)target->vtor + exception * 4, &handler, 4) || !(handler & 1) || !executable(s, handler & ~1u, 2))
        return sim_fail(s, "M33 missing executable Thumb vector for exception %u", exception);
    put_hidden(s, UC_PROBE_EXCLUSIVE_ADDRESS, UINT32_MAX);
    m->exclusive_address = UINT32_MAX; m->exclusive_invalid = false;
    uint32_t words[26] = {0};
    for (unsigned i = 0; i < 6; i++) words[i] = reg(s, stacked[i]);
    words[6] = return_pc; words[7] = (xpsr & ~(1u << 20)) | ((sp & 4) ? 1u << 9 : 0) | ((control & 8) ? 1u << 20 : 0);
    if (fp) {
        for (unsigned i = 0; i < 16; i++) words[8 + i] = reg(s, UC_ARM_REG_S0 + (int)i);
        words[24] = reg(s, UC_ARM_REG_FPSCR);
    }
    sim_m33_memory_write(s, at, bytes, false);
    if (uc_mem_write(s->cpu, at, words, bytes)) return sim_fail(s, "M33 cannot write exception frame");
    uint32_t token = !thread ? 0xfffffff1u : psp ? 0xfffffffdu : 0xfffffff9u;
    if (fp) token &= ~(1u << 4);
    if (!source_secure) token&=~64u;
    if (!secure) token&=~1u;
    bool callee=source_secure && !secure;
    if (callee) {
        uint32_t extra[10]={0};extra[0]=fp ? 0xfefa125a : 0xfefa125b;
        for (unsigned i=0;i<8;i++) extra[i+2]=reg(s,regs[i+4]);
        if (at<40 || at-40<limit || !in_ram(s,at-40,40) || !memory_allowed(s,at-40,40,1,&bad))
            return sim_fail(s,"M33 derived callee-save stacking fault");
        sim_m33_memory_write(s,at-40,40,false);
        if (uc_mem_write(s->cpu,at-40,extra,40)) return sim_fail(s,"M33 callee-save frame write failed");
        at-=40;
    }
    m->frames[m->depth++] = (frame_t){token,at,control,xpsr&0x1ff,exception,fp,source_secure,secure,callee};
    setreg(s, psp ? UC_ARM_REG_PSP : UC_ARM_REG_MSP, at);
    if (secure!=source_secure && switch_security(s,secure)) return -1;
    setreg(s, UC_ARM_REG_XPSR, (secure ? xpsr & 0xf8000000u : 0) | T_BIT | exception);
    setreg(s, UC_ARM_REG_CONTROL, reg(s,UC_ARM_REG_CONTROL) & ~14u);
    if (!secure) for (unsigned i=0;i<13;i++) if (i<4 || i>11 || source_secure) setreg(s,regs[i],0);
    setreg(s, UC_ARM_REG_LR, token); setreg(s, UC_ARM_REG_PC, handler);
    if (exception >= 16) m->bank[1].pending &= ~(UINT64_C(1) << (exception - 16));
    if (exception == 14) m->b->pendsv_pending = false;
    if (exception == 15) m->b->systick_pending = false;
    s->core[s->active_core].sleeping = 0;
    return 0;
}
static int enter(sim_t *s,unsigned exception,uint32_t pc) {
    bool secure=s->m33->secure;
    if ((exception==2 || exception==3) && !(s->m33->aircr&(1u<<13))) secure=true;
    return enter_as(s,exception,pc,secure);
}
static int security_fault(sim_t *s,uint32_t bits,uint32_t address,uint32_t pc) {
    m33_t *m=s->m33;
    m->sfsr|=bits;m->sfar=address;m->security_dirty=true;
    int current=priority(s,reg(s,UC_ARM_REG_IPSR));
    m33_bank_t *saved=m->b;m->b=&m->bank[1];
    uint32_t basepri=reg(s,UC_ARM_REG_BASEPRI);
    bool masked=reg(s,UC_ARM_REG_PRIMASK)||reg(s,UC_ARM_REG_FAULTMASK)||
        (basepri && priority(s,7)>=mask_priority(s,basepri));
    unsigned exception=(m->b->shcsr&(1u<<19)) && !masked && current>priority(s,7) ? 7 : 3;
    if (exception==3) {m->b->hfsr|=1u<<30;m->b->dirty|=32;}
    bool lockup=reg(s,UC_ARM_REG_FAULTMASK)||current<=priority(s,exception);
    m->b=saved;
    if (lockup)
        return sim_fail(s,"M33 SecureFault escalation lockup (SFSR 0x%02x)",m->sfsr);
    sync_state(s);return enter_as(s,exception,pc,true);
}
static int configurable_fault(sim_t *s, unsigned requested, uint32_t bits, uint32_t pc) {
    m33_t *m = s->m33;
    m->b->cfsr |= bits; m->b->dirty |= 16;
    uint32_t basepri = reg(s, UC_ARM_REG_BASEPRI);
    unsigned exception = (m->b->shcsr & (1u << (12 + requested))) && !reg(s, UC_ARM_REG_PRIMASK) &&
                         (!basepri || priority(s, requested) < mask_priority(s,basepri)) &&
                         priority(s, reg(s, UC_ARM_REG_IPSR)) > priority(s, requested) ? requested : 3;
    int current=priority(s,reg(s,UC_ARM_REG_IPSR));
    m33_bank_t *saved=m->b;
    if (exception==3 && !(m->aircr&(1u<<13))) m->b=&m->bank[1];
    if (exception == 3) { m->b->hfsr |= 1u << 30; m->b->dirty |= 32; }
    bool lockup=reg(s,UC_ARM_REG_FAULTMASK) || current<=priority(s,exception);
    m->b=saved;
    if (lockup)
        return sim_fail(s, "M33 fault escalation lockup (CFSR 0x%08x)", m->b->cfsr);
    sync_state(s);
    return enter(s, exception, pc);
}
static int fault(sim_t *s, uint32_t bits, uint32_t pc) {
    return configurable_fault(s, 6, bits, pc);
}
static int memory_fault(sim_t *s, uint32_t address, bool fetch, uint32_t pc) {
    if (s->m33->protection_kind==2 || s->m33->protection_kind==4)
        return security_fault(s,fetch ? (s->m33->secure ? 0x10 : 1) : 0x48,address,pc);
    if (s->m33->protection_kind==3) {
        if (!fetch) s->m33->b->bfar=address;
        return configurable_fault(s,5,fetch ? 0x100 : 0x8200,pc);
    }
    if (!fetch) s->m33->b->mmfar = address;
    return configurable_fault(s, 4, fetch ? 1u : 0x82u, pc);
}
/* Used only by stopped SDK shortcuts whose guest-visible RAM writes must obey
 * the CPU MPU. DMA/debugger/ELF accesses retain their own bus-master contract. */
int sim_m33_check_write(sim_t *s, uint32_t address, unsigned length) {
    uint32_t bad = 0;
    sync_state(s);
    if (memory_allowed(s, address, length, 1, &bad)) return 0;
    if (s->reason == SIM_FAULT || memory_fault(s, bad, false, reg(s, UC_ARM_REG_PC))) return -1;
    return 1;
}
static int hardfault(sim_t *s, uint32_t pc) {
    m33_t *m = s->m33;
    int current=priority(s,reg(s,UC_ARM_REG_IPSR));m33_bank_t *saved=m->b;
    if (!(m->aircr&(1u<<13))) m->b=&m->bank[1];
    m->b->hfsr |= 1u << 30; m->b->dirty |= 32;
    bool lockup=reg(s,UC_ARM_REG_FAULTMASK) || current<=priority(s,3);m->b=saved;
    if (lockup)
        return sim_fail(s, "M33 synchronous exception escalation lockup (HFSR.FORCED)");
    sync_state(s);
    return enter(s, 3, pc);
}
static int exception_return(sim_t *s, uint32_t token) {
    m33_t *m = s->m33;
    if (!m->depth || token != m->frames[m->depth - 1].token)
        return sim_fail(s, "M33 unsupported security/exception return 0x%08x", token);
    frame_t frame = m->frames[m->depth - 1];
    if (frame.handler_secure!=m->secure) return sim_fail(s,"M33 exception return from the wrong security domain");
    if (frame.exception!=2) setreg(s,UC_ARM_REG_FAULTMASK,0);
    if (frame.source_secure!=m->secure && switch_security(s,frame.source_secure)) return -1;
    bool psp = (token & 4) != 0;
    uint32_t sp = reg(s, psp ? UC_ARM_REG_PSP : UC_ARM_REG_MSP), words[26];
    unsigned bytes = frame.fp ? 104 : 32;
    uint32_t bad = 0;
    unsigned previous = frame.previous_exception;
    /* Unstack with the destination's protection and privilege, including a
     * return from a negative-priority handler that temporarily bypassed MPU. */
    sync_mpu_at(s, previous, frame.exception == 2 ? reg(s, UC_ARM_REG_FAULTMASK) : 0);
    bool return_privileged = !(token & 8) || !(reg(s, UC_ARM_REG_CONTROL) & 1);
    if (frame.callee) {
        uint32_t extra[10];
        if (sp!=frame.sp || !in_ram(s,sp,40) || !unstack_allowed(s,sp,40,return_privileged,&bad) || uc_mem_read(s->cpu,sp,extra,40))
            return sim_fail(s,"M33 derived callee-save unstack fault");
        if (extra[0]!=(frame.fp ? 0xfefa125a : 0xfefa125b)) {
            m->sfsr|=2;m->security_dirty=true;
            return sim_fail(s,"M33 exception stack integrity fault (SFSR.INVIS)");
        }
        for (unsigned i=0;i<8;i++) setreg(s,regs[i+4],extra[i+2]);
        sp+=40;
    }
    if (!unstack_allowed(s, sp, bytes, return_privileged, &bad)) {
        m->b->cfsr |= 1u << 3; m->b->dirty |= 16;
        return sim_fail(s, "M33 MPU exception unstacking fault at 0x%08x (CFSR.MUNSTKERR); derived recovery is unsupported", bad);
    }
    if (sp != frame.sp+(frame.callee ? 40u : 0) || !in_ram(s, sp, bytes) || uc_mem_read(s->cpu, sp, words, bytes))
        return sim_fail(s, "M33 invalid or unbalanced exception stack");
    if (!(words[7] & T_BIT) || !executable(s, words[6] & ~1u, 2)) return sim_fail(s, "M33 invalid Thumb exception frame");
    if ((words[7] & 0x1ff) != previous) return sim_fail(s, "M33 invalid stacked exception number");
    for (unsigned i = 0; i < 6; i++) setreg(s, stacked[i], words[i]);
    if (frame.fp) {
        for (unsigned i = 0; i < 16; i++) setreg(s, UC_ARM_REG_S0 + (int)i, words[8 + i]);
        setreg(s, UC_ARM_REG_FPSCR, words[24]);
    }
    setreg(s, psp ? UC_ARM_REG_PSP : UC_ARM_REG_MSP, sp + bytes + ((words[7] & (1u << 9)) ? 4 : 0));
    /* nPRIV is live Thread policy, not stacked state. Stack selection and FP
     * context come from the frame, but SVC/fault-handler privilege changes
     * survive return. Update CONTROL before XPSR selects the resumed stack. */
    setreg(s, UC_ARM_REG_CONTROL, (frame.control & ~1u) | (reg(s, UC_ARM_REG_CONTROL) & 1));
    setreg(s, UC_ARM_REG_XPSR, words[7] & ~(1u << 9));
    /* Armv8-M clears FAULTMASK on return from every exception except NMI. */
    setreg(s, UC_ARM_REG_PC, words[6] | 1);
    put_hidden(s, UC_PROBE_EXCLUSIVE_ADDRESS, UINT32_MAX);
    m->exclusive_address = UINT32_MAX; m->exclusive_invalid = false;
    m->depth--;
    m->bank[1].pending |= m->bank[1].levels;
    return 0;
}
static int function_return(sim_t *s) {
    m33_t *m=s->m33;
    if (m->secure || !m->call_depth) return security_fault(s,0x10,0xfeffffff,reg(s,UC_ARM_REG_PC));
    unsigned n=m->call_depth-1;
    if (switch_security(s,true)) return -1;
    uint32_t sp=reg(s,UC_ARM_REG_SP),words[2],bad=0;
    if (sp!=m->calls[n].sp || !in_ram(s,sp,8) || !memory_allowed(s,sp,8,0,&bad) || uc_mem_read(s->cpu,sp,words,8))
        return sim_fail(s,"M33 derived secure function-return stack fault");
    if (words[0]!=m->calls[n].pc || (words[1]&0x1ff)!=m->calls[n].ipsr)
        return security_fault(s,2,sp,reg(s,UC_ARM_REG_PC));
    setreg(s,UC_ARM_REG_SP,sp+8);
    setreg(s,UC_ARM_REG_XPSR,(reg(s,UC_ARM_REG_XPSR)&~0x0600fdffu)|(words[1]&0x1ff)|T_BIT);
    setreg(s,UC_ARM_REG_CONTROL,(reg(s,UC_ARM_REG_CONTROL)&~8u)|((words[1]&(1u<<20)) ? 8u : 0));
    setreg(s,UC_ARM_REG_PC,words[0]);m->call_depth--;return 0;
}

uint32_t sim_m33_read(sim_t *s, uint32_t a, bool peek, bool *available) {
    m33_t *m = s->m33;
    if (a >= 0xe002e000u && a < 0xe002f000u) {
        m33_bank_t *saved = m->b; m->b = &m->bank[0];
        uint32_t result = sim_m33_read(s, a - 0x20000u, peek, available);
        m->b = saved; return result;
    }
    *available = true;
    uint32_t off = a - 0xe000e000u;
    bool secure_bank=m->b==&m->bank[1];
    if (!secure_bank && (off==0xd8c || (off>=0xdd0 && off<=0xde8))) return 0;
    switch (off) {
    case 0x004: return 1; /* 52 external IRQs, two NVIC banks */
    case 0x008: if (s->sdk_mode || s->rom_mode) return m->b->actlr; break;
    case 0x010: { uint32_t value = m->b->systick_ctrl | (m->b->systick_flag ? 0x10000u : 0); if (!peek) m->b->systick_flag = false; return value; }
    case 0x014: return m->b->systick_load;
    case 0x018: return m->b->systick_value;
    case 0x01c: return 0;
    case 0xd00: return 0x411fd210u;
    case 0xd04: return reg(s, UC_ARM_REG_IPSR) | (m->b->pendsv_pending ? 1u << 28 : 0) | (m->b->systick_pending ? 1u << 26 : 0);
    case 0xd08: return m->b->vtor;
    case 0xd0c: return 0xfa050000u|m->aircr;
    case 0xd10: return m->b->scr;
    case 0xd14: return m->b->ccr;
    case 0xd24: return shcsr_value(m);
    case 0xd34: return m->b->mmfar;
    case 0xd38: return m->b->bfar;
    case 0xd8c: return m->nsacr;
    case 0xdd0: return m->sau.ctrl;
    case 0xdd4: return 8;
    case 0xdd8: return m->sau.rnr;
    case 0xddc: return m->sau.rbar[m->sau.rnr];
    case 0xde0: return m->sau.rlar[m->sau.rnr];
    case 0xde4: return m->sfsr;
    case 0xde8: return m->sfar;
    case 0xd90: return 8u << 8;
    case 0xd94: return m->b->mpu.ctrl;
    case 0xd98: return m->b->mpu.rnr;
    case 0xdc0: return m->b->mpu.mair[0];
    case 0xdc4: return m->b->mpu.mair[1];
    case 0xd28: return m->b->cfsr;
    case 0xd2c: return m->b->hfsr;
    case 0xd88: return m->b->cpacr;
    case 0xf34: return m->b->fpccr;
    case 0xf38: return m->b->fpcar;
    case 0xf3c: return m->b->fpdscr;
    default: break;
    }
    if (off >= 0xd9c && off <= 0xdb8) {
        unsigned slot = (off - 0xd9c) / 8;
        unsigned region = slot ? (m->b->mpu.rnr & ~3u) | slot : m->b->mpu.rnr;
        return ((off - 0xd9c) & 4) ? m->b->mpu.rlar[region] : m->b->mpu.rbar[region];
    }
    if (off >= 0x100 && off < 0x108) return (uint32_t)((m->bank[1].enabled&visible_irqs(m)) >> (32 * ((off - 0x100) / 4)));
    if (off >= 0x180 && off < 0x188) return (uint32_t)((m->bank[1].enabled&visible_irqs(m)) >> (32 * ((off - 0x180) / 4)));
    if (off >= 0x200 && off < 0x208) return (uint32_t)((m->bank[1].pending&visible_irqs(m)) >> (32 * ((off - 0x200) / 4)));
    if (off >= 0x280 && off < 0x288) return (uint32_t)((m->bank[1].pending&visible_irqs(m)) >> (32 * ((off - 0x280) / 4)));
    if (off >= 0x300 && off < 0x308) {
        uint64_t active = 0;
        for (unsigned i = 0; i < m->depth; i++) if (m->frames[i].exception >= 16) active |= UINT64_C(1) << (m->frames[i].exception - 16);
        active&=visible_irqs(m);
        return (uint32_t)(active >> (32 * ((off - 0x300) / 4)));
    }
    if (off>=0x380 && off<0x388) return secure_bank ? (uint32_t)(m->itns>>(32*((off-0x380)/4))) : 0;
    if (off >= 0x400 && off < 0x434) { uint32_t value=0;for(unsigned i=0;i<4;i++) if (visible_irqs(m)&(UINT64_C(1)<<(off-0x400+i))) value|=(uint32_t)m->bank[1].priority[off-0x400+i]<<(i*8);return value;}
    if (off >= 0xd18 && off < 0xd24) { uint32_t value = 0; for (unsigned i = 0; i < 4; i++) value |= (uint32_t)m->b->system_priority[off - 0xd18 + i + 4] << (i * 8); return value; }
    *available = false; return 0;
}
bool sim_m33_write(sim_t *s, uint32_t a, uint32_t value) {
    m33_t *m = s->m33;
    if (a >= 0xe002e000u && a < 0xe002f000u) {
        m33_bank_t *saved = m->b; m->b = &m->bank[0];
        bool result = sim_m33_write(s, a - 0x20000u, value);
        m->b = saved; return result;
    }
    uint32_t off = a - 0xe000e000u;
    bool secure_bank=m->b==&m->bank[1];
    if (!secure_bank && (off==0xd8c || (off>=0xdd0 && off<=0xde8))) return true;
    switch (off) {
    case 0x008:
        if (!s->sdk_mode && !s->rom_mode) return false;
        if (value & ~0x20000000u) sim_fail(s, "M33 SDK supports ACTLR.EXTEXCLALL only");
        else m->b->actlr = value;
        /* Saved local monitors are invalidated by shared SRAM write hooks. */
        return true;
    case 0x010: m->b->systick_ctrl = value & 7; return true;
    case 0x014: m->b->systick_load = value & 0xffffffu; return true;
    case 0x018: m->b->systick_value = 0; m->b->systick_flag = false; return true;
    case 0xd04: if (value & (1u << 28)) m->b->pendsv_pending = true; if (value & (1u << 27)) m->b->pendsv_pending = false; if (value & (1u << 26)) m->b->systick_pending = true; if (value & (1u << 25)) m->b->systick_pending = false; return true;
    case 0xd08: m->b->vtor = value & ~0x1ffu; return true;
    case 0xd0c:
        if (value>>16!=0x05fa) return true;
        if (value&0x704u) {sim_fail(s,"M33 AIRCR reset/priority grouping configuration is unsupported");return true;}
        if (secure_bank) m->aircr=value&0x6008u;
        return true;
    case 0xd10: if (value & ~16u) { sim_fail(s, "M33 unsupported sleep/security configuration"); return true; } m->b->scr = value; return true;
    case 0xd14: if (value & ~0x201u) { sim_fail(s, "M33 unsupported CCR configuration"); return true; } m->b->ccr = value | 0x201u; return true;
    case 0xd24:
        if (value & ~((15u << 16) | 0xcbfu)) sim_fail(s, "M33 unsupported fault/security configuration");
        else m->b->shcsr = value & ((secure_bank ? 15u : 7u) << 16);
        return true;
    case 0xd34: m->b->mmfar = value; return true;
    case 0xd38: m->b->bfar = value; return true;
    case 0xd8c:
        if(value&0xc00) {sim_fail(s,"M33 Non-secure floating-point sharing is unsupported; keep NSACR.CP10/11 clear");return true;}
        m->nsacr = value & 0xff; m->security_dirty = true; return true;
    case 0xdd0: m->sau.ctrl = value & 3; m->sau_dirty = true; return true;
    case 0xdd4: return true;
    case 0xdd8: m->sau.rnr = value & 7; m->sau_dirty = true; return true;
    case 0xddc: m->sau.rbar[m->sau.rnr] = value & ~31u; m->sau_dirty = true; return true;
    case 0xde0: m->sau.rlar[m->sau.rnr] = value & ~28u; m->sau_dirty = true; return true;
    case 0xde4: m->sfsr &= ~value; m->security_dirty = true; return true;
    case 0xde8: m->sfar = value; m->security_dirty = true; return true;
    case 0xd94:
        if ((value & ~7u) || (value & 3) == 2) sim_fail(s, "M33 reserved MPU_CTRL configuration");
        else { m->b->mpu.ctrl = value; m->b->mpu_dirty = true; }
        return true;
    case 0xd98: m->b->mpu.rnr = value & 7; m->b->mpu_dirty = true; return true;
    case 0xdc0: case 0xdc4: m->b->mpu.mair[(off-0xdc0)/4] = value; m->b->mpu_dirty = true; return true;
    case 0xd28: m->b->cfsr &= ~value; m->b->dirty |= 16; return true;
    case 0xd2c: m->b->hfsr &= ~value; m->b->dirty |= 32; return true;
    case 0xd88:
        if (value & ~0x00f0c303u) { sim_fail(s, "M33 unsupported coprocessor access configuration"); return true; }
        for (unsigned cp = 0; cp <= 7; cp++) {
            if (((value >> (cp * 2)) & 3) == 2) {
                sim_fail(s, "M33 reserved CP%u access configuration", cp); return true;
            }
        }
        /* RP2350 CP11 is ignored (its mismatched read value is UNKNOWN).
         * The SDK correctly enables FP through CP10 alone. Keep the stricter
         * original direct-load contract while accepting that SDK sequence. */
        if (((value >> 20) & 3) == 2 || (!s->sdk_mode && !s->rom_mode && ((value >> 20) & 3) != ((value >> 22) & 3))) {
            sim_fail(s, "M33 reserved or mismatched CP10/CP11 access configuration"); return true;
        }
        m->b->cpacr = value; m->b->dirty |= 1; return true;
    case 0xf34: if (value & ~0x80000000u) { sim_fail(s, "M33 lazy FP/security stacking is unsupported; use eager ASPEN only"); return true; } m->b->fpccr = value; m->b->dirty |= 2; return true;
    case 0xf38: return true; /* FPCAR is read-only in this eager profile. */
    case 0xf3c: m->b->fpdscr = value & 0x07c00000u; m->b->dirty |= 8; return true;
    case 0xf00: if (value >= 52) { sim_fail(s, "M33 STIR IRQ outside RP2350"); return true; } m->bank[1].pending |= (UINT64_C(1)<<value)&visible_irqs(m); return true;
    default: break;
    }
    if (off >= 0xd9c && off <= 0xdb8) {
        unsigned slot = (off - 0xd9c) / 8;
        unsigned region = slot ? (m->b->mpu.rnr & ~3u) | slot : m->b->mpu.rnr;
        if ((off-0xd9c) & 4) m->b->mpu.rlar[region] = value & ~16u;
        else if (((value >> 3) & 3) == 1) { sim_fail(s, "M33 reserved MPU shareability configuration"); return true; }
        else m->b->mpu.rbar[region] = value;
        m->b->mpu_dirty = true; return true;
    }
    if (off >= 0x100 && off < 0x108) {m->bank[1].enabled|=((uint64_t)value<<(32*((off-0x100)/4)))&visible_irqs(m);return true;}
    if (off >= 0x180 && off < 0x188) {m->bank[1].enabled&=~(((uint64_t)value<<(32*((off-0x180)/4)))&visible_irqs(m));return true;}
    if (off >= 0x200 && off < 0x208) {m->bank[1].pending|=((uint64_t)value<<(32*((off-0x200)/4)))&visible_irqs(m);return true;}
    if (off >= 0x280 && off < 0x288) {m->bank[1].pending&=~(((uint64_t)value<<(32*((off-0x280)/4)))&visible_irqs(m));return true;}
    if (off>=0x380 && off<0x388) {
        if (secure_bank) {unsigned shift=32*((off-0x380)/4);m->itns=((m->itns&~(UINT64_C(0xffffffff)<<shift))|((uint64_t)value<<shift))&IRQ_MASK;}
        return true;
    }
    if (off >= 0x400 && off < 0x434) {for(unsigned i=0;i<4;i++) if(visible_irqs(m)&(UINT64_C(1)<<(off-0x400+i))) m->bank[1].priority[off-0x400+i]=(uint8_t)(value>>(i*8))&0xf0;return true;}
    if (off >= 0xd18 && off < 0xd24) { for (unsigned i = 0; i < 4; i++) m->b->system_priority[off - 0xd18 + i + 4] = (uint8_t)(value >> (i * 8)) & 0xf0; return true; }
    return false;
}

static void systick_advance_bank(sim_t *s, unsigned core, m33_bank_t *b, uint64_t cycles, uint64_t before) {
    if (!s->core[core].launched) return;
    if (!(b->systick_ctrl & 1)) return;
    uint64_t ticks = b->systick_ctrl & 4 ? cycles : sim_rp2350_proc_ticks(s, core, before);
    if (!ticks) return;
    uint64_t period = (uint64_t)b->systick_load + 1;
    uint64_t until = b->systick_value ? b->systick_value : period;
    if (ticks >= until) {
        b->systick_flag = true;
        if (b->systick_ctrl & 2) b->systick_pending = true;
        b->systick_value = (uint32_t)((period - (ticks - until) % period) % period);
    } else b->systick_value = (uint32_t)(until - ticks);
}
static void systick_advance(sim_t *s, uint64_t cycles, uint64_t before) {
    for (unsigned i=0;i<2;i++) for(unsigned bank=0;bank<2;bank++) systick_advance_bank(s,i,&s->m33_core[i]->bank[bank],cycles,before);
}
static void retired(sim_t *s) {
    uint64_t before = s->now, numerator = (uint64_t)s->remainder + 1000000000u;
    s->now += numerator / s->hz; s->remainder = (uint32_t)(numerator % s->hz);
    s->instructions++; s->core[s->active_core].instructions++;
    s->m33->exclusive_address = hidden(s, UC_PROBE_EXCLUSIVE_ADDRESS);
    s->next_core = 1 - s->active_core;
    systick_advance(s, 1, before);
    sim_rp2350_peripheral_ticks(s);
    if (s->request_pending && s->reason == SIM_BUDGET) s->reason = SIM_DEVICE_REQUEST;
}
static void service(sim_t *s) {
    while (s->input_count && s->inputs[0].time <= s->now) {
        input_t input = s->inputs[0];
        memmove(s->inputs, s->inputs + 1, --s->input_count * sizeof(input_t));
        sim_emit(s, SIM_EVENT_INPUT, input.kind == SIM_EVENT_GPIO ? input.pin :
                 input.kind == SIM_EVENT_UART ? 30 + input.pin : 32 + input.pin, input.value);
        sim_rp2350_input(s, &input);
    }
    sim_multicore_service(s);
    sim_rp2350_service(s);
}
static int return_instruction(sim_t *s, uint32_t pc, uint16_t first, uint16_t second, unsigned size) {
    uint32_t target = 0, mask = 0, sp = reg(s, UC_ARM_REG_SP);
    if (size == 2 && (first & 0xff87) == 0x4700) target = reg(s, regs[(first >> 3) & 15]);
    if (size == 2 && (first & 0xff00) == 0xbd00) mask = (first & 255) | (1u << 15);
    if (size == 4 && first == 0xe8bd && (second & 0x8000)) mask = second;
    unsigned count = 0;
    if (mask) {
        for (unsigned i = 0; i < 16; i++) if (mask & (1u << i)) count++;
        if (!in_ram(s, sp, 4 * count) || uc_mem_read(s->cpu, sp + 4 * (count - 1), &target, 4)) return 0;
    }
    bool ldr = size == 4 && first == 0xf85d && second == 0xfb04;
    if (ldr && (!in_ram(s, sp, 4) || uc_mem_read(s->cpu, sp, &target, 4))) return 0;
    bool fnc=target==0xfeffffffu;
    if (!fnc && target < 0xffffff80u) return 0;
    uint32_t bad = 0;
    if ((mask || ldr) && !memory_allowed(s, sp, ldr ? 4 : 4*count, 0, &bad)) {
        if (s->reason == SIM_FAULT || memory_fault(s, bad, false, pc)) return -1;
        return 1;
    }
    if (!fnc && !s->m33->depth && s->active_core == 1 && target == 0xffffffe1u) {
        retired(s); s->core[1].sleeping = 3; return 1;
    }
    if (!fnc && !s->m33->depth) { sim_fail(s, "M33 exception return outside Handler mode at 0x%08x", pc); return -1; }
    if (!fnc && target != s->m33->frames[s->m33->depth - 1].token) { sim_fail(s, "M33 unsupported security EXC_RETURN 0x%08x", target); return -1; }
    if (mask) {
        for (unsigned i = 0; i < 15; i++) if (mask & (1u << i)) { uint32_t value; uc_mem_read(s->cpu, sp, &value, 4); setreg(s, regs[i], value); sp += 4; }
        setreg(s, UC_ARM_REG_SP, sp + 4);
    } else if (ldr) setreg(s, UC_ARM_REG_SP, sp + 4);
    retired(s);
    if (fnc) return function_return(s) ? -1 : 1;
    return exception_return(s, target) ? -1 : 1;
}

int sim_m33_run(sim_t *s, uint64_t deadline, uint32_t budget) {
    if (!s->loaded) return s->reason = SIM_NO_IMAGE;
    if (s->reason == SIM_FAULT) return SIM_FAULT;
    if (s->request_pending) return SIM_DEVICE_REQUEST;
    if (deadline < s->now) { sim_fail(s, "Run deadline is in the past"); return SIM_FAULT; }
    if (s->reason == SIM_BREAKPOINT) s->core[s->break_core].skip_break = true;
    s->reason = SIM_BUDGET; s->deadline = deadline;
    uint64_t start = s->instructions;
    unsigned event_work = 0;
    while (s->instructions - start < budget && s->reason == SIM_BUDGET) {
        sync_state(s); service(s);
        if (s->reason == SIM_FAULT) break;
        if (s->now >= deadline) { s->reason = SIM_DEADLINE; break; }
        int chosen = -1;
        for (unsigned n = 0; n < 2; n++) {
            unsigned i = (s->next_core + n) % 2;
            core_t *c = &s->core[i]; m33_t *m = s->m33_core[i];
            if (!c->launched || c->sleeping == 3) continue;
            bool irq = (m->bank[0].pending&m->bank[0].enabled) || (m->bank[1].pending&m->bank[1].enabled) ||
                m->bank[0].systick_pending || m->bank[1].systick_pending || m->bank[0].pendsv_pending || m->bank[1].pendsv_pending;
            if (c->sleeping && (irq || (c->sleeping == 2 && c->event_flag))) {
                if (c->sleeping == 2) c->event_flag = 0;
                c->sleeping = 0;
            }
            if (!c->sleeping) { chosen = (int)i; break; }
        }
        if (chosen < 0) {
            if (++event_work > budget) break;
            uint64_t next = sim_rp2350_next_event(s, deadline);
            if (s->input_count && s->inputs[0].time < next) next = s->inputs[0].time;
            for (unsigned i = 0; i < 2; i++) {
                m33_t *m = s->m33_core[i];
                if (!s->core[i].launched || s->core[i].sleeping==3) continue;
                for(unsigned bank=0;bank<2;bank++) {
                m33_bank_t *b=&m->bank[bank];
                if ((b->systick_ctrl&3)!=3) continue;
                uint64_t ticks = b->systick_value ? b->systick_value : (uint64_t)b->systick_load + 1;
                uint64_t due;
                if (b->systick_ctrl & 4) {
                    uint64_t delta = (ticks * 1000000000u + s->hz - 1) / s->hz;
                    due = delta < UINT64_MAX - s->now ? s->now + delta : UINT64_MAX;
                } else due = sim_rp2350_proc_deadline(s, i, ticks);
                if (due < next) next = due;
                }
            }
            if (next == UINT64_MAX) { s->reason = SIM_IDLE; break; }
            if (next <= s->now) { sim_fail(s, "M33 peripheral event did not advance time"); break; }
            uint64_t before = s->now, elapsed = next - before;
            s->now = next; s->remainder = 0;
            systick_advance(s, (elapsed / 1000000000u) * s->hz + (elapsed % 1000000000u) * s->hz / 1000000000u, before);
            sim_rp2350_peripheral_ticks(s);
            if (s->request_pending && s->reason == SIM_BUDGET) s->reason = SIM_DEVICE_REQUEST;
            continue;
        }
        if (sim_m33_select(s, (unsigned)chosen)) break;
        m33_t *m = s->m33;
        refresh_security(s);
        unsigned exception = pending(s);
        uint32_t pc = reg(s, UC_ARM_REG_PC);
        if (exception) { if (enter_as(s, exception&255, pc,(exception&256)!=0)) break; continue; }
        uint32_t attributes=0;
        uc_err attr_error=uc_probe_mclass_attribution(s->cpu,UC_PROBE_MCLASS_VERSION,pc,1,&attributes);
        if (attr_error) {sim_fail(s,"M33 attribution query: %s",uc_strerror(attr_error));break;}
        if ((attributes&1)==(unsigned)m->secure) {
            if (!m->secure && (attributes&2)) {
                uint16_t sg[2]={0};uint32_t tail=0;
                uc_probe_mclass_attribution(s->cpu,UC_PROBE_MCLASS_VERSION,pc+2,1,&tail);
                if (!executable(s,pc,4) || uc_mem_read(s->cpu,pc,sg,4) || sg[0]!=0xe97f || sg[1]!=0xe97f || !(tail&2)) {
                    if (security_fault(s,1,pc,pc)) break;
                    continue;
                }
                if (switch_security(s,true)) break;
                uint32_t sg_bad=0;
                if (!memory_allowed(s,pc,4,2,&sg_bad)) {
                    if (memory_fault(s,sg_bad,true,pc)) break;
                    continue;
                }
                setreg(s,UC_ARM_REG_LR,reg(s,UC_ARM_REG_LR)&~1u);
                setreg(s,UC_ARM_REG_CONTROL,reg(s,UC_ARM_REG_CONTROL)&~8u);
                set_itstate(s,0);setreg(s,UC_ARM_REG_PC,(pc+4)|1u);retired(s);continue;
            }
            if (security_fault(s,m->secure ? 0x10 : 1,pc,pc)) break;
            continue;
        }
        uint32_t bad = 0;
        if (!memory_allowed(s, pc, 2, 2, &bad)) {
            if (s->reason == SIM_FAULT || memory_fault(s, bad, true, pc)) break;
            continue;
        }
        if (s->sdk_mode && !privileged(s) && (pc == 0x200 || pc == 0x300 || pc == 0x400)) {
            sim_fail(s, "RP2350 SDK ROM shortcuts require privileged execution"); break;
        }
        int shortcut = s->sdk_mode ? sim_rp2350_sdk_call(s, pc) : 0;
        if (shortcut) { if (shortcut == 1 && s->reason != SIM_FAULT) retired(s); continue; }
        if (!executable(s, pc, 2)) { sim_fail(s, "M33 execution outside ELF at 0x%08x", pc); break; }
        if (!s->core[s->active_core].skip_break && !s->single_step) {
            for (unsigned i = 0; i < s->break_count; i++) if (s->breaks[i] == pc) { s->reason = SIM_BREAKPOINT; s->break_core = s->active_core; break; }
            if (s->reason != SIM_BUDGET) break;
        }
        s->core[s->active_core].skip_break = false;
        uint16_t words[2] = {0}; uc_mem_read(s->cpu, pc, words, 2);
        unsigned size = (words[0] & 0xf800) >= 0xe800 ? 4 : 2;
        if (size == 4 && (!executable(s, pc, 4) || uc_mem_read(s->cpu, pc + 2, &words[1], 2))) { sim_fail(s, "M33 truncated Thumb-2 instruction"); break; }
        if (size == 4 && !memory_allowed(s, pc, 4, 2, &bad)) {
            if (s->reason == SIM_FAULT || memory_fault(s, bad, true, pc)) break;
            continue;
        }
        unsigned it = itstate(reg(s, UC_ARM_REG_XPSR));
        if ((words[0] & 0xff00) == 0xbf00 && (words[0] & 15)) {
            if (it || ((words[0] >> 4) & 15) >= 14) { if (fault(s, CFSR_UNDEFINSTR, pc)) break; continue; }
            /* Unicorn may combine IT with its first conditional instruction in
             * a counted step. Establish a real stopped boundary for dispatch,
             * breakpoints, faults and single stepping. */
            set_itstate(s, words[0] & 255);
            setreg(s, UC_ARM_REG_PC, (pc + 2) | 1u); retired(s); continue;
        }
        if (it && !condition_passed(it >> 4, reg(s, UC_ARM_REG_XPSR))) {
            advance_it(s, it); setreg(s, UC_ARM_REG_PC, (pc + size) | 1u); retired(s); continue;
        }
        int returning = return_instruction(s, pc, words[0], words[1], size);
        if (returning) { if (returning < 0) break; continue; }
        if ((words[0] & 0xff00) == 0xbe00) { advance_it(s, it); setreg(s, UC_ARM_REG_PC, (pc + 2) | 1); s->reason = SIM_BREAKPOINT; s->break_core = s->active_core; break; }
        if ((words[0] & 0xff00) == 0xdf00) {
            advance_it(s, it);
            retired(s);
            uint32_t basepri = reg(s, UC_ARM_REG_BASEPRI);
            bool masked = reg(s, UC_ARM_REG_PRIMASK) || reg(s, UC_ARM_REG_FAULTMASK) ||
                          (basepri && priority(s, 11) >= mask_priority(s,basepri)) ||
                          priority(s, reg(s, UC_ARM_REG_IPSR)) <= priority(s, 11);
            if (masked ? hardfault(s, pc + 2) : enter(s, 11, pc + 2)) break;
            continue;
        }
        if (words[0] == 0xbf40) { advance_it(s, it); s->core[0].event_flag = s->core[1].event_flag = 1; setreg(s, UC_ARM_REG_PC, (pc + 2) | 1); retired(s); continue; }
        if (words[0] == 0xbf20 || words[0] == 0xbf30) {
            advance_it(s, it);
            setreg(s, UC_ARM_REG_PC, (pc + 2) | 1); retired(s);
            s->core[s->active_core].sleeping = words[0] == 0xbf20 && s->core[s->active_core].event_flag ? 0 : words[0] == 0xbf20 ? 2 : 1;
            if (words[0] == 0xbf20) s->core[s->active_core].event_flag = 0;
            continue;
        }
        bool blxns=size==2 && (words[0]&0xff87)==0x4784;
        bool bxns=size==2 && (words[0]&0xff87)==0x4704;
        if ((bxns || blxns) && m->secure && !(reg(s,regs[(words[0]>>3)&15])&1) &&
            (reg(s,UC_ARM_REG_CONTROL)&12)) {
            sim_fail(s,"M33 Secure/Non-secure call with live floating-point context is unsupported");break;
        }
        uint32_t call_sp=reg(s,UC_ARM_REG_SP),call_ipsr=reg(s,UC_ARM_REG_IPSR);
        bool ns_call=blxns && m->secure && !(reg(s,regs[(words[0]>>3)&15])&1);
        if (ns_call && m->call_depth==16) {sim_fail(s,"M33 Secure/Non-secure call nesting limit");break;}
        if ((bxns || blxns) && !m->secure) {
            if (fault(s,CFSR_UNDEFINSTR,pc)) break;
            continue;
        }
        if (words[0]==0xe97f && words[1]==0xe97f) {
            if (m->secure) set_itstate(s,0);
            setreg(s,UC_ARM_REG_PC,(pc+4)|1);retired(s);continue;
        }
        bool coprocessor = size == 4 && ((words[0] & 0xec00) == 0xec00);
        unsigned cp = (words[1] >> 8) & 15;
        if (coprocessor && cp != 10 && cp != 11) {
            if (cp != 0 && cp != 4 && cp != 7) { sim_fail(s, "M33 unsupported custom coprocessor CP%u at 0x%08x", cp, pc); break; }
            unsigned permission = (m->b->cpacr >> (cp * 2)) & 3;
            if ((!m->secure && !(m->nsacr&(1u<<cp))) || !(permission & 1) || (permission == 1 && !privileged(s))) { if (fault(s, CFSR_NOCP, pc)) break; continue; }
            int result = sim_coproc_execute(s, &m->coproc, words[0], words[1]);
            if (!result) break;
            if (result == 2) {
                if (reg(s,UC_ARM_REG_IPSR)==2) { sim_fail(s, "RP2350 RCP integrity fault in NMI; execution stalled"); break; }
                if (enter(s, 2, pc)) break;
                continue;
            }
            advance_it(s, it); setreg(s, UC_ARM_REG_PC, (pc + 4) | 1u); retired(s); continue;
        }
        /* CP10/CP11 access 01 permits privileged execution only. */
        uint32_t cp10 = (m->b->cpacr >> 20) & 3, cp11 = (m->b->cpacr >> 22) & 3;
        if (coprocessor && ((!m->secure && !(m->nsacr&(1u<<10))) || !(cp10 & 1) || (cp10 == 1 && !privileged(s)) ||
            (!s->sdk_mode && !s->rom_mode && (!(cp11 & 1) || (cp11 == 1 && !privileged(s)))))) { if (fault(s, CFSR_NOCP, pc)) break; continue; }
        uc_err error = uc_emu_start(s->cpu, pc | 1u, 0, 0, 1);
        sim_rp2350_restore_rom(s);
        restore_basepri_operand(s);
        refresh_security(s);
        if (ns_call && !m->secure) {
            m->calls[m->call_depth].sp=call_sp-8;
            m->calls[m->call_depth].pc=(pc+2)|1;
            m->calls[m->call_depth].ipsr=call_ipsr;m->call_depth++;
        }
        setreg(s, UC_ARM_REG_BASEPRI, reg(s, UC_ARM_REG_BASEPRI) & PRIORITY_MASK);
        if (s->reason == SIM_FAULT) break;
        if (error) {
            uint32_t flags = hidden(s, UC_PROBE_CFSR);
            uint32_t trap = hidden(s, UC_PROBE_EXCEPTION);
            /* CFSR bits are sticky: an earlier recovered STKOF must not mask
             * a different synchronous exception from the current instruction. */
            if ((flags & ~m->b->cfsr & CFSR_STKOF) || trap == UC_PROBE_EXCEPTION_STACK_LIMIT) { if (fault(s, CFSR_STKOF, pc)) break; continue; }
            if (trap == UC_PROBE_EXCEPTION_MEMORY_DATA || trap == UC_PROBE_EXCEPTION_MEMORY_FETCH) {
                uint32_t address = hidden(s, UC_PROBE_FAULT_ADDRESS);
                bool fetch = trap == UC_PROBE_EXCEPTION_MEMORY_FETCH;
                uint32_t fsr=hidden(s,UC_PROBE_FAULT_STATUS)&15;
                m->protection_kind=fsr==0xe ? 2 : fsr==0xf ? 4 : fsr==8 ? 3 : 1;
                if ((hidden(s,UC_PROBE_FAULT_STATUS)&15)==8 || (!fetch && address >= 0xe0000000u && address < 0xe0100000u)) {
                    m->b->bfar = address;
                    if (configurable_fault(s, 5, fetch ? 0x100u : 0x8200u, pc)) break;
                    continue;
                }
                uint32_t fault_pc = fetch ? reg(s, UC_ARM_REG_PC) : pc;
                /* Unicorn may fetch the destination block after a completed
                 * branch before its instruction-count hook stops the run. */
                if (fetch && fault_pc != pc) retired(s);
                if (fetch && m->protection_kind==4) continue; /* SG is checked at the next stopped boundary. */
                if (memory_fault(s, address, fetch, fault_pc)) break;
                continue;
            }
            if (trap == UC_PROBE_EXCEPTION_NO_COPROCESSOR) { if (fault(s, CFSR_NOCP, pc)) break; continue; }
            if (error == UC_ERR_INSN_INVALID || trap == UC_PROBE_EXCEPTION_UNDEFINED || (words[0] & 0xff00) == 0xde00) { if (fault(s, CFSR_UNDEFINSTR, pc)) break; continue; }
            sim_fail(s, "M33 CPU fault at 0x%08x: %s", pc, uc_strerror(error)); break;
        }
        retired(s);
    }
    sync_state(s);
    return s->reason;
}

static void reset_controller(sim_t *s, unsigned core, uint32_t vtor) {
    m33_t *m = s->m33_core[core];
    memset(m, 0, sizeof(*m)); memset(&s->core[core], 0, sizeof(s->core[core]));
    m->b = &m->bank[1]; m->secure = true;
    for (unsigned bank = 0; bank < 2; bank++) {
        m->bank[bank].vtor = vtor; m->bank[bank].ccr = 0x201u;
        m->bank[bank].fpccr = 1u << 31;
        m->bank[bank].dirty = 63; m->bank[bank].mpu_dirty = true;
    }
    m->sau_dirty = m->security_dirty = true;
    m->exclusive_address = UINT32_MAX;
}
void sim_m33_reset(sim_t *s) {
    for (unsigned i = 0; i < 2; i++) {
        if (!s->m33_core[i]) s->m33_core[i] = calloc(1, sizeof(m33_t));
        if (!s->m33_core[i]) { sim_fail(s, "Cannot allocate M33 controller"); return; }
        reset_controller(s, i, s->vector_base);
    }
    s->active_core = s->next_core = s->break_core = 0;
    s->m33 = s->m33_core[0]; s->core[0].launched = true;
}
int sim_m33_init_core(sim_t *s, unsigned core, uint32_t vtor, uint32_t sp, uint32_t entry) {
    unsigned saved = s->active_core;
    restore_basepri_operand(s); sync_state(s);
    uc_err error = uc_context_save(s->cpu, s->contexts[saved]);
    if (!error) error = uc_context_restore(s->cpu, s->initial_context);
    if (error) return sim_fail(s, "M33 initialize context: %s", uc_strerror(error));
    reset_controller(s, core, vtor);
    s->active_core = core; s->m33 = s->m33_core[core];
    setreg(s, UC_ARM_REG_XPSR, T_BIT);
    setreg(s, UC_ARM_REG_MSP, sp); setreg(s, UC_ARM_REG_PSP, sp);
    setreg(s, UC_ARM_REG_CONTROL, 0); setreg(s, UC_ARM_REG_LR, 0xffffffe1u);
    setreg(s, UC_ARM_REG_PC, entry | 1u); sync_state(s);
    s->core[core].launched = entry != 0;
    error = uc_context_save(s->cpu, s->contexts[core]);
    if (saved != core && !error) error = uc_context_restore(s->cpu, s->contexts[saved]);
    s->active_core = saved; s->m33 = s->m33_core[saved];
    if (!error) error = uc_ctl_flush_tb(s->cpu);
    if (!error) error = uc_ctl_flush_tlb(s->cpu);
    return error ? sim_fail(s, "M33 initialize core: %s", uc_strerror(error)) : 0;
}
int sim_m33_open(sim_t *s) {
    if (!s->m33) sim_m33_reset(s);
    if (!s->m33) return -1;
    uc_err error = uc_open(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS, &s->cpu);
    if (!error) error = uc_ctl_set_cpu_model(s->cpu, UC_CPU_ARM_CORTEX_M33);
    if (!error) error = sim_rp2350_map(s);
    uc_hook priority_hook, write_hook;
    if (!error) error = uc_hook_add(s->cpu, &priority_hook, UC_HOOK_CODE, (void *)basepri_operand, s, 1, 0);
    if (!error) error = uc_hook_add(s->cpu, &write_hook, UC_HOOK_MEM_WRITE, (void *)memory_write, s, RAM_BASE, RAM_BASE + s->target->caps.ram_size - 1);
    if (error) return sim_fail(s, "M33 backend setup: %s", uc_strerror(error));
    setreg(s, UC_ARM_REG_XPSR, T_BIT);
    error = uc_context_alloc(s->cpu, &s->initial_context);
    if (!error) error = uc_context_save(s->cpu, s->initial_context);
    for (unsigned i = 0; i < 2 && !error; i++) error = uc_context_alloc(s->cpu, &s->contexts[i]);
    if (error) return sim_fail(s, "M33 allocate context: %s", uc_strerror(error));
    /* Both context slots must be initialized before init_core saves core 0. */
    for (unsigned i = 0; i < 2; i++) uc_context_save(s->cpu, s->contexts[i]);
    if (sim_m33_init_core(s, 1, s->vector_base, s->stack, 0)) return -1;
    return sim_m33_init_core(s, 0, s->vector_base, s->stack, s->entry);
}
void sim_m33_close(sim_t *s) {
    for (unsigned i = 0; i < 2; i++) {
        if (s->contexts[i]) { uc_context_free(s->contexts[i]); s->contexts[i] = NULL; }
        free(s->m33_core[i]); s->m33_core[i] = NULL;
    }
    if (s->initial_context) { uc_context_free(s->initial_context); s->initial_context = NULL; }
    if (s->cpu) { uc_close(s->cpu); s->cpu = NULL; }
    s->m33 = NULL;
}
void sim_m33_snapshot(sim_t *s, sim_snapshot_v2_t *out) {
    unsigned saved = s->active_core;
    if (sim_m33_select(s, 0)) return;
    for (unsigned i = 0; i < 16; i++) out->registers[i] = reg(s, regs[i]);
    out->xpsr = reg(s, UC_ARM_REG_XPSR);
    sim_m33_select(s, saved);
}
void sim_m33_core_snapshot(sim_t *s, unsigned core, sim_core_snapshot_v2_t *out) {
    unsigned saved = s->active_core;
    if (sim_m33_select(s, core)) { out->available = 0; return; }
    sim_core_snapshot_t *c = &out->state;
    c->instructions = s->core[core].instructions; c->launched = s->core[core].launched; c->sleeping = s->core[core].sleeping;
    for (unsigned i = 0; i < 16; i++) c->registers[i] = reg(s, regs[i]);
    c->xpsr = reg(s, UC_ARM_REG_XPSR); c->msp = reg(s, UC_ARM_REG_MSP); c->psp = reg(s, UC_ARM_REG_PSP);
    c->control = reg(s, UC_ARM_REG_CONTROL); c->primask = reg(s, UC_ARM_REG_PRIMASK);
    c->nvic_enable=(uint32_t)(s->m33->bank[1].enabled&visible_irqs(s->m33));
    c->nvic_pending=(uint32_t)(s->m33->bank[1].pending&visible_irqs(s->m33));c->irq_levels=(uint32_t)(s->m33->bank[1].levels&visible_irqs(s->m33));
    c->vtor = s->m33->b->vtor; c->scr = s->m33->b->scr; c->event_flag = s->core[core].event_flag;
    c->systick_ctrl = s->m33->b->systick_ctrl; c->systick_load = s->m33->b->systick_load; c->systick_value = s->m33->b->systick_value;
    core_fifo_t *fifo=s->m33->secure ? s->fifo : s->ns_fifo;
    c->fifo_status=fifo[core].errors|(fifo[core].count ? 1 : 0)|(fifo[1-core].count<8 ? 2 : 0);
    c->rx_count=fifo[core].count;
    for (unsigned i=0;i<c->rx_count;i++) c->rx[i]=fifo[core].words[(fifo[core].head+i)%8];
    out->basepri = reg(s, UC_ARM_REG_BASEPRI); out->faultmask = reg(s, UC_ARM_REG_FAULTMASK);
    out->msplim = hidden(s, UC_PROBE_MSPLIM); out->psplim = hidden(s, UC_PROBE_PSPLIM);
    for (unsigned i = 0; i < 32; i++) out->fp_registers[i] = reg(s, UC_ARM_REG_S0 + (int)i);
    out->fpscr = reg(s, UC_ARM_REG_FPSCR);
    sim_m33_select(s, saved);
}
void sim_m33_irq_snapshot(sim_t *s, unsigned core, unsigned bank, sim_irq_bank_snapshot_v2_t *out) {
    m33_t *m = s->m33_core[core];
    out->available = m != NULL;
    if (!m) return;
    out->enabled=(uint32_t)((m->bank[1].enabled&visible_irqs(m))>>(bank*32));
    out->pending=(uint32_t)((m->bank[1].pending&visible_irqs(m))>>(bank*32));
    out->levels=(uint32_t)((m->bank[1].levels&visible_irqs(m))>>(bank*32));
    uint64_t active = 0;
    for (unsigned i = 0; i < m->depth; i++) if (m->frames[i].exception >= 16) active |= UINT64_C(1) << (m->frames[i].exception - 16);
    out->active = (uint32_t)((active&visible_irqs(m)) >> (bank * 32));
}

void sim_m33_mpu_snapshot(sim_t *s, unsigned core, sim_mpu_snapshot_v2_t *out) {
    m33_t *m = s->m33_core[core];
    if (!m) return;
    out->available = 1; out->region_count = 8; out->type = 8u << 8;
    out->ctrl = m->b->mpu.ctrl; out->rnr = m->b->mpu.rnr;
    memcpy(out->mair, m->b->mpu.mair, sizeof(out->mair));
    memcpy(out->rbar, m->b->mpu.rbar, sizeof(out->rbar));
    memcpy(out->rlar, m->b->mpu.rlar, sizeof(out->rlar));
    out->cfsr = m->b->cfsr; out->mmfar = m->b->mmfar; out->hfsr = m->b->hfsr; out->shcsr = shcsr_value(m);
}

void sim_m33_fault_snapshot(sim_t *s, unsigned core, sim_fault_snapshot_v2_t *out) {
    m33_t *m = s->m33_core[core];
    if (!m) return;
    out->available = 1;
    out->cfsr = m->b->cfsr; out->hfsr = m->b->hfsr;
    out->mmfar = m->b->mmfar; out->bfar = m->b->bfar; out->shcsr = shcsr_value(m);
}

void sim_m33_security_snapshot(sim_t *s,unsigned core,sim_security_snapshot_v2_t *out) {
    if (!s->m33_core[core]) return;
    unsigned saved=s->active_core;
    if(sim_m33_select(s,core)) return;
    m33_t *m=s->m33;m33_bank_t *view=m->b;
    out->available=1;out->secure=m->secure;
    out->sau_ctrl=m->sau.ctrl;out->sau_rnr=m->sau.rnr;
    memcpy(out->sau_rbar,m->sau.rbar,sizeof(out->sau_rbar));
    memcpy(out->sau_rlar,m->sau.rlar,sizeof(out->sau_rlar));
    out->nsacr=m->nsacr;out->sfsr=m->sfsr;out->sfar=m->sfar;out->aircr=m->aircr;
    out->itns[0]=(uint32_t)m->itns;out->itns[1]=(uint32_t)(m->itns>>32);
    for(unsigned i=0;i<2;i++) {
        sim_security_bank_v2_t *d=&out->bank[i];m33_bank_t *b=&m->bank[i];m->b=b;
        uint32_t *fields[]={&d->msp,&d->psp,&d->msplim,&d->psplim,&d->control,&d->primask,&d->basepri,&d->faultmask};
        const unsigned ids[]={UC_PROBE_MSP,UC_PROBE_PSP,UC_PROBE_MSPLIM,UC_PROBE_PSPLIM,UC_PROBE_CONTROL,UC_PROBE_PRIMASK,UC_PROBE_BASEPRI,UC_PROBE_FAULTMASK};
        for(unsigned j=0;j<8;j++) {
            uc_err err=uc_probe_mclass_read(s->cpu,UC_PROBE_MCLASS_VERSION,ids[j],i,fields[j]);
            if(err) {out->available=0;sim_fail(s,"M33 security snapshot: %s",uc_strerror(err));}
        }
        d->vtor=b->vtor;d->cpacr=b->cpacr;d->mpu_ctrl=b->mpu.ctrl;d->mpu_rnr=b->mpu.rnr;
        memcpy(d->mair,b->mpu.mair,sizeof(d->mair));memcpy(d->rbar,b->mpu.rbar,sizeof(d->rbar));memcpy(d->rlar,b->mpu.rlar,sizeof(d->rlar));
        d->cfsr=b->cfsr;d->hfsr=b->hfsr;d->mmfar=b->mmfar;d->bfar=b->bfar;d->shcsr=shcsr_value(m);
    }
    m->b=view;sim_m33_select(s,saved);
}
