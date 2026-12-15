/* RP2350A register front ends for direct, SDK and ordinary A2 ROM execution.
 * Register layouts/reset fields follow pico-sdk 2.2.0 hardware_regs/rp2350.
 * Timing is functional: clk_tick is the documented 12 MHz direct-load source,
 * UART is byte based, and clock/reset readiness transitions are immediate.
 */
#include "rp2350.h"
#include "m33.h"
#include "rp2350_pwm.h"
#include "rp2350_adc.h"
#include "mclass_backend.h"
#include "rp2350_access.h"
#include "sha256.h"
#include <stdlib.h>
#include <string.h>

#define IO_BASE 0x40028000u
#define PAD_BASE 0x40038000u
#define UART0_BASE 0x40070000u
#define TIMER0_BASE 0x400b0000u
#define TICKS_BASE 0x40108000u
#define I2C0_BASE 0x40090000u
#define SPI0_BASE 0x40080000u
#define PWM_BASE 0x400a8000u
#define ADC_BASE 0x400a0000u
#define WATCHDOG_BASE 0x400d8000u
#define POWMAN_BASE 0x40100000u
#define PSM_BASE 0x40018000u
#define RESET_MASK 0x1fffffffu
#define TICK_HZ 12000000u

typedef struct {
    uint64_t value, epoch, alarm_time[4];
    uint32_t alarm[4], armed, intr, inte, intf, latch, high_write;
    uint32_t pause, locked, source, dbg_pause;
} rp2350_timer_t;

typedef struct {
    uint32_t wd_ctrl, wd_counter, wd_reason, scratch[8];
    uint64_t wd_epoch;
    uint32_t pow_timer, pow_inte, pow_intf, pow_badpasswd, pow_freq[4];
    uint64_t pow_time, pow_epoch, pow_alarm;
    unsigned pow_source;
    bool restart;
} rp2350_aon_t;

struct rp2350_state {
    rp2350_timer_t timer[2];
    uint32_t tick_ctrl[6], tick_cycles[6];
    uint64_t tick_epoch[6];
    uint32_t resets, wdsel, voltage, uart_ifls[2];
    uint32_t clock_ctrl[10], clock_div[10], pll[2][4];
    uint32_t xosc_ctrl, xosc_startup;
    bool xosc_badwrite;
    uint32_t gpio_irq_input;
    uint32_t bootlocks, rom_reset_flags, usb_sie_ctrl;
    uint32_t bootram[256], write_once[2];
    uint32_t access[64], access_lock, force_core_ns, gpio_nsmask[2], bus_epoch;
    uint32_t chip_reset, clock_enable[2], boot_vector[4];
    uint32_t trng[64], trng_state, rosc_state;
    uint32_t sha_ctrl, sha_sum[8];
    uint8_t sha_block[64];unsigned sha_count;
    uint32_t otp_lock[64], otp_bootdis, pow_bootdis;
    uint32_t pwrup[4], qmi[21], xip[8], io_qspi[8], pads_qspi[7];
    uint16_t qmi_rx[4];unsigned qmi_head,qmi_count;
    uint32_t qmi_tx[4];unsigned qmi_tx_head,qmi_tx_count;
    bool qmi_auto_active;
    uint32_t flash_address, flash_command, flash_index, flash_status;
    uint8_t flash_program[256];
    bool flash_program_dirty;
    uint32_t unbonded_pads[18], gpio_hi_out, gpio_hi_oe;
    bool rom_locking;
    uint32_t psm_wdsel;
    rp2350_aon_t aon;
    region_t regions[64];
};

static void access_reset(struct rp2350_state *p) {
    memset(p->access,0,sizeof(p->access));
    for (unsigned i=5;i<=58;i++) p->access[i] = i<=16 || i==24 ? 255 : i<=43 ? 252 : 184;
    p->access[22]=p->access[23]=184;
    p->access[46]=p->access[58]=248; /* SHA256, XIP_AUX */
    p->gpio_nsmask[0]=p->gpio_nsmask[1]=0;
    p->bus_epoch++;
}
static void trng_sample(struct rp2350_state *p) {
    for (unsigned i=0;i<6;i++) {
        uint32_t x=p->trng_state;x^=x<<13;x^=x>>17;x^=x<<5;
        p->trng_state=x;p->trng[5+i]=x;
    }
    p->trng[1]=p->trng[4]=1;
}
static void sha_write(sim_t *s, uint32_t off, uint32_t value) {
    struct rp2350_state *p=s->rp2350;
    if (!off) {
        if (value&~0x1317u) { sim_fail(s,"RP2350 reserved SHA256 control");return; }
        p->sha_ctrl=(p->sha_ctrl&~0x1300u)|(value&0x1300);
        if (value&16) p->sha_ctrl&=~16u;
        if (value&1) { sim_sha256_init(p->sha_sum);p->sha_count=0;p->sha_ctrl|=6; }
    } else if (off==4) {
        if (!(p->sha_ctrl&2)) {p->sha_ctrl|=16;return;}
        unsigned at=p->sha_count;
        for (unsigned i=0;i<4;i++) p->sha_block[at+i]=(uint8_t)(value >> (8*((p->sha_ctrl&0x1000) ? i : 3-i)));
        p->sha_count+=4;p->sha_ctrl&=~4u;
        if (p->sha_count==64) {sim_sha256_block(p->sha_sum,p->sha_block);p->sha_count=0;p->sha_ctrl|=4;}
    }
}
static void flash_sync(sim_t *s,uint32_t address,size_t size) {
    static const uint32_t aliases[]={0x10000000u,0x14000000u,0x1c000000u};
    for(unsigned i=0;i<(s->rom_mode ? 3u : 1u);i++) {
        uc_err err=uc_mem_write(s->cpu,aliases[i]+address,s->flash+address,size);
        if(!err) err=uc_ctl_remove_cache(s->cpu,aliases[i]+address,aliases[i]+address+size);
        if(err) {sim_fail(s,"RP2350 flash alias synchronization: %s",uc_strerror(err));return;}
    }
}
static void flash_end(sim_t *s) {
    struct rp2350_state *p=s->rp2350;unsigned command=p->flash_command;
    if(command==2 && p->flash_program_dirty && (p->flash_status&2)) {
        uint32_t at=p->flash_address&~255u;
        memcpy(s->flash+at,p->flash_program,sizeof(p->flash_program));
        flash_sync(s,at,sizeof(p->flash_program));
    }
    if((p->flash_status&2) && (command==0x20 || command==0x52 || command==0xd8 || command==0xc7 || command==0x60)) {
        uint32_t size=command==0x20 ? 4096 : command==0x52 ? 32768 : command==0xd8 ? 65536 : s->target->caps.flash_size;
        if(p->flash_index>=4 || command==0xc7 || command==0x60) {
            uint32_t at=p->flash_address&~(size-1u);
            if((uint64_t)at+size>s->target->caps.flash_size) sim_fail(s,"RP2350 flash erase outside Pico 2 flash");
            else {memset(s->flash+at,255,size);flash_sync(s,at,size);}
        }
    }
    if(command==1 || command==0x31 || command==2 || command==0x20 || command==0x52 || command==0xd8 || command==0xc7 || command==0x60)
        p->flash_status&=~2u;
    p->flash_index=p->flash_command=p->flash_address=0;
    p->flash_program_dirty=false;
}
static uint8_t flash_byte(sim_t *s,uint8_t value,bool output) {
    struct rp2350_state *p=s->rp2350;
    if (!p->flash_index++) {
        p->flash_command=value;p->flash_address=0;
        if (value==6) p->flash_status|=2;
        if (value==4 || value==0x99) p->flash_status&=~2u;
        if(value!=0 && value!=255 && value!=0xf5 && value!=0x66 && value!=0x99 && value!=6 && value!=4 && value!=5 && value!=0x35 &&
           value!=0x9f && value!=0x4b && value!=1 && value!=0x31 && value!=2 && value!=0x20 && value!=0x52 &&
           value!=0xd8 && value!=0xc7 && value!=0x60 && value!=3 && value!=0x0b && value!=0x5a)
            sim_fail(s,"Unsupported RP2350 serial flash command 0x%02x",value);
        return 255;
    }
    if (p->flash_command==5) return p->flash_status&254; /* immediate completion: WIP is clear */
    if (p->flash_command==0x35) return (p->flash_status>>8)&255;
    if (p->flash_command==0x9f) {const uint8_t id[3]={0xef,0x40,0x16};return id[(p->flash_index-2)%3];}
    if (p->flash_command==0x4b) return p->flash_index<=5 ? 255 : (uint8_t)(0x2350a2u>>(8*((p->flash_index-6)&3)));
    if (p->flash_command==1 && output && (p->flash_status&2)) {
        unsigned shift=8*(p->flash_index-2);
        if ((shift==0 && (value&0xfc)) || (shift==8 && (value&~2u))) {
            sim_fail(s,"RP2350 flash protection/status mode is unsupported");return 255;
        }
        if (shift<16) {uint32_t mask=shift ? 0xff00 : 0xfc;p->flash_status=(p->flash_status&~mask)|(((uint32_t)value<<shift)&mask);}
    }
    if (p->flash_command==0x31 && output && (p->flash_status&2) && p->flash_index==2) {
        if(value&~2u) {sim_fail(s,"RP2350 flash protection/status mode is unsupported");return 255;}
        p->flash_status=(p->flash_status&255)|((uint32_t)value<<8);
    }
    if (p->flash_command==3 || p->flash_command==0x0b || p->flash_command==2 || p->flash_command==0x20 || p->flash_command==0x52 || p->flash_command==0xd8 || p->flash_command==0x5a) {
        if (p->flash_index<=4) {p->flash_address=(p->flash_address<<8)|value;return 255;}
        if(p->flash_command==0x20 || p->flash_command==0x52 || p->flash_command==0xd8 || p->flash_command==0x5a) return 255;
        if (p->flash_command==0x0b && p->flash_index==5) return 255;
        uint32_t at=p->flash_command==2 ? (p->flash_address&~255u)|((p->flash_address+p->flash_index-5)&255) : p->flash_address++;
        if(at>=s->target->caps.flash_size) {sim_fail(s,"RP2350 serial flash access outside Pico 2 flash");return 255;}
        if(p->flash_command==2) {
            if(output && (p->flash_status&2)) {
                if(!p->flash_program_dirty) {
                    memcpy(p->flash_program,s->flash+(at&~255u),sizeof(p->flash_program));
                    p->flash_program_dirty=true;
                }
                p->flash_program[at&255]&=value;
            }
            return 255;
        }
        return s->flash[at];
    }
    return 255;
}
static void qmi_service(sim_t *s) {
    struct rp2350_state *p=s->rp2350;
    if((p->qmi[0]&0x41)==0x41 && p->qmi_tx_count && !p->qmi_auto_active) {
        p->qmi_auto_active=true;p->flash_index=0;
    }
    while((p->qmi[0]&1) && p->qmi_tx_count) {
        uint32_t value=p->qmi_tx[p->qmi_tx_head];
        if(!(value&0x100000) && p->qmi_count==4) break;
        p->qmi_tx_head=(p->qmi_tx_head+1)%4;p->qmi_tx_count--;
        bool output=!(value&0x30000) || (value&0x80000);
        uint16_t result=255;
        if((p->qmi[0]&4) || p->qmi_auto_active) result=flash_byte(s,(uint8_t)value,output);
        if(value&0x40000) {
            uint16_t high=((p->qmi[0]&4) || p->qmi_auto_active) ? flash_byte(s,(uint8_t)(value>>8),output) : 255;
            result|=high<<8;
        }
        if(!(value&0x100000)) p->qmi_rx[(p->qmi_head+p->qmi_count++)%4]=result;
        if(s->reason==SIM_FAULT) return;
    }
    if(p->qmi_auto_active && !p->qmi_tx_count) {flash_end(s);p->qmi_auto_active=false;}
}
static void qmi_write(sim_t *s,uint32_t off,uint32_t value,unsigned alias) {
    struct rp2350_state *p=s->rp2350;
    if (!off) {
        uint32_t before=p->qmi[0],next=atomic_value(before,value,alias)&0xffc000cdu;
        if(p->qmi_auto_active && !(next&1)) {flash_end(s);p->qmi_auto_active=false;}
        if((before&4) && !(next&4)) flash_end(s);
        else if(!(before&4) && (next&4)) p->flash_index=0;
        p->qmi[0]=next;
    } else if (off==4) {
        if(p->qmi_tx_count==4) return; /* writes to a full hardware FIFO are ignored */
        p->qmi_tx[(p->qmi_tx_head+p->qmi_tx_count++)%4]=value&0x1fffff;
    } else if (off>=12 && off<=0x50) {
        uint32_t next=atomic_value(p->qmi[off/4],value,alias);
        if(off>=0x34 && next!=0x04000000u+(((off-0x34)/4&3)*1024)) {
            sim_fail(s,"RP2350 ROM profile requires identity QMI address translations");return;
        }
        p->qmi[off/4]=next;
    }
    if(off!=4 || !(p->qmi[0]&0xc0)) qmi_service(s);
}

