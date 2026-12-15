"""Bounded PICOBIN and Arm Secure UF2 validation for RP2350 flash boot."""
from __future__ import annotations

import struct

FLASH_BASE = 0x10000000
FLASH_SIZE = 4 * 1024 * 1024
ROM_REVISION = 'A2'
ROM_SHA256 = '196c503fbb17b2ad21a1f496574786af698f9376af9a5f79e5e75293c9e12191'
ARM_S_FAMILY = 0xe48bff59


def word(data: bytes, at: int) -> int:
    if at < 0 or at + 4 > len(data):
        raise ValueError('Truncated RP2350 image metadata')
    return struct.unpack_from('<I', data, at)[0]


def inspect_flash(data: bytes) -> dict:
    if not 256 <= len(data) <= FLASH_SIZE:
        raise ValueError('RP2350 flash image must contain 256 bytes to 4 MiB')
    first = next((at for at in range(0, min(len(data)-3, 4096), 4)
                  if word(data, at) == 0xffffded3), None)
    if first is None:
        raise ValueError('RP2350 flash boot requires a PICOBIN IMAGE_DEF in the first 4 KiB')
    at, visited, image = first, set(), None
    while at not in visited:
        if len(visited) >= 128 or at & 3 or not 0 <= at <= len(data)-20:
            raise ValueError('Invalid or excessive PICOBIN block chain')
        visited.add(at)
        if word(data, at) != 0xffffded3:
            raise ValueError('Invalid PICOBIN next-block marker')
        cursor, fields, size_limit = at+4, {}, 0x280
        while True:
            header = word(data, cursor)
            kind = header & 255
            if kind == 255:
                if header >> 24 or ((header >> 8) & 65535) != (cursor-at-4)//4:
                    raise ValueError('Invalid PICOBIN LAST item size')
                if cursor+12-at > size_limit or word(data, cursor+8) != 0xab123579:
                    raise ValueError('Invalid PICOBIN block length or end marker')
                break
            count = (header >> 8) & (65535 if kind & 128 else 255)
            if not count or cursor + 4*count + 12 - at > size_limit:
                raise ValueError('Invalid PICOBIN item length')
            if kind == 0x42:
                if cursor != at+4 or count != 1 or image is not None or kind in fields:
                    raise ValueError('Ambiguous PICOBIN IMAGE_DEF')
                value = header >> 16
                if value & 0x700:
                    raise ValueError('RISC-V/unsupported PICOBIN CPU; an Arm image is required')
                if value != 0x1021:
                    raise ValueError('Only ordinary RP2350 Arm Secure flash images are supported')
                fields[kind] = value
                size_limit = 0x180
            elif kind in (3, 0x44, 0x48):
                expected = {3: 2, 0x44: 3, 0x48: 2}[kind]
                if kind in fields or count != expected or (header >> 16):
                    raise ValueError('Invalid or duplicate PICOBIN address/version item')
                fields[kind] = tuple(word(data, cursor+4*i) for i in range(1,count))
            elif kind != 0xfe:
                raise ValueError(f'Unsupported PICOBIN item 0x{kind:02x}; partitions, signatures and load maps are unavailable')
            cursor += count*4
        if 0x42 in fields:
            vector = fields.get(3, (FLASH_BASE,))[0]
            if vector & 0x1ff or not FLASH_BASE <= vector <= FLASH_BASE+len(data)-8:
                raise ValueError('PICOBIN vector table is outside aligned flash')
            if 0x44 in fields:
                entry, sp = fields[0x44]
            else:
                sp, entry = word(data, vector-FLASH_BASE), word(data, vector-FLASH_BASE+4)
            if sp & 7 or not 0x20000000 < sp <= 0x20082000 or not entry & 1 or not FLASH_BASE <= (entry & ~1) < FLASH_BASE+len(data)-1:
                raise ValueError('Invalid PICOBIN flash entry or SRAM stack')
            image = {'container': 'raw', 'image_type': fields[0x42], 'vector_table': vector,
                     'entry': entry, 'stack': sp, 'image_def': FLASH_BASE+at}
        delta = word(data, cursor+4)
        if delta & 0x80000000:
            delta -= 1 << 32
        at += delta
    if at != first or image is None:
        raise ValueError('PICOBIN chain must close at its first block and contain one IMAGE_DEF')
    return {**image, 'blocks': len(visited)}


def uf2_flash(data: bytes) -> bytes:
    if not data or len(data) % 512 or len(data) > FLASH_SIZE*2:
        raise ValueError('RP2350 UF2 requires complete 512-byte blocks within 8 MiB')
    pages, numbers, expected = {}, {}, None
    for offset in range(0, len(data), 512):
        a,b,flags,address,size,number,count,family = struct.unpack_from('<8I',data,offset)
        if (a,b,word(data,offset+508)) != (0x0a324655,0x9e5d5157,0x0ab16f30):
            raise ValueError('Invalid UF2 block magic')
        if family == 0xe48bff5a:
            raise ValueError('RISC-V firmware is unsupported; select an Arm image')
        if family != ARM_S_FAMILY or flags != 0x2000:
            raise ValueError('RP2350 UF2 requires the Arm Secure family and flash-only flags')
        if size != 256 or address & 255 or not FLASH_BASE <= address <= FLASH_BASE+FLASH_SIZE-256:
            raise ValueError('Invalid RP2350 UF2 flash page')
        if not 0 < count <= FLASH_SIZE//256 or number >= count or expected not in (None,count):
            raise ValueError('Invalid RP2350 UF2 numbering')
        expected = count
        payload = data[offset+32:offset+288]
        if number in numbers:
            if numbers[number] != address or pages[address] != payload:
                raise ValueError('Conflicting duplicate UF2 block')
            continue
        if address in pages:
            raise ValueError('Overlapping UF2 flash pages')
        numbers[number], pages[address] = address, payload
    if len(numbers) != expected or FLASH_BASE not in pages:
        raise ValueError('Incomplete RP2350 UF2 or missing initial flash page')
    result = bytearray(b'\xff'*(max(pages)-FLASH_BASE+256))
    for address,payload in pages.items():
        result[address-FLASH_BASE:address-FLASH_BASE+256] = payload
    inspect_flash(bytes(result))
    return bytes(result)
