/* RP2350 A2 ROM identity and bounded ordinary Arm Secure PICOBIN ingestion. */
#include "sim_internal.h"
#include "sha256.h"
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

static uint32_t le32(const uint8_t *p) {
    return p[0] | (uint32_t)p[1]<<8 | (uint32_t)p[2]<<16 | (uint32_t)p[3]<<24;
}
static bool rom_identity(const uint8_t *data, size_t size) {
    static const uint32_t expected[8] = {0x196c503f,0xbb17b2ad,0x21a1f496,0x574786af,
        0x698f9376,0xaf9a5f79,0xe5e75293,0xc9e12191};
    if (size != 32768) return false;
    uint32_t hash[8];sim_sha256_init(hash);
    for (size_t at=0;at<size;at+=64) sim_sha256_block(hash,data+at);
    uint8_t tail[64]={0};tail[0]=0x80;tail[61]=4;
    sim_sha256_block(hash,tail);
    return !memcmp(hash,expected,sizeof(hash));
}

static int reject(sim_t *s, const char *error) {
    snprintf(s->error, sizeof(s->error), "%s", error);
    return -1;
}

static const char *picobin(const uint8_t *data, size_t size) {
    if (size < 256 || size > 0x400000) return "RP2350 flash image must contain 256 bytes to 4 MiB";
    size_t first = size;
    for (size_t at=0;at+4<=size && at<4096;at+=4) if (le32(data+at)==0xffffded3) { first=at;break; }
    if (first==size) return "RP2350 flash boot requires a PICOBIN IMAGE_DEF in the first 4 KiB";
    size_t visited[128], count=0, at=first; bool found=false;
    while (true) {
        for (size_t n=0;n<count;n++) if (visited[n]==at)
            return at==first && found ? NULL : "Invalid PICOBIN block loop or missing IMAGE_DEF";
        if (count==128 || (at&3) || at>size-20 || le32(data+at)!=0xffffded3) return "Invalid PICOBIN block chain";
        visited[count++]=at;
        size_t cursor=at+4, limit=0x280;
        uint32_t vector=FLASH_BASE, entry=0, sp=0, items=0;
        bool image=false, explicit_entry=false;
        while (true) {
            if (cursor+4>size) return "Truncated PICOBIN metadata";
            uint32_t h=le32(data+cursor), kind=h&255, words=(h>>8)&(kind&128 ? 65535 : 255);
            if (kind==255) {
                if (h>>24 || words!=(cursor-at-4)/4 || cursor+12>size || cursor+12-at>limit || le32(data+cursor+8)!=0xab123579)
                    return "Invalid PICOBIN LAST size or block footer";
                break;
            }
            if (!words || cursor+(uint64_t)words*4+12>size || cursor+(uint64_t)words*4+12-at>limit)
                return "Invalid PICOBIN item length";
            if (kind==0x42) {
                if (cursor!=at+4 || words!=1 || found || image) return "Ambiguous PICOBIN IMAGE_DEF";
                if ((h>>16)&0x700) return "RISC-V/unsupported PICOBIN CPU; select Arm firmware";
                if (h>>16!=0x1021) return "Only ordinary RP2350 Arm Secure flash images are supported";
                image=true;limit=0x180;
            } else if (kind==3 || kind==0x44 || kind==0x48) {
                unsigned flag=kind==3 ? 1 : kind==0x44 ? 2 : 4;
                if ((items&flag) || words!=(kind==0x44 ? 3u : 2u) || h>>16) return "Invalid PICOBIN address/version item";
                items|=flag;
                if (kind==3) vector=le32(data+cursor+4);
                if (kind==0x44) {entry=le32(data+cursor+4);sp=le32(data+cursor+8);explicit_entry=true;}
            } else if (kind!=0xfe) return "Unsupported PICOBIN partition, signature, hash or load-map item";
            cursor+=words*4;
        }
        if (image) {
            if ((vector&511) || vector<FLASH_BASE || (uint64_t)vector+8>(uint64_t)FLASH_BASE+size) return "Invalid PICOBIN vector table";
            if (!explicit_entry) { sp=le32(data+vector-FLASH_BASE);entry=le32(data+vector-FLASH_BASE+4); }
            if ((sp&7) || sp<=RAM_BASE || sp>RAM_BASE+0x82000 || !(entry&1) || (entry&~1u)<FLASH_BASE ||
                (uint64_t)(entry&~1u)+2>(uint64_t)FLASH_BASE+size) return "Invalid PICOBIN flash entry or SRAM stack";
            found=true;
        }
        int64_t next=(int64_t)at+(int32_t)le32(data+cursor+4);
        if (next<0 || next>(int64_t)size-20) return "PICOBIN next block is outside the image";
        at=(size_t)next;
    }
}