uint32_t sim_rp2350_bus_epoch(sim_t *s) { return s->rp2350->bus_epoch; }
bool sim_rp2350_sio_ns(sim_t *s, uint32_t address, bool peek) {
    if (address>=0xd0020000u && address<0xd0021000u) return true;
    if (peek) return false; /* debugger has its own Secure bus attribute */
    bool secure,privileged;
    sim_m33_bus_context(s,&secure,&privileged);
    return !secure || (s->active_core==1 && (s->rp2350->force_core_ns&2));
}
uint32_t sim_rp2350_gpio_mask(sim_t *s, uint32_t address, unsigned bank, bool peek) {
    return sim_rp2350_sio_ns(s,address,peek) ? s->rp2350->gpio_nsmask[bank] : UINT32_MAX;
}
void sim_rp2350_bus_policy(sim_t *s, uc_probe_mclass_bus_t *out) {
    memset(out,0,sizeof(*out));out->enabled=1;out->core=s->active_core;
    out->force=s->rp2350->force_core_ns;
    out->xip=s->rp2350->xip[0];
    memcpy(out->permission,s->rp2350->access,sizeof(out->permission));
}
bool sim_rp2350_bus_access(sim_t *s, uint32_t a, bool write, unsigned master, bool secure, bool privileged) {
    if(master==2 && ((a>=0xd0000000u && a<0xe0000000u) || a>=0xe0000000u)) return false;
    if(a>=0x14000000u && a<0x18000000u && (s->rp2350->xip[0]&(secure ? 0x10 : 0x20))) return false;
    if(a>=0x1c000000u && a<0x20000000u && (s->rp2350->xip[0]&(secure ? 0x40 : 0x80))) return false;
    return rp2350_bus_allowed(s->rp2350->access,a,write,secure,privileged,master,s->rp2350->force_core_ns);
}
static bool bus_error(sim_t *s, uint32_t a) {
    uc_err err=uc_probe_mclass_bus_fault(s->cpu,UC_PROBE_MCLASS_VERSION,a);
    sim_fail(s,"RP2350 bus fault outside a CPU MMIO callback at 0x%08x (%s)",a,uc_strerror(err));
    return true;
}
static bool gpio_mux_allowed(sim_t *s,unsigned pin,unsigned function) {
    if (!(s->rp2350->gpio_nsmask[0]&(1u<<pin))) return true;
    unsigned port=function==1 ? 36+((pin>>3)&1) :
        function==2 ? 40+(((pin>>3)^(pin>>2))&1) : function==3 ? 33+((pin>>1)&1) :
        function==4 ? 35 : function>=6 && function<=8 ? 19+function-6 : 64;
    return port==64 || (s->rp2350->access[port]&2);
}
static void filter_gpio_mux(sim_t *s) {
    bool changed=false;
    for(unsigned pin=0;pin<30;pin++) if(!gpio_mux_allowed(s,pin,s->ctrl[pin]&31)) {
        s->ctrl[pin]|=31;changed=true;
    }
    if(changed) sim_rp2350_gpio_resolve(s);
}
static uint32_t gpio_irq_mask(sim_t *s,unsigned group,bool ns_only) {
    uint32_t mask=0;
    for(unsigned pin=group*8;pin<30 && pin<group*8+8;pin++)
        if(!ns_only || (s->rp2350->gpio_nsmask[0]&(1u<<pin))) mask|=15u<<((pin&7)*4);
    return mask;
}
static bool gpio_register_allowed(sim_t *s,uint32_t a,uint32_t base,uint32_t off,bool peek) {
    if(!sim_rp2350_sio_ns(s,a,peek)) return true;
    unsigned bit,bank=0;
    if(base==IO_BASE && off<240) bit=off/8;
    else if(base==PAD_BASE && off>=4 && off<=120) {
        /* A2 QFN-60 erratum E3: pad security uses physical GPIO indices. */
        unsigned pin=(off-4)/4;
        bit=pin<8 ? pin+8 : pin<16 ? pin+9 : pin<19 ? pin+12 : pin<26 ? pin+14 : pin+18;
        bank=bit/32;bit%=32;
    } else if(base==0x40030000u && off<64) {bank=1;bit=24+off/8;}
    else if(base==0x40040000u && off>=4 && off<=24) {
        static const unsigned indices[6]={26,28,29,30,31,27};bank=1;bit=indices[off/4-1];
    } else return true;
    return !!(s->rp2350->gpio_nsmask[bank]&(1u<<bit));
}
static bool access_write(sim_t *s, uint32_t a, uint32_t value, unsigned alias) {
    struct rp2350_state *p=s->rp2350;uint32_t off=a&0xfff;
    bool secure, privileged;sim_m33_bus_context(s,&secure,&privileged);
    if (s->active_core==1 && (p->force_core_ns&2)) secure=false;
    if (!privileged || ((off!=12 && off!=16) && value>>16!=0xacce)) return bus_error(s,a);
    if (p->access_lock&(1u<<s->active_core)) return true;
    if (off>=0x14 && off<=0xe8) {
        uint32_t next=atomic_value(p->access[off/4],value&255,alias)&255;
        if (secure) p->access[off/4]=next;
        else if (p->access[off/4]&2) p->access[off/4]=(p->access[off/4]&~1u)|(next&1);
    } else if (secure) {
        if (off==0) p->access_lock|=value&15;
        else if (off==4) p->force_core_ns=atomic_value(p->force_core_ns,value&2,alias)&2;
        else if (off==8) { if (value&1) access_reset(p); }
        else if (off==12 || off==16) p->gpio_nsmask[(off-12)/4]=atomic_value(p->gpio_nsmask[(off-12)/4],value,alias);
        else return false;
    }
    p->bus_epoch++;filter_gpio_mux(s);return true;
}

static uint32_t override(uint32_t value, uint32_t mode) {
    return mode == 1 ? !value : mode == 2 ? 0 : mode == 3 ? 1 : value;
}

/* The Pico 2 flash keeps CS and its data lines high when undriven. Bootsel
 * sampling uses these six QSPI inputs before the QMI takes ownership. */
static uint32_t qspi_sample(sim_t *s) {
    struct rp2350_state *p=s->rp2350;
    uint32_t result=0;
    for (unsigned pin=0;pin<6;pin++) {
        static const unsigned pad_index[6]={1,6,2,3,4,5};
        uint32_t pad=p->pads_qspi[pad_index[pin]],ctrl=p->io_qspi[pin+2],bit=1u<<(26+pin);
        uint32_t enable=(ctrl&31)==5 && (p->gpio_hi_oe&bit);
        enable=override(!!enable,(ctrl>>14)&3) && !(pad&0x180);
        uint32_t input=enable ? override(!!(p->gpio_hi_out&bit),(ctrl>>12)&3) :
                               (pad&8) ? 1 : (pad&4) ? 0 : pin!=0;
        input=(pad&0x140)==0x40 ? input : 0;
        if (override(input,(ctrl>>16)&3)) result|=bit;
    }
    return result;
}
static uint32_t qspi_status(sim_t *s,unsigned index) {
    if(index<2) return 0; /* USB pins have no attached PHY in this profile. */
    struct rp2350_state *p=s->rp2350;unsigned pin=index-2;
    uint32_t ctrl=p->io_qspi[index],bit=1u<<(26+pin),function=ctrl&31;
    uint32_t out=function==5 ? !!(p->gpio_hi_out&bit) : function==0 && pin==1 ? !(p->qmi[0]&4) : 0;
    uint32_t oe=function==5 ? !!(p->gpio_hi_oe&bit) : function==0 && pin<2;
    out=override(out,(ctrl>>12)&3);oe=override(oe,(ctrl>>14)&3);
    return (out<<9)|(oe<<13)|((!!(qspi_sample(s)&bit))<<17);
}

static uint32_t gpio_io_oe(sim_t *s, unsigned pin) {
    uint32_t control = s->ctrl[pin];
    uint32_t enable = (control & 31) == 5 ? (s->oe >> pin) & 1 : (control & 31) == 4;
    unsigned func = control & 31;
    if (func >= 6 && func <= 8) {
        pio_t *pio = &s->pio[func - 6];
        enable = pin >= pio->gpio_base && ((pio->oe >> (pin - pio->gpio_base)) & 1);
    }
    return override(enable, (control >> 14) & 3);
}

static uint32_t gpio_oe(sim_t *s, unsigned pin) {
    return gpio_io_oe(s, pin) && !(s->pads[pin] & 0x180);
}

static uint32_t gpio_out(sim_t *s, unsigned pin) {
    uint32_t peripheral = (s->ctrl[pin] & 31) == 5 ? (s->out >> pin) & 1 :
                          (s->ctrl[pin] & 31) == 4 ? sim_rp2350_pwm_pin(s, pin) : 0;
    unsigned func = s->ctrl[pin] & 31;
    if (func >= 6 && func <= 8) {
        pio_t *pio = &s->pio[func - 6];
        peripheral = pin >= pio->gpio_base ? (pio->out >> (pin - pio->gpio_base)) & 1 : 0;
    }
    return override(peripheral, (s->ctrl[pin] >> 12) & 3);
}

static uint32_t gpio_pad_input(sim_t *s, unsigned pin) {
    return (s->pads[pin] & 0x140) == 0x40 ? (s->input >> pin) & 1 : 0;
}

