#ifndef PICOWORKBENCH_SHA256_H
#define PICOWORKBENCH_SHA256_H
#include <stdint.h>
void sim_sha256_init(uint32_t hash[8]);
void sim_sha256_block(uint32_t hash[8],const uint8_t block[64]);
#endif
