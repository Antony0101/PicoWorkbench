/* The real core's PPB bus rejects unprivileged accesses. Unicorn replaces
 * that bus with flat MMIO mappings, so enforce this before a translated load
 * or store can reach a device callback. The host routes the normalized data
 * abort to BusFault, rather than treating it as an MPU permission fault.
 * USERSETMPEND and ITM stimulus exceptions are outside the accepted profile.
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
        if (arm_feature(env, ARM_FEATURE_M_SECURITY) &&
            (uint32_t)address >= 0xe0000000u &&
            (uint32_t)address < 0xe0100000u && regime_is_user(env, mmu_idx)) {
            *prot = 0;
            return;
        }