void sim_rp2350_gpio_resolve(sim_t *s) {
    uint32_t in = 0, floating = 0, conflict = 0;
    unsigned low[30] = {0}, high[30] = {0}, down[30] = {0}, up[30] = {0};
    for (unsigned p = 0; p < 30; p++) {
        unsigned net = s->net[p], ext = s->drive[p];
        if (gpio_oe(s, p)) {
            unsigned value = gpio_out(s, p);
            low[net] |= !value; high[net] |= value;
        }
        low[net] |= ext == SIM_LOW || ext == SIM_CONFLICT;
        high[net] |= ext == SIM_HIGH || ext == SIM_CONFLICT;
        down[net] |= !!(s->pads[p] & 4) || ext == SIM_PULL_LOW;
        up[net] |= !!(s->pads[p] & 8) || ext == SIM_PULL_HIGH;
    }
    for (unsigned p = 0; p < 30; p++) {
        uint32_t bit = 1u << p;
        unsigned net = s->net[p], state;
        if (low[net] && high[net]) state = SIM_CONFLICT;
        else if (low[net]) state = SIM_LOW;
        else if (high[net]) state = SIM_HIGH;
        else state = down[net] && up[net] ? SIM_CONFLICT : down[net] ? SIM_LOW :
                     up[net] ? SIM_HIGH : SIM_FLOATING;
        unsigned previous = s->conflict & bit ? SIM_CONFLICT : s->floating & bit ?
                            SIM_FLOATING : s->input & bit ? SIM_HIGH : SIM_LOW;
        if (state == SIM_HIGH) in |= bit;
        if (state == SIM_FLOATING) floating |= bit;
        if (state == SIM_CONFLICT) conflict |= bit;
        if (previous != state) {
            sim_emit(s, SIM_EVENT_GPIO, p, state);
        }
    }
    s->input = in; s->floating = floating; s->conflict = conflict;
    uint32_t irq_input = 0;
    for (unsigned pin = 0; pin < 30; pin++) {
        uint32_t value = override(gpio_pad_input(s, pin), (s->ctrl[pin] >> 28) & 3);
        irq_input |= value << pin;
        if (!(s->rp2350->resets & (1u << 6)) &&
            value != ((s->rp2350->gpio_irq_input >> pin) & 1))
            s->gpio_edges[pin / 8] |= (value ? 8u : 4u) << ((pin % 8) * 4);
    }
    s->rp2350->gpio_irq_input = irq_input;
}

uint32_t sim_rp2350_gpio_sample(sim_t *s) {
    uint32_t value = 0;
    for (unsigned p = 0; p < 30; p++) {
        unsigned input = gpio_pad_input(s, p);
        value |= override(input, (s->ctrl[p] >> 16) & 3) << p;
    }
    return value;
}

uint32_t sim_rp2350_pio_sample(sim_t *s,unsigned block) {
    uint32_t pins=sim_rp2350_gpio_sample(s);
    return s->rp2350->access[19+block]&2 ? pins&s->rp2350->gpio_nsmask[0] : pins;
}

static uint32_t gpio_raw(sim_t *s, unsigned group) {
    if (group >= 4) return 0;
    uint32_t value = s->gpio_edges[group];
    for (unsigned p = group * 8; p < 30 && p < group * 8 + 8; p++) {
        value |= (s->rp2350->gpio_irq_input & (1u << p) ? 2u : 1u) << ((p % 8) * 4);
    }
    return value;
}

static uint32_t uart_raw(uart_t *u) {
    if (!(u->cr & 1)) return 0;
    return ((u->cr & 0x100) && u->tx_irq ? 0x20 : 0) |
           ((u->cr & 0x200) && u->count ? 0x10 : 0);
}

/* Divide elapsed*rate/denominator without overflowing for long virtual runs. */
static uint64_t scale(uint64_t elapsed, uint64_t rate, uint64_t denominator) {
    return elapsed / denominator * rate + elapsed % denominator * rate / denominator;
}

/* The M33 SysTick external reference is the PROC0 generator, independent of
 * both timer generators. Preserve its phase across instruction budget stops. */
uint64_t sim_rp2350_proc_ticks(sim_t *s, unsigned core, uint64_t before) {
    struct rp2350_state *p = s->rp2350;
    if (!(p->tick_ctrl[core] & 1) || !p->tick_cycles[core]) return 0;
    uint64_t epoch = p->tick_epoch[core];
    if (before < epoch) before = epoch;
    uint64_t denominator = (uint64_t)p->tick_cycles[core] * 1000000000u;
    return scale(s->now - epoch, TICK_HZ, denominator) - scale(before - epoch, TICK_HZ, denominator);
}

uint64_t sim_rp2350_proc_deadline(sim_t *s, unsigned core, uint64_t ticks) {
    struct rp2350_state *p = s->rp2350;
    if (!(p->tick_ctrl[core] & 1) || !p->tick_cycles[core]) return UINT64_MAX;
    if (!ticks) return s->now;
    uint64_t denominator = (uint64_t)p->tick_cycles[core] * 1000000000u;
    uint64_t current = scale(s->now - p->tick_epoch[core], TICK_HZ, denominator);
    if (ticks > UINT64_MAX - current) return UINT64_MAX;
    uint64_t desired = current + ticks;
    if (desired / TICK_HZ > UINT64_MAX / denominator) return UINT64_MAX;
    uint64_t whole = desired / TICK_HZ * denominator;
    uint64_t fraction = (desired % TICK_HZ * denominator + TICK_HZ - 1) / TICK_HZ;
    if (fraction > UINT64_MAX - whole || whole + fraction > UINT64_MAX - p->tick_epoch[core]) return UINT64_MAX;
    return p->tick_epoch[core] + whole + fraction;
}

static bool timer_running(sim_t *s, unsigned index) {
    struct rp2350_state *p = s->rp2350;
    rp2350_timer_t *t = &p->timer[index];
    return !t->pause && !(p->resets & (1u << (23 + index))) &&
        (t->source || ((p->tick_ctrl[2 + index] & 1) && p->tick_cycles[2 + index]));
}

static uint64_t timer_value(sim_t *s, unsigned index) {
    rp2350_timer_t *t = &s->rp2350->timer[index];
    if (!timer_running(s, index)) return t->value;
    uint64_t denominator = t->source ? 1000000000u : (uint64_t)s->rp2350->tick_cycles[2 + index] * 1000000000u;
    return t->value + scale(s->now - t->epoch, t->source ? s->hz : TICK_HZ, denominator);
}

static void timer_freeze(sim_t *s, unsigned index) {
    rp2350_timer_t *t = &s->rp2350->timer[index];
    t->value = timer_value(s, index); t->epoch = s->now;
}

static uint64_t timer_deadline(sim_t *s, unsigned index, uint64_t wanted) {
    rp2350_timer_t *t = &s->rp2350->timer[index];
    if (!timer_running(s, index)) return UINT64_MAX;
    if (wanted <= timer_value(s, index)) return s->now;
    uint64_t ticks = wanted - t->value;
    uint64_t rate = t->source ? s->hz : TICK_HZ;
    uint64_t denominator = t->source ? 1000000000u : (uint64_t)s->rp2350->tick_cycles[2 + index] * 1000000000u;
    if (ticks / rate > UINT64_MAX / denominator) return UINT64_MAX;
    uint64_t whole = ticks / rate * denominator;
    uint64_t fraction = (ticks % rate * denominator + rate - 1) / rate;
    if (fraction > UINT64_MAX - whole) return UINT64_MAX;
    uint64_t delta = whole + fraction;
    if (delta > UINT64_MAX - t->epoch) return UINT64_MAX;
    return t->epoch + delta;
}

static int held_bit(uint32_t base) {
    if (base == 0x50000000u) return 2;
    if (base >= 0x50200000u && base <= 0x50400000u && !(base & 0xfffff)) return 11 + (base - 0x50200000u) / 0x100000;
    if (base == ADC_BASE) return 0;
    if (base == PWM_BASE) return 16;
    if (base == IO_BASE) return 6;
    if (base == PAD_BASE) return 9;
    if (base == I2C0_BASE || base == I2C0_BASE + 0x8000) return 4 + (base != I2C0_BASE);
    if (base == SPI0_BASE || base == SPI0_BASE + 0x8000) return 18 + (base != SPI0_BASE);
    if (base == UART0_BASE || base == UART0_BASE + 0x8000) return 26 + (base != UART0_BASE);
    if (base == TIMER0_BASE || base == TIMER0_BASE + 0x8000) return 23 + (base != TIMER0_BASE);
    return -1;
}

static void reset_pins(sim_t *s, bool pads) {
    for (unsigned pin = 0; pin < 30; pin++) {
        if (pads) s->pads[pin] = 0x116;
        else s->ctrl[pin] = 31;
    }
    if (!pads) {
        memset(s->gpio_edges, 0, sizeof(s->gpio_edges));
        memset(s->gpio_inte, 0, sizeof(s->gpio_inte));
        memset(s->gpio_intf, 0, sizeof(s->gpio_intf));
    }
}

static void apply_reset(sim_t *s, uint32_t newly) {
    if (newly & 4) sim_dma_reset(s);
    for (unsigned i = 0; i < 3; i++) if (newly & (1u << (11 + i))) sim_pio_reset_block(s, i);
    if (newly & 1) sim_rp2350_adc_reset(s, false);
    if (newly & (1u << 16)) sim_rp2350_pwm_reset(s);
    if (newly & (1u << 6)) reset_pins(s, false);
    if (newly & (1u << 9)) reset_pins(s, true);
    for (unsigned i = 0; i < 2; i++) {
        if (newly & (1u << (18 + i))) memset(&s->spi[i], 0, sizeof(spi_t));
        if (newly & (1u << (4 + i))) {
            memset(&s->i2c[i], 0, sizeof(i2c_t));
            s->i2c[i].con = 0x65; s->i2c[i].tar = 0x55;
            s->i2c[i].mask = 0x8ff;
            s->i2c[i].timings[0] = 0x28; s->i2c[i].timings[1] = 0x2f;
            s->i2c[i].timings[2] = 6; s->i2c[i].timings[3] = 13;
            s->i2c[i].sda_hold = 1; s->i2c[i].fs_spklen = 7;
        }
        if (newly & (1u << (26 + i))) {
            memset(&s->uart[i], 0, sizeof(s->uart[i]));
            s->uart[i].cr = 0x300; s->rp2350->uart_ifls[i] = 0x12;
        }
        if (newly & (1u << (23 + i))) {
            memset(&s->rp2350->timer[i], 0, sizeof(rp2350_timer_t));
            s->rp2350->timer[i].dbg_pause = 6;
            s->rp2350->timer[i].epoch = s->now;
        }
    }
    sim_rp2350_gpio_resolve(s);
    if (newly & (1u << 6)) memset(s->gpio_edges, 0, sizeof(s->gpio_edges));
}

int sim_rp2350_reset(sim_t *s) {
    if (!s->rp2350) s->rp2350 = calloc(1, sizeof(*s->rp2350));
    if (!s->rp2350) return sim_fail(s, "Cannot allocate RP2350 peripheral state");
    if (sim_rp2350_pwm_reset(s) < 0) return -1;
    if (sim_rp2350_adc_reset(s, true) < 0) return -1;
    memset(s->adc_input, 0, sizeof(s->adc_input));
    memset(s->rp2350, 0, sizeof(*s->rp2350));
    s->rp2350->access_lock=4;access_reset(s->rp2350);
    s->rp2350->sha_ctrl=0x1206;s->rp2350->trng_state=0x2350a2;s->rp2350->rosc_state=0x31415926;
    s->rp2350->trng[0]=15;s->rp2350->trng[12]=65535;
    s->rp2350->qmi[0]=0x1800000;s->rp2350->xip[0]=0x83;
    for (unsigned cs=0;cs<2;cs++) {
        unsigned i=3+cs*5;s->rp2350->qmi[i]=0x40000004;
        s->rp2350->qmi[i+1]=s->rp2350->qmi[i+3]=0x1000;
        s->rp2350->qmi[i+2]=0xa003;s->rp2350->qmi[i+4]=0xa002;
    }
    for (unsigned i=0;i<8;i++) s->rp2350->qmi[13+i]=0x04000000u+((i&3)*1024);
    for (unsigned i=0;i<8;i++) s->rp2350->io_qspi[i]=31;
    for (unsigned i=1;i<7;i++) s->rp2350->pads_qspi[i]=0x15a;
    for (unsigned i=0;i<18;i++) s->rp2350->unbonded_pads[i]=0x156;
    sim_pio_reset(s); sim_dma_reset(s); sim_multicore_reset(s);
    s->out = s->oe = s->input = s->floating = s->conflict = 0;
    for (unsigned p = 0; p < 30; p++) { s->net[p] = p; s->drive[p] = SIM_FLOATING; }
    for (unsigned i = 0; i < 10; i++) s->rp2350->clock_div[i] = 0x10000;
    s->rp2350->clock_ctrl[5] = 0x41;
    s->rp2350->xosc_ctrl = s->sdk_mode || s->rom_mode ? 0 : 0xd1eaa0; /* direct-load preset; hardware startup resets to zero */
    s->rp2350->usb_sie_ctrl = 0x8000;
    s->rp2350->aon.wd_ctrl = 0x07000000;
    s->rp2350->aon.pow_freq[0] = 32; s->rp2350->aon.pow_freq[1] = 0xc49c;
    s->rp2350->aon.pow_freq[2] = 12000;
    s->rp2350->aon.pow_epoch = s->now;
    s->rp2350->clock_ctrl[9] = s->sdk_mode || s->rom_mode ? 0 : 0x800;
    sim_rp2350_adc_clock(s, !s->sdk_mode && !s->rom_mode);
    for (unsigned i = 0; i < 2; i++) {
        s->rp2350->pll[i][0] = 1; s->rp2350->pll[i][1] = 0x2d; s->rp2350->pll[i][3] = 0x77000;
    }
    /* Direct load starts with peripherals released, not a power-on reset. */
    apply_reset(s, 1 | (3u << 4) | (1u << 6) | (1u << 9) | (1u << 16) | (3u << 18) | (3u << 23) | (3u << 26));
    return 0;
}

