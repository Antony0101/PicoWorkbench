/* Isolated Phase 0 replacement for the upstream always-enabled FP stub.
 * Restores M-profile CPACR permission checking for the tested single-Secure
 * execution contract. It does not establish full NSACR/security fault routing.
 */
int fp_exception_el(CPUARMState *env, int cur_el)
{
    if (arm_feature(env, ARM_FEATURE_M)) {
        return v7m_cpacr_pass(env, env->v7m.secure, cur_el != 0) ? 0 : 1;
    }
    return 0;
}
