/* RP2350 A2 IDAU and Armv8-M SAU attribution. Derived from the pinned QEMU
 * v8m_security_lookup implementation disabled in upstream Unicorn 2.1.4.
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
void v8m_security_lookup(CPUARMState *env, uint32_t address,
                       MMUAccessType access_type, ARMMMUIdx mmu_idx,
                       V8M_SAttributes *sattrs)
{
    struct uc_struct *uc = env->uc;
    /* RP2350 mirrors ROM attribution every 32 KiB below XIP. ROM data is
     * exempt below SGs; fetches above the hardwired 0x4300 watermark consult
     * SAU. Peripherals and SIO are exempt, and never executable in hardware. */
    uint32_t rom = address & 0x7fff;
    bool in_rom = address < 0x10000000u;
    bool exempt = (in_rom && rom < 0x7e00 &&
                   (access_type != MMU_INST_FETCH || rom < 0x4300)) ||
                  (address >= 0x40000000u && address < 0x60000000u) ||
                  (address >= 0xd0000000u && address < 0xe0000000u);
    bool idau_nsc = in_rom && rom >= 0x7e00;
    if (access_type == MMU_INST_FETCH && address >= 0xf0000000u) return;
    bool ppb = address >= 0xe0000000u && address < 0xe0100000u;
    if (exempt || ppb) {
        sattrs->ns = !regime_is_secure(env, mmu_idx);
        return;
    }
    sattrs->irvalid = true;
    sattrs->iregion = idau_nsc ? 1 : 0;
    if (!(env->sau.ctrl & 1)) {
        sattrs->ns = (env->sau.ctrl & 2) != 0;
    } else {
        uint32_t page = address & TARGET_PAGE_MASK;
        uint32_t end = page + TARGET_PAGE_SIZE - 1;
        for (unsigned r = 0; r < 8; r++) {
            uint32_t base = env->sau.rbar[r] & ~31u;
            uint32_t limit = env->sau.rlar[r] | 31u;
            if (!(env->sau.rlar[r] & 1) || limit < base) continue;
            if (base <= address && address <= limit) {
                if (base > page || limit < end) sattrs->subpage = true;
                if (sattrs->srvalid) {
                    sattrs->ns = sattrs->nsc = sattrs->srvalid = false;
                    sattrs->sregion = 0;
                    break;
                }
                sattrs->ns = !(env->sau.rlar[r] & 2);
                sattrs->nsc = (env->sau.rlar[r] & 2) != 0;
                sattrs->srvalid = true;
                sattrs->sregion = r;
            } else if (ranges_overlap(base, limit-base+1, page, TARGET_PAGE_SIZE)) {
                sattrs->subpage = true;
            }
        }
    }
    if (idau_nsc && sattrs->ns) {
        sattrs->ns = false;
        sattrs->nsc = true;
    }
}