void sim_rp2350_close(sim_t *s) { sim_rp2350_pwm_close(s); sim_rp2350_adc_close(s); free(s->rp2350); s->rp2350 = NULL; }

static uint32_t watchdog_remaining(sim_t *s) {
    struct rp2350_state *p = s->rp2350;
    rp2350_aon_t *a = &p->aon;
    if (!(a->wd_ctrl & 0x40000000) || !(p->tick_ctrl[4] & 1) || !p->tick_cycles[4]) return a->wd_counter;
    uint64_t ticks = scale(s->now - a->wd_epoch, TICK_HZ, (uint64_t)p->tick_cycles[4] * 1000000000u);
    return ticks >= a->wd_counter ? 0 : a->wd_counter - (uint32_t)ticks;
}
static void watchdog_freeze(sim_t *s) {
    s->rp2350->aon.wd_counter = watchdog_remaining(s); s->rp2350->aon.wd_epoch = s->now;
}
static uint64_t powman_time(sim_t *s) {
    rp2350_aon_t *a = &s->rp2350->aon;
    return a->pow_time + (a->pow_timer & 2 ? (s->now - a->pow_epoch) / 1000000u : 0);
}
static uint32_t powman_raw(sim_t *s) { return s->rp2350->aon.pow_timer & 64 ? 2 : 0; }

/* This restarts the documented ELF entry shortcut, never a real ROM path.
 * AON time/scratch, SRAM, external inputs, wiring and global trace time survive.
 * Called only between backend instructions, never inside an MMIO callback. */
static int watchdog_restart(sim_t *s) {
    rp2350_aon_t aon = s->rp2350->aon;
    if (aon.scratch[4] == 0xb007c0d3) return sim_fail(s, "RP2350 watchdog PC/SP reboot requires a later ROM boot profile");
    uint32_t inputs[5], drive[30], net[30];
    memcpy(inputs, s->adc_input, sizeof(inputs)); memcpy(drive, s->drive, sizeof(drive)); memcpy(net, s->net, sizeof(net));
    uint8_t *retained = malloc(s->target->caps.ram_size);
    if (!retained) return sim_fail(s, "Cannot allocate RP2350 watchdog SRAM retention");
    uc_err error = uc_mem_read(s->cpu, RAM_BASE, retained, s->target->caps.ram_size);
    if (error) { free(retained); return sim_fail(s, "Cannot retain RP2350 SRAM during watchdog reset"); }
    sim_m33_close(s);
    if (sim_rp2350_reset(s)) { free(retained); return -1; }
    aon.restart = false; aon.wd_ctrl = 0x07000000; aon.wd_counter = 0; aon.wd_epoch = s->now;
    s->rp2350->aon = aon;
    memcpy(s->drive, drive, sizeof(drive)); memcpy(s->net, net, sizeof(net));
    for (unsigned i = 0; i < 5; i++) { s->adc_input[i] = inputs[i]; sim_rp2350_adc_input(s, i, inputs[i]); }
    s->request_pending = 0; sim_rp2350_gpio_resolve(s);
    int result = sim_m33_open(s);
    if (!result && uc_mem_write(s->cpu, RAM_BASE, retained, s->target->caps.ram_size))
        result = sim_fail(s, "Cannot restore RP2350 watchdog SRAM retention");
    free(retained); return result;
}

static bool powman_write(sim_t *s, uint32_t off, uint32_t value, unsigned alias) {
    rp2350_aon_t *a = &s->rp2350->aon;
    if ((value >> 16) != 0x5afe) { a->pow_badpasswd = 1; return true; }
    value &= 65535;
    if (!off) { a->pow_badpasswd &= ~value; return true; }
    if (off==0x2c) { s->rp2350->chip_reset&=~(value&0x11u);return true; }
    if (off==0xa8) {s->rp2350->pow_bootdis|=value&3;return true;}
    if (off>=0x8c && off<=0x98) {s->rp2350->pwrup[(off-0x8c)/4]=atomic_value(s->rp2350->pwrup[(off-0x8c)/4],value,alias);return true;}
    if (off>=0xd0 && off<=0xdc) { s->rp2350->boot_vector[(off-0xd0)/4]=atomic_value(s->rp2350->boot_vector[(off-0xd0)/4],value,alias);return true; }
    if (off == 0x30 || off == 0x38) {
        if (value) sim_fail(s, "RP2350 POWMAN power-domain/reset sequencing is outside the running-time profile");
        return true;
    }
    if (off >= 0x50 && off <= 0x5c) {
        unsigned i = (off - 0x50) / 4;
        uint32_t v = atomic_value(a->pow_freq[i], value, alias);
        if ((i == 0 && v != 32) || (i == 1 && v != 0xc49b && v != 0xc49c) ||
            (i == 2 && v != 12000) || (i == 3 && v))
            sim_fail(s, "RP2350 POWMAN supports nominal 32768 Hz LPOSC / 12 MHz XOSC calibration only");
        else a->pow_freq[i] = v;
        return true;
    }
    if ((off >= 0x60 && off <= 0x6c) || (off >= 0x78 && off <= 0x84)) {
        bool alarm = off >= 0x78;
        if (a->pow_timer & (alarm ? 16 : 2)) {
            sim_fail(s, "RP2350 POWMAN stop timer/disable alarm before programming its time"); return true;
        }
        unsigned shift = (3 - (off - (alarm ? 0x78 : 0x60)) / 4) * 16;
        uint64_t *dest = alarm ? &a->pow_alarm : &a->pow_time;
        uint32_t previous = (uint32_t)(*dest >> shift) & 65535;
        *dest = (*dest & ~(UINT64_C(65535) << shift)) | (uint64_t)(atomic_value(previous, value, alias) & 65535) << shift;
        if (!alarm) a->pow_epoch = s->now;
        return true;
    }
    if (off == 0x88) {
        uint32_t v = atomic_value(a->pow_timer, value, alias);
        if (v & ~0x376u || (v & 0x300) == 0x300) {
            sim_fail(s, "RP2350 POWMAN external GPIO clocks, Non-secure writes and other timer modes are unsupported"); return true;
        }
        if ((v & 0x200) && (s->rp2350->xosc_ctrl >> 12) != 0xfab) {
            sim_fail(s, "RP2350 POWMAN XOSC timer source requires enabled XOSC"); return true;
        }
        if (((a->pow_timer ^ v) & 2) || (v & 0x304)) {
            a->pow_time = powman_time(s); a->pow_epoch = s->now;
            if (v & 4) a->pow_time = 0;
        }
        if (v & 0x300) a->pow_source = !!(v & 0x200);
        a->pow_timer = (v & 0x32) | (a->pow_timer & 64 & ~value); return true;
    }
    if (off == 0xe4 || off == 0xe8) {
        uint32_t *dest = off == 0xe4 ? &a->pow_inte : &a->pow_intf;
        uint32_t v = atomic_value(*dest, value, alias);
        if (v & ~2u) sim_fail(s, "RP2350 POWMAN only the running-time timer IRQ is supported");
        else *dest = v;
        return true;
    }
    if (off == 0xe0 || off == 0xec || off == 0x70 || off == 0x74) return true;
    return false;
}

