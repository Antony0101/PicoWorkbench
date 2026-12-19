"""SPI-mode SD card. Only complete, accepted blocks reach persistent media."""
from binascii import crc_hqx
from collections import deque

from .sd_files import filesystem, READ_ONLY
from .sd_storage import SECTOR, staged


INSPECTION = (*READ_ONLY, 'read', 'export', 'export_sector')


def crc7(data):
    crc = 0
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ (0x12 if crc & 128 else 0)) & 255
    return crc | 1


def register(data):
    return data + bytes([crc7(data)])


class SDCard:
    def __init__(self, config, root=None):
        self.media = config.bind(root)
        self.initial_identity = self.media.identity()
        self.host_modified = False
        self.high_capacity = config.size_mib > 2048
        self.defaults = config.inserted, config.write_protected
        if self.media.switches and self.media.switches[0] == self.defaults:
            _, self.inserted, self.protected = self.media.switches
        else:
            self.inserted, self.protected = self.defaults
        self.activity = deque(maxlen=256)
        self.reads = self.writes = self.erased = self.errors = self.crc_errors = 0
        self.time = 0
        self.cs_revision = None
        self.power_on()

    def power_on(self):
        self.startup_bytes = 0
        self.idle = True
        self.app = self.crc_on = False
        self.status = 0
        self.erase_first = self.erase_last = None
        self.clear_bus()

    def clear_bus(self):
        self.packet = bytearray()
        self.reply = deque()
        self.data = None
        self.transfer = None
        self.sector = 0

    def deselect(self):
        # Some drivers release CS after CMD24 before sending the data token.
        if self.transfer == 24 and self.data is None and not self.reply:
            return
        if self.data is not None or self.packet:
            self.log('CS', self.sector if self.data is not None else None, 'Incomplete transfer discarded')
        self.clear_bus()

    def select(self, revision, active):
        if self.cs_revision != revision or not active:
            self.deselect()
            self.cs_revision = revision
        if self.inserted and not active:
            self.startup_bytes = min(10, self.startup_bytes+1)
        return active and self.inserted

    def log(self, command, sector, result):
        self.activity.append((self.time, command, sector, result))

    @property
    def ocr(self):
        return 0xff8000 | (0 if self.idle else 0x80000000 | int(self.high_capacity) << 30)

    @property
    def cid(self):
        return register(b'\x7fPWVSD01\x10\x00\x01\x02\x03\x01\x91')

    @property
    def csd(self):
        # Both profiles advertise a 512-byte logical block and single-block erase.
        bits = (0x0e << 112) | (0x32 << 96) | (0x5b5 << 84) | (9 << 80)
        if self.high_capacity:
            bits |= (1 << 126) | ((self.media.sectors//1024 - 1) << 48)
        else:
            # C_SIZE_MULT=7 gives a capacity unit of 512 sectors.
            bits |= ((self.media.sectors//512 - 1) << 62) | (7 << 47)
        bits |= (1 << 46) | (127 << 39) | (2 << 26) | (9 << 22) | (int(self.protected) << 12)
        return register(bits.to_bytes(16, 'big')[:15])

    def summary(self):
        state = 'Ejected' if not self.inserted else 'Idle' if self.idle else 'Ready'
        return f'{state} · {self.media.size >> 20} MiB'

    def info(self):
        return dict(token=self.media.token, inserted=self.inserted, protected=self.protected, idle=self.idle,
                    sectors=self.media.sectors, type='SDHC' if self.high_capacity else 'SDSC',
                    cid=self.cid.hex(), csd=self.csd.hex(), ocr=f'{self.ocr:08x}',
                    reads=self.reads, writes=self.writes, erased=self.erased, errors=self.errors,
                    crc_errors=self.crc_errors, activity=tuple(self.activity), revision=self.media.revision,
                    temporary=self.media.temporary, path=str(self.media.path))

    def manage(self, action, **kw):
        if action == 'insert' or action == 'eject':
            self.media.flush()
            self.inserted = action == 'insert'
            self.media.switches = self.defaults, self.inserted, self.protected
            self.power_on()
            self.log('Card', None, action.title())
            self.host_modified = True
            return
        if action == 'export':
            return self.media.export_image(kw['host'])
        if action == 'read':
            return self.media.read(kw['sector'])
        if action == 'export_sector':
            host = kw['host']
            if host.resolve() == self.media.ensure().resolve():
                raise ValueError('Cannot overwrite the active SD image')
            with staged(host) as target:
                target.write_bytes(self.media.read(kw['sector']))
            return
        if action not in READ_ONLY:
            if self.inserted:
                raise ValueError('Eject the SD card before editing')
            if action == 'protect':
                self.protected = bool(kw['enabled'])
                self.media.switches = self.defaults, self.inserted, self.protected
                self.host_modified = True
                return
            if self.protected:
                raise ValueError('Card is write protected')
        if action == 'write':
            if len(kw['data']) != SECTOR:
                raise ValueError('Expected exactly 512 bytes')
            self.media.write(kw['sector'], kw['data'])
        elif action == 'import_sector':
            if not kw['host'].is_file():
                raise ValueError('Choose a regular file')
            with kw['host'].open('rb') as f:
                data = f.read(SECTOR+1)
            if len(data) != SECTOR:
                raise ValueError('Expected exactly 512 bytes')
            self.media.write(kw['sector'], data)
        elif action == 'import':
            self.media.import_image(kw['host'])
        else:
            result = filesystem(self.media, action, **kw)
            if action in READ_ONLY:
                return result
        self.host_modified = True
        self.log('Host', kw.get('sector'), action.title())

    def exchange(self, value, flags=0):
        if not self.inserted or self.startup_bytes < 10:
            return 0xff
        # CMD12 may interrupt a continuous read even after a gap byte has
        # clocked in the next block. Stop shifting it out while parsing CMD12.
        if self.transfer == 18 and not self.packet and value == 0x4c:
            self.reply.clear()
        if self.reply:
            return self.reply.popleft()
        if self.transfer in (24, 25):
            if self.data is not None:
                self.data.append(value)
                if len(self.data) == SECTOR+2:
                    self.finish_write()
                return 0xff
            if value == (0xfe if self.transfer == 24 else 0xfc):
                self.data = bytearray()
                return 0xff
            if self.transfer == 25 and value == 0xfd:
                self.transfer = None
                self.reply.extend((0xff, 0, 0xff))
                return 0xff
        if self.packet or value & 0xc0 == 0x40:
            self.packet.append(value)
            if len(self.packet) == 6:
                frame, self.packet = self.packet, bytearray()
                self.command(frame)
        elif self.transfer in (17, 18):
            if self.sector >= self.media.sectors:
                self.transfer = None
                self.errors += 1
                return 0x08
            self.block(self.media.read(self.sector))
            self.reads += 1
            self.log(f'CMD{self.transfer}', self.sector, 'Read 512 B')
            self.sector += 1
            if self.transfer == 17:
                self.transfer = None
        return 0xff

    def block(self, data):
        self.reply.append(0xfe)
        self.reply.extend(data)
        self.reply.extend(crc_hqx(data, 0).to_bytes(2, 'big'))

    def finish_write(self):
        data, self.data = self.data, None
        if self.crc_on and crc_hqx(data, 0):
            self.crc_errors += 1
            code, text = 0x0b, 'Data CRC error'
        elif self.protected or self.sector >= self.media.sectors:
            self.status |= 0x20 if self.protected else 0x80
            code, text = 0x0d, 'Write rejected'
        else:
            self.media.write(self.sector, data[:SECTOR])
            self.writes += 1
            code, text = 0x05, 'Wrote 512 B'
        self.log(f'CMD{self.transfer}', self.sector, text)
        if code != 5:
            self.errors += 1
        else:
            self.sector += 1
        self.reply.extend((code, 0, 0, 0xff))
        if self.transfer == 24:
            self.transfer = None

    def command(self, frame):
        cmd = frame[0] & 63
        arg = int.from_bytes(frame[1:5], 'big')
        app, self.app = self.app, False
        name = ('ACMD' if app else 'CMD') + str(cmd)
        sector = None

        def respond(error=0, payload=b'', text=''):
            self.reply.append(int(self.idle) | error)
            self.reply.extend(payload)
            self.errors += bool(error)
            self.log(name, sector, text or ('Error' if error else 'Idle' if self.idle else 'Ready'))

        if (self.crc_on or cmd in (0, 8)) and frame[5] != crc7(frame[:5]):
            self.crc_errors += 1
            return respond(8, text='Command CRC error')
        if cmd == 0:
            self.power_on()
            self.startup_bytes = 10
            return respond()
        if cmd == 8:
            return respond(payload=frame[1:5]) if (arg >> 8) & 15 == 1 else respond(0x40)
        if cmd == 55:
            self.app = True
            return respond()
        if app and cmd == 41:
            if not self.high_capacity or arg & (1 << 30):
                self.idle = False
            return respond()
        if cmd == 58:
            return respond(payload=self.ocr.to_bytes(4, 'big'))
        if cmd == 59:
            self.crc_on = bool(arg & 1)
            return respond()
        if self.idle:
            return respond(4, text='Not initialized')
        if app and cmd == 23:
            return respond()
        if cmd in (9, 10):
            respond(payload=b'\xff')
            return self.block(self.csd if cmd == 9 else self.cid)
        if cmd == 12:
            self.transfer = None
            self.reply.append(0xff)  # CMD12 stuff byte
            return respond(payload=b'\x00\xff')
        if cmd == 13:
            respond(payload=bytes([self.status]))
            self.status = 0
            return
        if cmd == 16:
            return respond(0 if arg == SECTOR else 0x40)
        if cmd in (17, 18, 24, 25, 32, 33):
            sector = arg if self.high_capacity else arg // SECTOR
            if sector >= self.media.sectors or (not self.high_capacity and arg % SECTOR):
                return respond(0x20, text='Address error')
            if cmd == 32:
                self.erase_first, self.erase_last = sector, None
            elif cmd == 33:
                if self.erase_first is None or sector < self.erase_first:
                    return respond(0x10, text='Erase sequence error')
                self.erase_last = sector
            else:
                self.transfer, self.sector = cmd, sector
            return respond()
        if cmd == 38:
            if self.erase_first is None or self.erase_last is None:
                return respond(0x10, text='Erase sequence error')
            sector = self.erase_first
            last = self.erase_last
            self.erase_first = self.erase_last = None
            if self.protected:
                self.status |= 0x20
                return respond(0x40, text='Write protected')
            self.media.erase(sector, last)
            self.erased += last-sector+1
            return respond(payload=b'\0\0\xff', text=f'Erased {last-sector+1} sectors')
        respond(4, text='Unsupported command')
