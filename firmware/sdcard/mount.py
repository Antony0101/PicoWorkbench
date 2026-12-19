# Self-contained SPI block driver for Pico and Pico 2. This example leaves
# existing filesystems intact. Enable FORMAT only on a disposable card.
from machine import SPI, Pin
import os
import time

FORMAT = False


class Card:
    def __init__(self):
        self.cs = Pin(17, Pin.OUT, value=1)
        self.spi = SPI(0, baudrate=400000, sck=Pin(18), mosi=Pin(19), miso=Pin(16))
        self.spi.write(b'\xff' * 10)
        self.command(0, 0, 0x95, 1)
        self.command(8, 0x1aa, 0x87, 1)
        assert self.spi.read(4, 255)[-2:] == b'\x01\xaa'
        for _ in range(100):
            self.command(55)
            if self.command(41, 1 << 30) == 0:
                break
            time.sleep_ms(10)
        self.command(58, expected=0)
        self.scale = 1 if self.spi.read(4, 255)[0] & 64 else 512
        self.command(9, expected=0)
        self.wait(254)
        csd = self.spi.read(16, 255)
        self.spi.read(2, 255)
        if csd[0] & 64:
            self.sectors = (int.from_bytes(csd[7:10], 'big') + 1) * 1024
        else:
            size = ((int.from_bytes(csd[6:9], 'big') >> 6) & 4095) + 1
            mult = ((csd[9] & 3) << 1) | (csd[10] >> 7)
            self.sectors = (size << (mult + 2 + (csd[5] & 15))) // 512
        self.command(16, 512, expected=0)
        self.cs(1)

    def wait(self, value):
        for _ in range(1000):
            if self.spi.read(1, 255)[0] == value:
                return
        raise OSError('SD timeout')

    def command(self, number, arg=0, crc=1, expected=None):
        self.cs(1)
        self.spi.write(b'\xff')
        self.cs(0)
        self.spi.write(bytes([64 | number]) + arg.to_bytes(4, 'big') + bytes([crc]))
        for _ in range(16):
            r = self.spi.read(1, 255)[0]
            if r < 128:
                if r > 1 or (expected is not None and r != expected):
                    raise OSError('SD response', number, r)
                return r
        raise OSError('No card')

    def readblocks(self, block, buf):
        for i in range(0, len(buf), 512):
            self.command(17, block * self.scale, expected=0)
            self.wait(254)
            self.spi.readinto(memoryview(buf)[i:i+512], 255)
            self.spi.read(2, 255)
            self.cs(1)
            block += 1
        return 0

    def writeblocks(self, block, buf):
        for i in range(0, len(buf), 512):
            self.command(24, block * self.scale, expected=0)
            self.spi.write(b'\xfe')
            self.spi.write(memoryview(buf)[i:i+512])
            self.spi.write(b'\xff\xff')
            if self.spi.read(1, 255)[0] & 31 != 5:
                raise OSError('Write rejected')
            self.wait(255)
            self.cs(1)
            block += 1
        return 0

    def ioctl(self, op, arg):
        if op == 4:
            return self.sectors
        if op == 5:
            return 512
        if op in (1, 2, 3):
            return 0


card = Card()
print('SD sectors', card.sectors)
if FORMAT:
    os.VfsFat.mkfs(card)
os.mount(os.VfsFat(card), '/sd')
print(os.listdir('/sd'))
with open('/sd/python.txt', 'w') as f:
    f.write('Hello from MicroPython!\n')
with open('/sd/python.txt') as f:
    print(f.read())
os.umount('/sd')