uint32_t sim_rp2350_read(sim_t *s, uint32_t a, bool peek, bool *available) {
    if (a >= 0xe000e000u && a < 0xe000f000u) return sim_m33_read(s, a, peek, available);
    if (a >= 0xe002e000u && a < 0xe002f000u) return sim_m33_read(s, a, peek, available);
    struct rp2350_state *p = s->rp2350;
    uint32_t base = a & ~0x7fffu, off = a & 0xfffu;
    *available = true;
    if(base==0x400e8000u && off==0x1c) {
        uint32_t value=p->rosc_state;
        if(!peek) {value^=value<<13;value^=value>>17;value^=value<<5;p->rosc_state=value;}
        return value&1;
    }
    if(!gpio_register_allowed(s,a,base,off,peek)) return 0;
    if (base==PAD_BASE && off>=0x7c && off<=0xc0) return p->unbonded_pads[(off-0x7c)/4];
    if (base==0x400d0000u) {
        if(!peek) qmi_service(s);
        if (!off) return p->qmi[0]|(p->qmi_tx_count ? 0 : 0x800u)|(p->qmi_tx_count<<12)|
            (p->qmi_tx_count==4 ? 0x400 : 0)|(p->qmi_tx_count && (p->qmi[0]&1) ? 2 : 0)|
            (p->qmi_count<<18)|(p->qmi_count==4 ? 0x20000 : 0)|(p->qmi_count ? 0 : 0x10000);
        if (off==4) return 0;
        if (off==8) {if (!p->qmi_count) return 0;uint32_t value=p->qmi_rx[p->qmi_head];if(!peek){p->qmi_head=(p->qmi_head+1)%4;p->qmi_count--;}return value;}
        if (off>=12 && off<=0x50) return p->qmi[off/4];
    }
    if (base==0x400c8000u) {
        if (off==8) return 2;
        if (off<32) return p->xip[off/4];
    }
    if (base==0x40030000u && off<64) return off&4 ? p->io_qspi[off/8] : qspi_status(s,off/8);
    if (base==0x40040000u && off<=24) return p->pads_qspi[off/4];
    if (base==0x40120000u) {
        if (off<0x100) return p->otp_lock[off/4];
        if (off==0x128) return 1;
        if (off==0x134) return 0x0fff0000;
        if (off==0x160) return p->otp_bootdis;
        if (off>=0x100 && off<=0x170) return 0; /* unprovisioned read-only OTP profile */
    }
    if (a>=0x40130000u && a<0x40140000u) return 0; /* blank OTP rows, including guarded/ECC views */
    if (base==0x400f8000u) {
        if (!off) return p->sha_ctrl;
        if (off==4) return 0;
        if (off>=8 && off<=0x24) return p->sha_sum[(off-8)/4];
    }
    if (base==0x400f0000u && off>=0x100 && off<=0x1fc) return p->trng[(off-0x100)/4];
    if (base==0x40010000u && (off==0xac || off==0xb0)) return p->clock_enable[(off-0xac)/4];
    if (s->rom_mode && base == 0x400e0000u && off < 0x400) return p->bootram[off/4];
    if (base==0x40060000u) {
        if (off==0) return p->access_lock;
        if (off==4) return p->force_core_ns;
        if (off==8) return 0;
        if (off==12 || off==16) return p->gpio_nsmask[(off-12)/4];
        if (off>=0x14 && off<=0xe8) return p->access[off/4];
    }
    if (base == 0x50000000u) return sim_dma_read(s, a, available);
    if (base >= 0x50200000u && base <= 0x50400000u) return sim_pio_read(s, a, peek, available);
    if (base == ADC_BASE) return sim_rp2350_adc_read(s, off, peek, available);
    if (base == WATCHDOG_BASE) {
        if (!off) return p->aon.wd_ctrl | watchdog_remaining(s);
        if (off == 4) return 0;
        if (off == 8) return p->aon.wd_reason;
        if (off >= 12 && off <= 40) return p->aon.scratch[(off - 12) / 4];
    }
    if (base == PSM_BASE) {
        if (!off || off == 4 || off == 12) return sim_multicore_read(s, a, peek, available);
        if (off == 8) return p->psm_wdsel;
    }
    if (base == POWMAN_BASE) {
        rp2350_aon_t *t = &p->aon;
        if (!off) return t->pow_badpasswd;
        if (off==0x2c) return p->chip_reset;
        if (off==0xa8) return p->pow_bootdis;
        if (off>=0x8c && off<=0x98) return p->pwrup[(off-0x8c)/4];
        if (off>=0xd0 && off<=0xdc) return p->boot_vector[(off-0xd0)/4];
        if (off == 0x30 || off == 0x38) return 0;
        if (off >= 0x50 && off <= 0x5c) return t->pow_freq[(off - 0x50) / 4];
        if (off >= 0x60 && off <= 0x6c) return 0;
        if (off == 0x70) return (uint32_t)(powman_time(s) >> 32);
        if (off == 0x74) return (uint32_t)powman_time(s);
        if (off >= 0x78 && off <= 0x84) return (uint32_t)(t->pow_alarm >> ((3 - (off - 0x78) / 4) * 16)) & 65535;
        if (off == 0x88) return t->pow_timer | (t->pow_timer & 2 ? 1u << (t->pow_source ? 16 : 17) : 0);
        if (off == 0xe0) return powman_raw(s);
        if (off == 0xe4) return t->pow_inte;
        if (off == 0xe8) return t->pow_intf;
        if (off == 0xec) return (powman_raw(s) & t->pow_inte) | t->pow_intf;
    }
    if (base == PWM_BASE) return sim_rp2350_pwm_read(s, off, available);
    if (base == SPI0_BASE || base == SPI0_BASE + 0x8000)
        return sim_spi_read(s, base != SPI0_BASE, off, peek, available);
    if (base == I2C0_BASE || base == I2C0_BASE + 0x8000) {
        if (p->resets & (1u << (4 + (base != I2C0_BASE)))) return 0;
        return sim_i2c_read(s, base != I2C0_BASE, off, peek, available);
    }
    if ((s->sdk_mode || s->rom_mode) && base == 0x400e0000u) {
        if (off==0x800 || off==0x804) return p->write_once[(off-0x800)/4];
        if (off == 0x808) return ~p->bootlocks & 255u;
        if (off >= 0x80c && off <= 0x828) {
            uint32_t bit = 1u << ((off - 0x80c) / 4);
            if (peek) return (p->bootlocks & bit) ? 0 : bit;
            if (p->bootlocks & bit) return 0;
            p->bootlocks |= bit; return bit;
        }
    }
    if ((s->sdk_mode || s->rom_mode) && base == 0x50110000u && off == 0x4c) return p->usb_sie_ctrl;
    if ((s->sdk_mode || s->rom_mode) && base == 0x40000000u) {
        if (off == 4) return 2; /* ASIC, not FPGA */
    }
    if ((s->sdk_mode || s->rom_mode) && base == 0x40010000u && off == 0x88) return 0;
    if ((a >= 0xd0000000u && a < 0xd0001000u) || (a >= 0xd0020000u && a < 0xd0021000u)) {
        uint32_t mask=sim_rp2350_gpio_mask(s,a,0,peek),high=sim_rp2350_gpio_mask(s,a,1,peek);
        switch (a & 0xfffu) {
        case 0: return s->active_core;
        case 4: return sim_rp2350_gpio_sample(s)&mask;
        case 8: return qspi_sample(s)&high;
        case 0x10: return s->out&mask;
        case 0x14: return p->gpio_hi_out&high;
        case 0x30: return s->oe&mask;
        case 0x34: return p->gpio_hi_oe&high;
        default: return sim_multicore_read(s, a, peek, available);
        }
    } else if (base == IO_BASE) {
        if (off < 240) {
            unsigned pin = off / 8;
            if (off & 4) return s->ctrl[pin];
            uint32_t sampled = gpio_pad_input(s, pin);
            uint32_t irq = (p->gpio_irq_input >> pin) & 1;
            return (gpio_out(s, pin) << 9) | (gpio_io_oe(s, pin) << 13) | (sampled << 17) | (irq << 26);
        }
        if (off >= 0x230 && off < 0x2d8) {
            bool ns=sim_rp2350_sio_ns(s,a,peek);
            if (off < 0x248) {unsigned group=(off-0x230)/4;return gpio_raw(s,group)&gpio_irq_mask(s,group,ns);}
            unsigned core = (off - 0x248) / 0x48;
            unsigned kind = ((off - 0x248) % 0x48) / 24;
            unsigned group = ((off - 0x248) % 24) / 4;
            if (group >= 4) return 0;
            uint32_t mask=gpio_irq_mask(s,group,ns);
            if (kind == 0) return s->gpio_inte[core][group]&mask;
            if (kind == 1) return s->gpio_intf[core][group]&mask;
            return ((gpio_raw(s, group) & s->gpio_inte[core][group]) | s->gpio_intf[core][group])&mask;
        }
    } else if (base == PAD_BASE) {
        if (!off) return p->voltage;
        if (off >= 4 && off <= 120) return s->pads[(off - 4) / 4];
    } else if (base == UART0_BASE || base == UART0_BASE + 0x8000) {
        unsigned index = base != UART0_BASE;
        uart_t *u = &s->uart[index];
        switch (off) {
        case 0: {
            uint32_t value = u->count ? u->rx[u->head] : 0;
            if (!peek && u->count) { u->head = (u->head + 1) % 256; u->count--; }
            return value;
        }
        case 4: return 0;
        case 0x18: return 0x80 | (u->count ? 0 : 0x10) | (u->count == 256 ? 0x40 : 0);
        case 0x20: return 0;
        case 0x24: return u->ibrd;
        case 0x28: return u->fbrd;
        case 0x2c: return u->lcr;
        case 0x30: return u->cr;
        case 0x34: return p->uart_ifls[index];
        case 0x38: return u->imsc;
        case 0x3c: return uart_raw(u);
        case 0x40: return uart_raw(u) & u->imsc;
        case 0x44: return 0;
        case 0x48: return u->dmacr;
        default: break;
        }
    } else if (base == TIMER0_BASE || base == TIMER0_BASE + 0x8000) {
        unsigned index = base != TIMER0_BASE;
        rp2350_timer_t *t = &p->timer[index];
        uint64_t now = timer_value(s, index);
        switch (off) {
        case 0x08: return peek ? (uint32_t)(now >> 32) : t->latch;
        case 0x0c: if (!peek) t->latch = (uint32_t)(now >> 32); return (uint32_t)now;
        case 0x10: case 0x14: case 0x18: case 0x1c: return t->alarm[(off - 0x10) / 4];
        case 0x20: return t->armed;
        case 0x24: return (uint32_t)(now >> 32);
        case 0x28: return (uint32_t)now;
        case 0x2c: return t->dbg_pause;
        case 0x30: return t->pause;
        case 0x34: return t->locked;
        case 0x38: return t->source;
        case 0x3c: return t->intr;
        case 0x40: return t->inte;
        case 0x44: return t->intf;
        case 0x48: return (t->intr & t->inte) | t->intf;
        default: break;
        }
    } else if (base == TICKS_BASE && off < 0x48) {
        unsigned index = off / 12;
        if (!(off % 12)) return p->tick_ctrl[index] | (p->tick_ctrl[index] & 1 ? 2 : 0);
        if (off % 12 == 4) return p->tick_cycles[index];
        uint32_t cycles = p->tick_cycles[index];
        return (p->tick_ctrl[index] & 1) && cycles ? cycles - (uint32_t)scale(s->now - p->tick_epoch[index], TICK_HZ, 1000000000u) % cycles : 0;
    } else if (base == 0x40020000u) {
        if (!off) return p->resets;
        if (off == 4) return p->wdsel;
        if (off == 8) return RESET_MASK & ~p->resets;
    } else if (base == 0x40010000u && off <= 0x74u) {
        unsigned index = off / 12;
        if (!(off % 12)) {
            uint32_t value = p->clock_ctrl[index];
            if (index == 6 && (value & 0xc00) == 0x800) value |= 1u << 28;
            return value;
        }
        if (off % 12 == 4) return p->clock_div[index];
        return 1u << (p->clock_ctrl[index] & (index == 4 ? 3 : index == 5 ? 1 : 0));
    } else if (base == 0x40048000u) {
        if (!off) return p->xosc_ctrl;
        if (off == 4) return (p->xosc_ctrl >> 12 == 0xfab ? 0x80001000u : 0) |
                             (p->xosc_ctrl & 3) | (p->xosc_badwrite ? 1u << 24 : 0);
        if (off == 12) return p->xosc_startup;
    } else if ((base == 0x40050000u || base == 0x40058000u) && off < 16) {
        unsigned index = base != 0x40050000u;
        uint32_t value = p->pll[index][off / 4];
        if (!off && !(p->pll[index][1] & 0x21) && p->pll[index][2] >= 16) value |= 1u << 31;
        return value;
    }
    *available = false;
    return 0;
}