int sim_rp2350_load_flash(sim_t *s, const uint8_t *data, size_t size, const uint8_t *rom, size_t rom_size) {
    const char *error=picobin(data,size);
    if (error) return reject(s,error);
    if (!rom_identity(rom,rom_size)) return reject(s,"Expected the pinned official 32 KiB RP2350 A2 boot ROM");
    uint8_t *copy=malloc(rom_size);
    if (!copy) return reject(s,"Cannot allocate RP2350 ROM image");
    memcpy(copy,rom,rom_size);
    free(s->rom);s->rom=copy;
    memset(s->flash,255,s->target->caps.flash_size);memcpy(s->flash,data,size);
    memset(s->ram,0,s->target->caps.ram_size);
    s->rom_mode=true;s->sdk_mode=false;s->loaded=1;
    s->entry=le32(rom+4);s->stack=le32(rom);s->vector_base=0;
    s->segments[0]=(segment_t){FLASH_BASE,s->target->caps.flash_size,5};
    s->segments[1]=(segment_t){RAM_BASE,s->target->caps.ram_size,7};s->segment_count=2;
    return sim_reset(s);
}

int sim_rp2350_load_uf2(sim_t *s, const uint8_t *data, size_t size, const uint8_t *rom, size_t rom_size) {
    if (!size || size%512 || size>0x800000) return reject(s,"RP2350 UF2 requires complete 512-byte blocks within 8 MiB");
    uint8_t *image=malloc(0x400000),*pages=calloc(16384,1);
    uint32_t *numbers=calloc(16384,sizeof(uint32_t));
    if (!image || !pages || !numbers) { free(image);free(pages);free(numbers);return reject(s,"Cannot allocate RP2350 UF2 image"); }
    memset(image,255,0x400000);
    uint32_t expected=0,count=0,end=0;const char *error=NULL;
    for (size_t at=0;at<size;at+=512) {
        const uint8_t *b=data+at;
        if (le32(b)!=0x0a324655 || le32(b+4)!=0x9e5d5157 || le32(b+508)!=0x0ab16f30) { error="Invalid UF2 magic";break; }
        if (le32(b+28)==0xe48bff5a) { error="RISC-V firmware is unsupported; select Arm";break; }
        if (le32(b+8)!=0x2000 || le32(b+28)!=0xe48bff59) { error="RP2350 UF2 requires the Arm Secure family and flash-only flags";break; }
        uint32_t addr=le32(b+12),payload=le32(b+16),no=le32(b+20),total=le32(b+24);
        if (payload!=256 || (addr&255) || addr<FLASH_BASE || (uint64_t)addr+256>FLASH_BASE+0x400000) { error="Invalid RP2350 UF2 flash page";break; }
        if (!total || total>16384 || no>=total || (expected && expected!=total)) { error="Invalid RP2350 UF2 numbering";break; }
        expected=total;unsigned page=(addr-FLASH_BASE)/256;
        if (numbers[no]) {
            if (numbers[no]!=page+1 || memcmp(image+page*256,b+32,256)) { error="Conflicting duplicate UF2 block";break; }
            continue;
        }
        if (pages[page]) { error="Overlapping UF2 flash pages";break; }
        pages[page]=1;numbers[no]=page+1;count++;memcpy(image+page*256,b+32,256);
        if (end<page*256+256) end=page*256+256;
    }
    if (!error && (count!=expected || !pages[0])) error="Incomplete RP2350 UF2 or missing initial flash page";
    int result=error ? reject(s,error) : sim_rp2350_load_flash(s,image,end,rom,rom_size);
    free(image);free(pages);free(numbers);return result;
}
