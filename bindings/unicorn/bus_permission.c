/* RP2350's shared ACCESSCTRL filters precede the downstream bus side effects.
 * SPDX-License-Identifier: GPL-2.0-or-later
 */
#include "rp2350_access.h"
static bool probe_bus_denied(CPUARMState *env, uint32_t address,
                             MMUAccessType access, ARMMMUIdx index)
{
    if (!env->probe_bus.enabled) return false;
    bool secure = regime_is_secure(env, index);
    if (env->probe_bus.core==1 && (env->probe_bus.force&2)) secure=false;
    if (!secure && ((address>=0xe002e000u && address<0xe002f000u) ||
                    (address>=0xd0020000u && address<0xd0021000u))) return true;
    V8M_SAttributes attrs = {0};
    v8m_security_lookup(env, address, access, index, &attrs);
    if (attrs.ns) secure = false;
    if (address>=0x14000000u && address<0x18000000u &&
        (env->probe_bus.xip & (secure ? 0x10 : 0x20))) return true;
    if (address>=0x1c000000u && address<0x20000000u &&
        (env->probe_bus.xip & (secure ? 0x40 : 0x80))) return true;
    if (address>=0x18000000u && address<0x1c000000u &&
        !secure && !(env->probe_bus.xip&0x100)) return true;
    return !rp2350_bus_allowed(env->probe_bus.permission, address,
        access == MMU_DATA_STORE, secure, !regime_is_user(env, index),
        env->probe_bus.core, env->probe_bus.force);
}