bool sim_rp2350_write(sim_t *s, uint32_t a, uint32_t value) {
    if (a >= 0xe000e000u && a < 0xe000f000u) return sim_m33_write(s, a, value);
    if (a >= 0xe002e000u && a < 0xe002f000u) return sim_m33_write(s, a, value);
    struct rp2350_state *p = s->rp2350;
    uint32_t base = a & ~0x7fffu, off = a & 0xfffu, alias = (a >> 12) & 3;
    if(!gpio_register_allowed(s,a,base,off,false)) return true;
    if (base==PAD_BASE && off>=0x7c && off<=0xc0) {p->unbonded_pads[(off-0x7c)/4]=atomic_value(p->unbonded_pads[(off-0x7c)/4],value,alias)&0x1ff;return true;}
    if (base==0x400d0000u && off<=0x50) {qmi_write(s,off,value,alias);return true;}
    if (base==0x400c8000u && off<32) {
        bool secure,priv;sim_m33_bus_context(s,&secure,&priv);
        if (!secure || (s->active_core==1 && (p->force_core_ns&2))) return true;
        uint32_t next=atomic_value(p->xip[off/4],value,alias);
        if (!off && next&~0x3f3u) {sim_fail(s,"RP2350 XIP writable flash/power-down configuration is unsupported");return true;}
        p->xip[off/4]=next;p->bus_epoch++;return true;
    }
    if (base==0x40030000u && off<64) {if (off&4) p->io_qspi[off/8]=atomic_value(p->io_qspi[off/8],value,alias);return true;}
    if (base==0x40040000u && off<=24) {p->pads_qspi[off/4]=atomic_value(p->pads_qspi[off/4],value,alias)&0x1ff;return true;}
    if (base==0x40120000u) {
        if (off<0x100) {p->otp_lock[off/4]|=value&15;return true;}
        if (off==0x160) {p->otp_bootdis|=value&3;return true;}
        if (off==0x158 && !value) return true; /* retain Arm architecture */
        sim_fail(s,"RP2350 OTP programming/authenticated boot is outside the unprovisioned ROM profile");return true;
    }
    if (a>=0x40130000u && a<0x40140000u) return bus_error(s,a);
    if (base==0x400f8000u && off<=0x24) {sha_write(s,off,value);return true;}
    if (base==0x400f0000u && off>=0x100 && off<=0x1fc) {
        unsigned index=(off-0x100)/4;
        if (off==0x108) {p->trng[1]&=~value;if ((value&1) && (p->trng[11]&1)) trng_sample(p);}
        else if (off==0x12c) {p->trng[index]=value&1;if (value&1) trng_sample(p);else p->trng[4]=0;}
        else if (off==0x140) {memset(p->trng,0,sizeof(p->trng));p->trng[0]=15;p->trng[12]=65535;}
        else if (off==0x104 || (off>=0x110 && off<=0x128) || off==0x1b8) return true;
        else p->trng[index]=atomic_value(p->trng[index],value,alias);
        return true;
    }
    if (base==0x40010000u && (off==0xac || off==0xb0)) {p->clock_enable[(off-0xac)/4]=atomic_value(p->clock_enable[(off-0xac)/4],value,alias);return true;}
    if (base==0x40060000u) return access_write(s,a,value,alias);
    if (s->rom_mode && base == 0x400e0000u && off < 0x400) {
        p->bootram[off/4] = atomic_value(p->bootram[off/4], value, alias); return true;
    }
    if ((s->sdk_mode || s->rom_mode) && base==0x400e0000u && (off==0x800 || off==0x804)) {
        p->write_once[(off-0x800)/4]|=value;return true;
    }
    if ((s->sdk_mode || s->rom_mode) && base == 0x400e0000u && off >= 0x80c && off <= 0x828) {
        p->bootlocks &= ~(1u << ((off - 0x80c) / 4)); return true;
    }
    if ((s->sdk_mode || s->rom_mode) && base == 0x50110000u && off == 0x4c) {
        uint32_t v = atomic_value(p->usb_sie_ctrl, value, alias);
        if ((v & ~0x40000u) != 0x8000u) sim_fail(s, "RP2350 SDK supports USB transceiver power-down only");
        else p->usb_sie_ctrl = v;
        return true;
    }
    if ((s->sdk_mode || s->rom_mode) && base == 0x40010000u && off == 0x84) {
        if (value) sim_fail(s, "RP2350 clock resuscitation is not implemented");
        return true;
    }
    int bit = held_bit(base);
    if (bit >= 0 && (p->resets & (1u << bit))) return true;
    if (base == 0x50000000u) return sim_dma_write(s, a, value);
    if (base >= 0x50200000u && base <= 0x50400000u) return sim_pio_write(s, a, value);
    if (base == ADC_BASE) return sim_rp2350_adc_write(s, off, value, alias);
    if (base == POWMAN_BASE) return powman_write(s, off, value, alias);
    if (base == PSM_BASE) {
        if (off == 8) {
            uint32_t v = atomic_value(p->psm_wdsel, value, alias) & 0x1ffffff;
            if (v && v != 0x1fffff3) sim_fail(s, "RP2350 watchdog supports the SDK whole-system PSM reset selection only");
            else p->psm_wdsel = v;
            return true;
        }
        if (!off || off == 4) return sim_multicore_write(s, a, value);
    }
    if (base == WATCHDOG_BASE) {
        if (!off) {
            watchdog_freeze(s);
            p->aon.wd_ctrl = atomic_value(p->aon.wd_ctrl, value, alias) & 0x47000000;
            if (value & 0x80000000u && alias != 3) { p->aon.wd_reason = 2; p->aon.restart = true; }
            return true;
        }
        if (off == 4) { p->aon.wd_counter = value & 0xffffff; p->aon.wd_epoch = s->now; return true; }
        if (off == 8) return true;
        if (off >= 12 && off <= 40) {
            uint32_t *dest = &p->aon.scratch[(off - 12) / 4]; *dest = atomic_value(*dest, value, alias); return true;
        }
    }
    if (base == PWM_BASE) return sim_rp2350_pwm_write(s, off, value, alias);
    if (base == SPI0_BASE || base == SPI0_BASE + 0x8000)
        return sim_spi_write(s, base != SPI0_BASE, off, value, alias);
    if (base == I2C0_BASE || base == I2C0_BASE + 0x8000) {
        /* SDK init enables DREQ even for polled transfers. Store the request
         * enables; no RP2350 DMA engine consumes them in this milestone. */
        return sim_i2c_write(s, base != I2C0_BASE, off, value, alias);
    }
    if ((a >= 0xd0000000u && a < 0xd0001000u) || (a >= 0xd0020000u && a < 0xd0021000u)) {
        uint32_t offset = a & 0xfffu;
        if (offset>=0x14 && offset<=0x4c && (offset&7)==4) {
            bool oe=offset>=0x34;
            unsigned operation=(offset-(oe ? 0x34 : 0x14))/8;
            uint32_t *dest=oe ? &p->gpio_hi_oe : &p->gpio_hi_out;
            static const unsigned kinds[4]={0,2,3,1};
            if (value&0x03ffffffu) {sim_fail(s,"RP2350 high GPIO output outside Pico 2 QSPI pins");return true;}
            uint32_t mask=sim_rp2350_gpio_mask(s,a,1,false)&0xfc000000u;
            *dest=(*dest&~mask)|(atomic_value(*dest,value,kinds[operation])&mask);
            return true;
        }
        if (offset == 0x10 || offset == 0x18 || offset == 0x20 || offset == 0x28) {
            unsigned kind = offset == 0x10 ? 0 : offset == 0x18 ? 2 : offset == 0x20 ? 3 : 1;
            uint32_t mask=sim_rp2350_gpio_mask(s,a,0,false)&PIN_MASK;
            s->out = (s->out&~mask)|(atomic_value(s->out,value,kind)&mask);
            sim_rp2350_gpio_resolve(s); return true;
        }
        if (offset == 0x30 || offset == 0x38 || offset == 0x40 || offset == 0x48) {
            unsigned kind = offset == 0x30 ? 0 : offset == 0x38 ? 2 : offset == 0x40 ? 3 : 1;
            uint32_t mask=sim_rp2350_gpio_mask(s,a,0,false)&PIN_MASK;
            s->oe = (s->oe&~mask)|(atomic_value(s->oe,value,kind)&mask);
            sim_rp2350_gpio_resolve(s); return true;
        }
        return sim_multicore_write(s, a, value);
    } else if (base == IO_BASE) {
        if (off < 240 && off % 8 == 4) {
            unsigned pin = off / 8;
            uint32_t v = atomic_value(s->ctrl[pin], value, alias);
            if ((v & ~0x3003f01fu) || !(v & 31) || ((v & 31) != 31 && (v & 31) > 8))
                sim_fail(s, "RP2350 GPIO%u: unsupported mux/override configuration 0x%08x", pin, v);
            else { s->ctrl[pin] = gpio_mux_allowed(s,pin,v&31) ? v : v|31u; sim_rp2350_gpio_resolve(s); }
            return true;
        }
        if (off >= 0x230 && off < 0x2d8) {
            unsigned core = off < 0x248 ? 0 : (off - 0x248) / 0x48;
            unsigned kind = off < 0x248 ? 0 : ((off - 0x248) % 0x48) / 24 + 1;
            unsigned group = off < 0x248 ? (off - 0x230) / 4 : ((off - 0x248) % 24) / 4;
            if (kind == 3) return false; /* INTS is read-only. */
            if (group >= 4) {
                if (value) sim_fail(s, "RP2350A has no GPIOs in interrupt group %u", group);
                return true;
            }
            uint32_t mask=gpio_irq_mask(s,group,sim_rp2350_sio_ns(s,a,false));
            if (!kind) s->gpio_edges[group] &= ~(value & 0xccccccccu & mask);
            else {
                uint32_t *dest=kind==1 ? &s->gpio_inte[core][group] : &s->gpio_intf[core][group];
                *dest=(*dest&~mask)|(atomic_value(*dest,value,alias)&mask);
            }
            return true;
        }
    } else if (base == PAD_BASE) {
        if (!off) {
            uint32_t v = atomic_value(p->voltage, value, alias);
            if (v > 1) sim_fail(s, "Unsupported RP2350 pad voltage selection");
            else p->voltage = v;
            return true;
        }
        if (off >= 4 && off <= 120) {
            unsigned pin = (off - 4) / 4;
            uint32_t v = atomic_value(s->pads[pin], value, alias);
            if (v & ~0x1ffu) sim_fail(s, "Unsupported RP2350 pad bits");
            else { s->pads[pin] = v; sim_rp2350_gpio_resolve(s); }
            return true;
        }
    } else if (base == UART0_BASE || base == UART0_BASE + 0x8000) {
        unsigned index = base != UART0_BASE;
        uart_t *u = &s->uart[index];
        switch (off) {
        case 0:
            if ((u->cr & 0x101) != 0x101) sim_fail(s, "RP2350 UART%u TX while disabled", index);
            else { u->tx_irq = true; sim_emit(s, SIM_EVENT_UART, index, value & 255); }
            return true;
        case 4: if (!value) return true; break;
        case 0x24: u->ibrd = atomic_value(u->ibrd, value, alias) & 0xffff; return true;
        case 0x28: u->fbrd = atomic_value(u->fbrd, value, alias) & 63; return true;
        case 0x2c: u->lcr = atomic_value(u->lcr, value, alias) & 255; return true;
        case 0x30:
            value = atomic_value(u->cr, value, alias);
            if (value & ~0x301u) sim_fail(s, "RP2350 UART preview supports normal TX/RX only");
            else u->cr = value;
            return true;
        case 0x34: p->uart_ifls[index] = atomic_value(p->uart_ifls[index], value, alias) & 63; return true;
        case 0x38: u->imsc = atomic_value(u->imsc, value, alias) & 0x7ff; return true;
        case 0x44: if (value & 0x20) u->tx_irq = false; return true;
        case 0x48:
            /* uart_init enables DREQ generation even for polled stdio. Store
             * that handshake configuration; no DMA engine consumes requests. */
            if (!(value & ~3u)) u->dmacr = value;
            else sim_fail(s, "RP2350 UART DMA control has reserved bits");
            return true;
        default: break;
        }
    } else if (base == TIMER0_BASE || base == TIMER0_BASE + 0x8000) {
        unsigned index = base != TIMER0_BASE;
        rp2350_timer_t *t = &p->timer[index];
        if (t->locked) return true;
        if (!off) { t->high_write = value; return true; }
        if (off == 4) {
            t->value = (uint64_t)t->high_write << 32 | value;
            t->epoch = s->now;
            /* Alarms compare the low 32 counter bits. A software time jump
             * past a target must wait for its next match, not fire early. */
            for (unsigned alarm = 0; alarm < 4; alarm++)
                if (t->armed & (1u << alarm))
                    t->alarm_time[alarm] = t->value + (uint32_t)(t->alarm[alarm] - value);
            return true;
        }
        if (off >= 0x10 && off <= 0x1c) {
            unsigned alarm = (off - 0x10) / 4;
            t->alarm[alarm] = atomic_value(t->alarm[alarm], value, alias);
            uint64_t current = timer_value(s, index);
            t->alarm_time[alarm] = current + (uint32_t)(t->alarm[alarm] - (uint32_t)current);
            t->armed |= 1u << alarm; return true;
        }
        if (off == 0x20) { t->armed &= ~(value & 15); return true; }
        if (off == 0x2c) { t->dbg_pause = atomic_value(t->dbg_pause, value, alias) & 6; return true; }
        if (off == 0x30) { timer_freeze(s, index); t->pause = atomic_value(t->pause, value, alias) & 1; return true; }
        if (off == 0x34) { t->locked |= value & 1; return true; }
        if (off == 0x38) { timer_freeze(s, index); t->source = atomic_value(t->source, value, alias) & 1; return true; }
        if (off == 0x3c) { t->intr &= ~(value & 15); return true; }
        if (off == 0x40) { t->inte = atomic_value(t->inte, value, alias) & 15; return true; }
        if (off == 0x44) { t->intf = atomic_value(t->intf, value, alias) & 15; return true; }
    } else if (base == TICKS_BASE && off < 0x48) {
        unsigned index = off / 12;
        if (off % 12 == 8) return false;
        if (!s->sdk_mode && !s->rom_mode && index == 5) {
            if (value) sim_fail(s, "RP2350 RISC-V tick execution is not implemented");
            return true;
        }
        if (index == 4) watchdog_freeze(s);
        if (index == 2 || index == 3) timer_freeze(s, index - 2);
        if (!(off % 12)) p->tick_ctrl[index] = atomic_value(p->tick_ctrl[index], value, alias) & 1;
        else p->tick_cycles[index] = atomic_value(p->tick_cycles[index], value, alias) & 511;
        p->tick_epoch[index] = s->now;
        return true;
    } else if (base == 0x40020000u) {
        if (!off) {
            uint32_t next = atomic_value(p->resets, value, alias) & RESET_MASK;
            uint32_t previous = p->resets;
            for (unsigned i = 0; i < 2; i++) if ((previous ^ next) & (1u << (23 + i))) timer_freeze(s, i);
            apply_reset(s, next & ~previous); p->resets = next;
            return true;
        }
        if (off == 4) {
            p->wdsel = atomic_value(p->wdsel, value, alias) & RESET_MASK;
            return true;
        }
    } else if (base == 0x40010000u && off <= 0x74u) {
        unsigned index = off / 12;
        if (off % 12 == 4) {
            uint32_t div = atomic_value(p->clock_div[index], value, alias);
            if (div != 0x10000) sim_fail(s, "RP2350 preview supports unity clock dividers only");
            else p->clock_div[index] = div;
            return true;
        }
        if (!(off % 12)) {
            uint32_t v = atomic_value(p->clock_ctrl[index], value, alias);
            uint32_t mask = index == 4 ? 0x63 : index == 5 ? 0xe1 : 0xce0;
            /* The generic SDK clock helper writes ENABLE even on glitchless
             * REF/SYS clocks, where that bit is reserved and ignored. */
            if ((s->sdk_mode || s->rom_mode) && (index == 4 || index == 5)) v &= ~0x800u;
            unsigned aux = (v >> 5) & 7;
            if (index == 9 && (v & 0x800) && aux) {
                sim_fail(s, "RP2350 ADC supports the nominal 48 MHz PLL_USB clock source only"); return true;
            }
            if (index < 4 || (v & ~mask) || aux > (index == 4 ? 3u : index == 5 ? 5u : 6u))
                sim_fail(s, "RP2350 clock mode is unsupported at 0x%08x = 0x%08x", a, v);
            else {
                p->clock_ctrl[index] = v;
                if (index == 9) sim_rp2350_adc_clock(s, !!(v & 0x800));
            }
            return true;
        }
    } else if (base == 0x40048000u) {
        if (!off) {
            uint32_t v = atomic_value(p->xosc_ctrl, value, alias);
            unsigned enable = (v >> 12) & 0xfff, frequency = v & 0xfff;
            if (enable == 0xd1e || enable == 0xfab)
                p->xosc_ctrl = (p->xosc_ctrl & 0xfff) | (enable << 12);
            else p->xosc_badwrite = true;
            if (frequency >= 0xaa0 && frequency <= 0xaa3)
                p->xosc_ctrl = (p->xosc_ctrl & 0xfff000) | frequency;
            else p->xosc_badwrite = true;
            return true;
        }
        if (off == 4) { if (value & (1u << 24)) p->xosc_badwrite = false; return true; }
        if (off == 12) { p->xosc_startup = atomic_value(p->xosc_startup, value, alias) & 0x103fff; return true; }
    } else if ((base == 0x40050000u || base == 0x40058000u) && off < 16) {
        unsigned index = base != 0x40050000u;
        static const uint32_t mask[4] = {0x13f, 0x2d, 0xfff, 0x77000};
        p->pll[index][off / 4] = atomic_value(p->pll[index][off / 4], value, alias) & mask[off / 4]; return true;
    }
    return false;
}

