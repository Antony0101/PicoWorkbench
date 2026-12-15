/* Pico 2: PIO2 SM3 drives/samples GP25. DMA13 supplies eight words;
 * DMA15 records them, then IRQ3 wakes the CPU and the example halts. */
#include "pico/stdlib.h"
#include "hardware/pio.h"
#include "hardware/dma.h"
#include "hardware/irq.h"
static const uint16_t instructions[] = {0x80a0, 0x6001, 0x4001, 0x8020};
static const struct pio_program program = {
    .instructions=instructions, .length=4, .origin=-1,
    .pio_version=1, .used_gpio_ranges=2
};
static const uint32_t sent[8] = {0,1,0,1,1,0,0,1};
volatile uint32_t received[8], completed;
static void on_dma(void) {
    dma_irqn_acknowledge_channel(3, 15);
    ++completed;
}
int main(void) {
    PIO pio = pio2; uint sm = 3;
    uint offset = pio_add_program(pio, &program);
    pio_gpio_init(pio, 25);
    pio_sm_config config = pio_get_default_sm_config();
    sm_config_set_wrap(&config, offset, offset+3);
    sm_config_set_out_pins(&config, 25, 1);
    sm_config_set_in_pins(&config, 25);
    sm_config_set_in_pin_count(&config, 1);
    sm_config_set_in_shift(&config, false, false, 32);
    sm_config_set_clkdiv(&config, 2.5f);
    pio_sm_init(pio, sm, offset, &config);
    pio_sm_set_consecutive_pindirs(pio, sm, 25, 1, true);
    dma_channel_claim(13); dma_channel_claim(15);
    dma_channel_config tx = dma_channel_get_default_config(13);
    channel_config_set_transfer_data_size(&tx, DMA_SIZE_32);
    channel_config_set_read_increment(&tx, true);
    channel_config_set_write_increment(&tx, false);
    channel_config_set_dreq(&tx, pio_get_dreq(pio, sm, true));
    dma_channel_configure(13, &tx, &pio->txf[sm], sent, 8, false);
    dma_channel_config rx = dma_channel_get_default_config(15);
    channel_config_set_transfer_data_size(&rx, DMA_SIZE_32);
    channel_config_set_read_increment(&rx, false);
    channel_config_set_write_increment(&rx, true);
    channel_config_set_dreq(&rx, pio_get_dreq(pio, sm, false));
    dma_channel_configure(15, &rx, (void*)received, &pio->rxf[sm], 8, false);
    irq_set_exclusive_handler(DMA_IRQ_3, on_dma);
    dma_irqn_set_channel_enabled(3, 15, true);
    irq_set_enabled(DMA_IRQ_3, true);
    dma_start_channel_mask((1u<<13)|(1u<<15));
    pio_sm_set_enabled(pio, sm, true);
    while (!completed) __asm volatile("wfi");
    pio_sm_set_enabled(pio, sm, false);
    __breakpoint();
    for (;;) __asm volatile("wfi");
}
