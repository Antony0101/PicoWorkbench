/* Exact Pico 2 UART image: boot, guest flash write, reset and exported reload.
 * Usage: runtime_acceptance firmware.bin bootrom-a2.bin */
#include "rp2040_sim.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned char *read_file(const char *path,size_t *size) {
    FILE *file=fopen(path,"rb");assert(file);
    assert(!fseek(file,0,SEEK_END));long n=ftell(file);assert(n>0);rewind(file);
    unsigned char *data=malloc((size_t)n);assert(data);
    assert(fread(data,1,(size_t)n,file)==(size_t)n);fclose(file);*size=(size_t)n;return data;
}
static void until(sim_t *s,const char *expected) {
    char text[8192]={0};size_t at=0;
    for(unsigned n=0;n<100000;n++) {
        sim_snapshot_v2_t state;assert(!sim_snapshot_v2(s,&state,sizeof(state)));
        int reason=sim_run_until(s,state.time_ns+2000000,10000);
        if(reason!=SIM_BUDGET && reason!=SIM_DEADLINE) fprintf(stderr,"stop %d: %s\n",reason,sim_error(s));
        assert(reason==SIM_BUDGET || reason==SIM_DEADLINE);
        sim_event_t events[1024];size_t count=sim_drain_events(s,events,1024);
        for(size_t i=0;i<count;i++) if(events[i].kind==SIM_EVENT_UART) {
            assert(at+1<sizeof(text));text[at++]=(char)events[i].value;text[at]=0;
        }
        if(strstr(text,expected)) return;
    }
    fprintf(stderr,"Missing UART %s; received: %s\n",expected,text);assert(0);
}
static void send(sim_t *s,const char *text) {
    sim_snapshot_v2_t state;assert(!sim_snapshot_v2(s,&state,sizeof(state)));
    for(size_t i=0;text[i];i++) assert(!sim_schedule_uart(s,state.time_ns+i*100000,0,(unsigned char)text[i]));
}
static void command(sim_t *s,const char *source,const char *expected) {
    send(s,"\x01");until(s,"raw REPL; CTRL-B to exit\r\n>");
    send(s,source);until(s,expected);
    send(s,"\x02");until(s,">>> ");
}
int main(int argc,char **argv) {
    assert(argc==3);size_t image_size,rom_size;
    unsigned char *image=read_file(argv[1],&image_size),*rom=read_file(argv[2],&rom_size);
    sim_t *s=sim_create_target(SIM_TARGET_RP2350A_ARM_S,10000000);assert(s);
    assert(!sim_load_flash(s,image,image_size,rom,rom_size));until(s,">>> ");
    command(s,"f=open('native.txt','w');f.write('persisted');f.close();print('NATIVE-WRITE')\n\x04","NATIVE-WRITE\r\n\x04\x04>");
    assert(!sim_reset(s));until(s,">>> ");
    command(s,"print('NATIVE-READ',open('native.txt').read())\n\x04","NATIVE-READ persisted\r\n\x04\x04>");
    unsigned char *flash=malloc(4*1024*1024);assert(flash);
    for(unsigned offset=0;offset<4*1024*1024;offset+=65536)
        assert(!sim_peek_memory(s,0x10000000+offset,flash+offset,65536));
    assert(!sim_load_flash(s,flash,4*1024*1024,rom,rom_size));until(s,">>> ");
    command(s,"print('NATIVE-RELOAD',open('native.txt').read())\n\x04","NATIVE-RELOAD persisted\r\n\x04\x04>");
    sim_fault_snapshot_v2_t faults;assert(!sim_fault_snapshot_v2(s,0,&faults,sizeof(faults)) && !faults.cfsr);
    sim_destroy(s);free(flash);free(image);free(rom);
    puts("Native Pico 2 MicroPython boot/write/reset/export/reload passed");return 0;
}
