/* Build identity for the privately linked, pinned Arm execution library. */
#include "rp2040_sim.h"
#ifndef PICOWORKBENCH_BACKEND_ID
#error "The engine requires the verified private Arm backend build"
#endif

const char *sim_backend_identity(void) {
    return PICOWORKBENCH_BACKEND_ID;
}