void sim_rp2350_peripheral_ticks(sim_t *s) {
    sim_rp2350_pwm_advance(s); sim_rp2350_adc_advance(s);
    uint64_t current = (uint64_t)(((__uint128_t)s->now * s->hz + s->remainder) / 1000000000u);
    uint64_t cycles = current - s->pio_cycles;
    sim_pio_advance(s, cycles); sim_dma_advance(s, cycles);
}

void sim_rp2350_service(sim_t *s) {
    struct rp2350_state *p = s->rp2350;
    if ((p->aon.wd_ctrl & 0x40000000) && (p->tick_ctrl[4] & 1) && p->tick_cycles[4] && !watchdog_remaining(s)) {
        p->aon.wd_reason = 1; p->aon.restart = true;
    }
    if (p->aon.restart) {
        p->aon.restart = false;
        if (p->psm_wdsel) {
            if (watchdog_restart(s)) return;
            p = s->rp2350;
        } else {
            p->aon.wd_ctrl &= ~0x40000000u;
            apply_reset(s, p->wdsel);
        }
    }
    if ((p->aon.pow_timer & 16) && powman_time(s) >= p->aon.pow_alarm) p->aon.pow_timer |= 64;
    sim_rp2350_adc_advance(s);
    sim_rp2350_pwm_advance(s);
    bool available;
    uint64_t levels = ((uint64_t)sim_rp2350_pwm_read(s, 0x100, &available) ? UINT64_C(1) << 8 : 0) |
                      ((uint64_t)sim_rp2350_pwm_read(s, 0x10c, &available) ? UINT64_C(1) << 9 : 0);
    levels |= sim_pio_irq_levels(s) | sim_dma_irq_levels(s);
    if (sim_rp2350_adc_irq(s) && !(p->resets & 1)) levels |= UINT64_C(1) << 35;
    if ((powman_raw(s) & p->aon.pow_inte) | p->aon.pow_intf) levels |= UINT64_C(1) << 45;
    for (unsigned i = 0; i < 2; i++) {
        rp2350_timer_t *t = &p->timer[i];
        uint64_t now = timer_value(s, i);
        for (unsigned alarm = 0; alarm < 4; alarm++) {
            if ((t->armed & (1u << alarm)) && now >= t->alarm_time[alarm]) {
                t->armed &= ~(1u << alarm); t->intr |= 1u << alarm;
            }
        }
        levels |= (uint64_t)((t->intr & t->inte) | t->intf) << (i * 4);
        if (uart_raw(&s->uart[i]) & s->uart[i].imsc) levels |= UINT64_C(1) << (33 + i);
        if (!(p->resets & (1u << (18 + i))) && (sim_spi_irq(s, i) & s->spi[i].mask))
            levels |= UINT64_C(1) << (31 + i);
        i2c_t *b = &s->i2c[i];
        if (!(p->resets & (1u << (4 + i))) &&
            ((b->raw | (b->enabled ? 0x10u | (b->count > b->rx_tl ? 4u : 0) : 0)) & b->mask))
            levels |= UINT64_C(1) << (36 + i);
    }
    for (unsigned core = 0; core < 2; core++) {
        uint64_t local = levels | sim_multicore_irq(s, core);
        for (unsigned i = 0; i < 4; i++) {
            uint32_t raw=(gpio_raw(s,i)&s->gpio_inte[core][i])|s->gpio_intf[core][i];
            uint32_t ns=gpio_irq_mask(s,i,true);
            if(raw&~ns) local|=UINT64_C(1)<<21;
            if(raw&ns) local|=UINT64_C(1)<<22;
        }
        sim_m33_irq_levels_core(s, core, local);
    }
}

uint64_t sim_rp2350_next_event(sim_t *s, uint64_t next) {
    next = sim_pio_next_event(s, next);
    next = sim_dma_next_event(s, next);
    next = sim_rp2350_pwm_next(s, next);
    next = sim_rp2350_adc_next(s, next);
    struct rp2350_state *p = s->rp2350;
    if ((p->aon.wd_ctrl & 0x40000000) && (p->tick_ctrl[4] & 1) && p->tick_cycles[4]) {
        __uint128_t due = (__uint128_t)p->aon.wd_counter * p->tick_cycles[4] * 1000000000u;
        due = p->aon.wd_epoch + (due + TICK_HZ - 1) / TICK_HZ;
        if (due < next) next = (uint64_t)due;
    }
    if ((p->aon.pow_timer & 18) == 18 && !(p->aon.pow_timer & 64) && p->aon.pow_alarm > powman_time(s)) {
        __uint128_t due = (__uint128_t)(p->aon.pow_alarm - p->aon.pow_time) * 1000000u + p->aon.pow_epoch;
        if (due < next) next = (uint64_t)due;
    }
    for (unsigned i = 0; i < 2; i++) {
        rp2350_timer_t *t = &s->rp2350->timer[i];
        for (unsigned a = 0; a < 4; a++) if (t->armed & (1u << a)) {
            uint64_t due = timer_deadline(s, i, t->alarm_time[a]);
            if (due < next) next = due;
        }
    }
    return next;
}

int sim_rp2350_input(sim_t *s, const input_t *e) {
    if (e->kind == 6) {
        s->adc_input[e->pin] = e->value; sim_rp2350_adc_input(s, e->pin, e->value); return 0;
    }
    if (e->kind == SIM_EVENT_GPIO) {
        s->drive[e->pin] = e->value; sim_rp2350_gpio_resolve(s); return 0;
    }
    if (e->kind == SIM_EVENT_UART) {
        if (s->rp2350->resets & (1u << (26 + e->pin))) return 0;
        uart_t *u = &s->uart[e->pin];
        if (u->count == 256) return sim_fail(s, "RP2350 UART%u RX queue overflow", e->pin);
        u->rx[(u->head + u->count++) % 256] = (uint8_t)e->value;
        return 0;
    }
    return sim_fail(s, "RP2350 ADC input is not implemented in the direct preview");
}

static uint64_t mmio_read(uc_engine *cpu, uint64_t offset, unsigned size, void *data) {
    (void)cpu;
    region_t *r = data;
    uint32_t address = r->base + (uint32_t)offset;
    if (address>=0x18000000u && address<0x1c000000u) {
        sim_fail(r->sim,"RP2350 cache maintenance window is write-only");return 0;
    }
    if ((size != 1 && size != 2 && size != 4) || (address & (size - 1))) {
        sim_fail(r->sim, "RP2350 MMIO requires aligned byte/halfword/word reads at 0x%08x", address); return 0;
    }
    bool available;
    uint32_t value = address >= 0xe000e000u ? sim_m33_read(r->sim, address & ~3u, false, &available) :
                                             sim_rp2350_read(r->sim, address & ~3u, false, &available);
    if (!available) sim_fail(r->sim, "Unsupported RP2350 MMIO read at 0x%08x", address);
    value >>= (address & 3) * 8;
    return size == 4 ? value : value & ((1u << (size * 8)) - 1);
}

static void mmio_write(uc_engine *cpu, uint64_t offset, unsigned size, uint64_t value, void *data) {
    (void)cpu;
    region_t *r = data;
    sim_t *s = r->sim;
    uint32_t address = r->base + (uint32_t)offset;
    if (address>=0x18000000u && address<0x1c000000u) {
        bool secure,priv;sim_m33_bus_context(s,&secure,&priv);
        if (!secure && !(s->rp2350->xip[0]&0x100)) {bus_error(s,address);return;}
        unsigned operation=address&7;
        if (operation==7) {
            if ((address&~0x3fffu)!=0x1bffc000u) sim_fail(s,"RP2350 ROM cache-as-SRAM profile pins the final 16 KiB only");
        } else if (operation>3) sim_fail(s,"RP2350 reserved cache maintenance operation");
        return; /* functional cache: no dirty flash data, maintenance is immediate */
    }
    if ((size != 1 && size != 2 && size != 4) || (address & (size - 1))) {
        sim_fail(s, "RP2350 MMIO requires aligned byte/halfword/word writes at 0x%08x", address); return;
    }
    if (s->rom_mode && (address&~0x3fffu)==0x400e0000u && (address&0xfff)<0x400 && size<4) {
        /* BOOTRAM is SRAM on an APB bridge, with real byte write lanes. */
        uint32_t shift=(address&3)*8,mask=((1u<<(size*8))-1)<<shift;
        uint32_t *dest=&s->rp2350->bootram[(address&0xfff)/4];
        unsigned alias=(address>>12)&3;
        uint32_t next=atomic_value(*dest,(uint32_t)value<<shift,alias);
        *dest=(*dest&~mask)|(next&mask);
        return;
    }
    if ((address&~0x3fffu)==0x400f8000u && size<4) {
        sim_fail(s,"RP2350 SHA256 boot profile requires word accesses");return;
    }
    if (address >= 0xe000e000u && size < 4) {
        if (!((address >= 0xe000e400u && (uint64_t)address + size <= 0xe000e434u) ||
              (address >= 0xe000ed18u && (uint64_t)address + size <= 0xe000ed24u))) {
            sim_fail(s, "Unsupported RP2350 narrow PPB write at 0x%08x", address); return;
        }
        bool available;
        uint32_t previous = sim_m33_read(s, address & ~3u, true, &available);
        uint32_t mask = ((1u << (size * 8)) - 1) << ((address & 3) * 8);
        if (!available) { sim_fail(s, "Unsupported RP2350 PPB lane at 0x%08x", address); return; }
        value = (previous & ~mask) | ((uint32_t)value << ((address & 3) * 8) & mask);
    } else if (size == 1) value = (value & 255) * 0x01010101u;
    else if (size == 2) value = (value & 65535) * 0x00010001u;
    bool found = address >= 0xe000e000u ? sim_m33_write(s, address & ~3u, (uint32_t)value) :
                                         sim_rp2350_write(s, address & ~3u, (uint32_t)value);
    if (!found) sim_fail(s, "Unsupported RP2350 MMIO write at 0x%08x = 0x%08x", address, (uint32_t)value);
}

static bool invalid_memory(uc_engine *cpu, uc_mem_type type, uint64_t address, int size, int64_t value, void *data) {
    (void)cpu; (void)type; (void)value;
    sim_fail(data, "Invalid or unsupported RP2350 memory access at 0x%08llx (%d bytes)",
             (unsigned long long)address, size);
    return false;
}

static void rom_write(uc_engine *cpu, uc_mem_type type, uint64_t address, int size, int64_t value, void *data) {
    (void)cpu;(void)type;(void)address;(void)size;(void)value;
    ((sim_t *)data)->rom_dirty=true;
}
void sim_rp2350_restore_rom(sim_t *s) {
    /* Physical mask ROM ignores writes. Restore before the next instruction;
     * the guest MPU/SAU still checks the attempted access before this hook. */
    if (s->rom_dirty) {
        s->rom_dirty=false;
        if (uc_mem_write(s->cpu,0,s->rom,0x8000)) sim_fail(s,"Could not restore RP2350 mask ROM");
    }
}

uc_err sim_rp2350_map(sim_t *s) {
    uc_err error = uc_mem_map(s->cpu, s->target->caps.flash_base, s->target->caps.flash_size, UC_PROT_READ | UC_PROT_EXEC);
    if (!error) error = uc_mem_map(s->cpu, s->target->caps.ram_base, s->target->caps.ram_size, UC_PROT_ALL);
    if (!error) error = uc_mem_write(s->cpu, s->target->caps.flash_base, s->flash, s->target->caps.flash_size);
    if (!error) error = uc_mem_write(s->cpu, s->target->caps.ram_base, s->ram, s->target->caps.ram_size);
    if (!error && s->rom_mode) {
        error = uc_mem_map(s->cpu, 0, 0x8000, UC_PROT_ALL);
        if (!error) error = uc_mem_write(s->cpu, 0, s->rom, 0x8000);
        uc_hook rom_hook;
        if (!error) error=uc_hook_add(s->cpu,&rom_hook,UC_HOOK_MEM_WRITE,(void *)rom_write,s,0,0x7fff);
        for (unsigned i=0;i<3 && !error;i++) {
            if(i==1) continue; /* 0x18 window is cache maintenance, not flash */
            uint32_t base=0x14000000u+i*0x04000000u;
            error=uc_mem_map(s->cpu,base,s->target->caps.flash_size,UC_PROT_READ|UC_PROT_EXEC);
            if(!error) error=uc_mem_write(s->cpu,base,s->flash,s->target->caps.flash_size);
        }
        if (!error) error=uc_mem_map(s->cpu,0x50100000u,0x1000,UC_PROT_READ|UC_PROT_WRITE);
        if (!error) error=uc_mem_map(s->cpu,0x13ffc000u,0x4000,UC_PROT_READ|UC_PROT_WRITE);
    } else if (!error && s->sdk_mode) {
        /* RP2350's lookup pointer is a halfword at 0x16. These entry stubs
         * are simulator services; no boot ROM bytes or boot sequence run. */
        uint8_t rom[0x4000] = {0};
        rom[0x10] = 'M'; rom[0x11] = 'u'; rom[0x12] = 2; rom[0x13] = 1;
        rom[0x16] = 1; rom[0x17] = 2; /* 0x201: Secure table lookup */
        error = uc_mem_map(s->cpu, 0, sizeof(rom), UC_PROT_READ | UC_PROT_EXEC);
        if (!error) error = uc_mem_write(s->cpu, 0, rom, sizeof(rom));
    }
    const uint32_t bases[] = {0xd0000000u, IO_BASE, PAD_BASE, UART0_BASE, UART0_BASE + 0x8000,
        TIMER0_BASE, TIMER0_BASE + 0x8000, TICKS_BASE, 0x40020000u, 0x40010000u,
        0x40048000u, 0x40050000u, 0x40058000u, 0xe000e000u, I2C0_BASE, I2C0_BASE + 0x8000,
        SPI0_BASE, SPI0_BASE + 0x8000, PWM_BASE, ADC_BASE, WATCHDOG_BASE, POWMAN_BASE, PSM_BASE,
        0x50000000u, 0x50200000u, 0x50300000u, 0x50400000u, 0xe002e000u, 0x40060000u,
        0x400f0000u,0x400f8000u,0x40120000u,0x40130000u,0x40138000u,
        0x400d0000u,0x400c8000u,0x40030000u,0x40040000u,0xd0020000u,0x400e8000u};
    unsigned region_count = sizeof(bases) / sizeof(bases[0]);
    for (unsigned i = 0; i < region_count && !error; i++) {
        region_t *region = &s->rp2350->regions[i];
        *region = (region_t){s, bases[i]};
        error = uc_mmio_map(s->cpu, bases[i], i == 0 || bases[i]==0xd0020000u || bases[i] >= 0xe000e000u ? 0x1000 :
                            bases[i]==0x40130000u || bases[i]==0x40138000u ? 0x8000 : 0x4000,
                            mmio_read, region, mmio_write, region);
    }
    uc_hook hook;
    if (!error && s->rom_mode) {
        region_t *region=&s->rp2350->regions[region_count+3];
        *region=(region_t){s,0x18000000u};
        error=uc_mmio_map(s->cpu,region->base,0x4000000,mmio_read,region,mmio_write,region);
    }
    if (!error) error = uc_hook_add(s->cpu, &hook, UC_HOOK_MEM_INVALID, (void *)invalid_memory, s, 1, 0);
    if (!error && (s->sdk_mode || s->rom_mode)) {
        region_t *region = &s->rp2350->regions[region_count + 2];
        *region = (region_t){s, 0x400e0000u};
        error = uc_mmio_map(s->cpu, region->base, s->rom_mode ? 0x4000 : 0x1000, mmio_read, region, mmio_write, region);
        const uint32_t extra[] = {0x50110000u, 0x40000000u};
        for (unsigned i = 0; i < 2 && !error; i++) {
            region = &s->rp2350->regions[region_count + i];
            *region = (region_t){s, extra[i]};
            error = uc_mmio_map(s->cpu, region->base, 0x4000, mmio_read, region, mmio_write, region);
        }
    }
    return error;
}

int sim_rp2350_sdk_call(sim_t *s, uint32_t address) {
    if (address != 0x200 && address != 0x300 && address != 0x400) return false;
    uint32_t a, b, lr, result = 0;
    uc_reg_read(s->cpu, UC_ARM_REG_R0, &a);
    uc_reg_read(s->cpu, UC_ARM_REG_R1, &b);
    uc_reg_read(s->cpu, UC_ARM_REG_LR, &lr);
    if (!(lr & 1)) { sim_fail(s, "RP2350 SDK service requires a Thumb return address"); return true; }
    if (address == 0x200) {
        if ((a != 0x5253 && a != 0x5347) || b != 4) {
            sim_fail(s, "Unsupported RP2350 SDK ROM lookup code=0x%04x flags=0x%08x", a, b); return true;
        }
        result = a == 0x5253 ? 0x301 : 0x401; /* SR / GS shortcut services */
    } else if (address == 0x400) {
        uint32_t flags;
        uc_reg_read(s->cpu, UC_ARM_REG_R2, &flags);
        if (flags != 0x40 || b < 5 || (a & 3) || a < RAM_BASE ||
            (uint64_t)a + 20 > (uint64_t)RAM_BASE + s->target->caps.ram_size) {
            sim_fail(s, "RP2350 SDK GS service supports BOOT_INFO in a five-word SRAM buffer only"); return true;
        }
        /* Metadata for this configured normal-flash ELF entry shortcut.
         * No ROM diagnostics, security checks or partition parsing took place. */
        if (sim_m33_check_write(s, a, 20)) return 2;
        const uint32_t info[5] = {0x40, 0x00ff00ff, 0, 0, 0};
        if (!sim_bus_write_ram(s, a, (const uint8_t *)info, sizeof(info))) { sim_fail(s, "RP2350 SDK GS buffer write failed"); return true; }
        result = 5;
    } else {
        if (!a || (a & ~5u)) { sim_fail(s, "Unsupported RP2350 SDK bootrom reset flags 0x%08x", a); return true; }
        /* No other ROM operations can mutate permissions, flash/OTP state or
         * ROM workspaces in this contract. Reset the modeled shared/per-core
         * service bookkeeping and boot locks, preserving application SRAM. */
        if (a & 4) { s->rp2350->bootlocks = 0; s->rp2350->rom_locking = false; }
        s->rp2350->rom_reset_flags |= a;
    }
    uc_reg_write(s->cpu, UC_ARM_REG_R0, &result);
    uc_reg_write(s->cpu, UC_ARM_REG_PC, &lr);
    return true;
}
