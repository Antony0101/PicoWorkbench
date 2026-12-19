"""Manual, side-effect-free comparisons against one stopped simulator state."""
from dataclasses import dataclass
import csv
import json
import re
from pathlib import Path

from .symbols import data_objects

# Largest flash on the supported boards. Limit retained snapshots per request too.
MAX_REGION = 4 * 1024 * 1024
MAX_TOTAL = 16 * 1024 * 1024
MAX_FILE = MAX_REGION * 4
MAX_CHECKS = 512
REGISTERS = (*[f'R{i}' for i in range(16)], 'SP', 'LR', 'PC', 'xPSR', 'MSP', 'PSP', 'CONTROL', 'PRIMASK')
GPIO_FIELDS = {'input': ('HIGH', 'LOW', 'FLOATING', 'CONFLICT'),
               'output': ('HIGH', 'LOW'), 'direction': ('IN', 'OUT')}
FIELDS = {
    'memory': {'address', 'symbol', 'length', 'end', 'format', 'file', 'repeat', 'mask'},
    'gpio': {'pin', 'field'},
    'cpu': {'core', 'register', 'mask'},
    'peripheral': {'address', 'mask'},
}
DIFF_FLAGS = bytes([0] + [1]*255)
HEX_MASK = bytes(0 if i == ord('?') else 255 for i in range(256))


def number(value, title='Value', maximum=0xffffffff):
    if isinstance(value, str):
        value = value.strip()
        try:
            value = int(value, 16 if value.lower().startswith('0x') else 10)
        except ValueError:
            raise ValueError(f'{title} must be a decimal or 0x number') from None
    if type(value) is not int or not 0 <= value <= maximum:
        raise ValueError(f'{title} must be between 0 and {maximum:,}')
    return value


def relative_file(name):
    if (not isinstance(name, str) or '\\' in name or ':' in name or '\0' in name
            or any(p in ('', '.', '..') for p in name.split('/'))):
        raise ValueError('Choose a relative file inside the checks directory')
    return name


def parse_suite(data):
    try:
        suite = json.loads(data.decode('utf-8-sig'))
    except (UnicodeError, json.JSONDecodeError, RecursionError) as error:
        raise ValueError(f'Invalid suite JSON. {error}') from None
    if not isinstance(suite, dict) or type(suite.get('version')) is not int or suite['version'] != 1:
        raise ValueError('Expected a verification suite with version 1')
    if not isinstance(suite.get('name'), str) or not suite['name'].strip():
        raise ValueError('Give the suite a name')
    entries = suite.get('checks')
    if not isinstance(entries, list) or len(entries) > MAX_CHECKS:
        raise ValueError(f'Provide a checks array with up to {MAX_CHECKS} checks')
    for i, row in enumerate(entries, 1):
        if not isinstance(row, dict) or not isinstance(row.get('name'), str) or not row['name'].strip():
            raise ValueError(f'Check {i} needs a name')
        if type(row.get('enabled', True)) is not bool:
            raise ValueError(f'Check {i} needs a boolean enabled flag')
        if 'file' in row:
            relative_file(row['file'])
    return suite


def hex_bytes(text, wildcards=True):
    """Parse whole bytes, with a mask of zero at ignored positions."""
    if not isinstance(text, str):
        raise ValueError('Enter hexadecimal bytes')
    compact = ''.join(re.sub(r'#[^\n]*', '', text).split())
    if not compact or len(compact) > MAX_REGION*2 or len(compact) % 2:
        raise ValueError('Enter complete hex bytes, for example AA 55 ?? FF')
    if '?' not in compact:
        try:
            values = bytes.fromhex(compact)
        except ValueError:
            raise ValueError('Invalid hex byte') from None
        return values, b'\xff' * len(values)
    # Translate each pair without constructing a regex match stack per byte.
    if not wildcards or not re.fullmatch(r'[0-9A-Fa-f?]+', compact):
        raise ValueError('Use ?? only in place of a whole expected byte')
    mask = compact.encode().translate(HEX_MASK)
    if mask[::2] != mask[1::2]:
        raise ValueError('Use ?? only in place of a whole expected byte')
    return bytes.fromhex(compact.replace('?', '0')), mask[::2]


def pattern(row, read_file):
    fmt = row.get('format', 'hex')
    if ('file' in row) == ('expected' in row):
        raise ValueError('Choose one expected file or inline pattern')
    if 'file' in row:
        raw = read_file(relative_file(row['file']))
        if fmt == 'binary':
            if not 0 < len(raw) <= MAX_REGION:
                raise ValueError('Expected a nonempty binary file up to 4 MiB')
            return raw, b'\xff' * len(raw)
        text = raw.decode('utf-8')
    else:
        text = row['expected']
    if fmt == 'hex':
        return hex_bytes(text)
    if fmt == 'text' and isinstance(text, str):
        raw = text.encode('utf-8')
        if not 0 < len(raw) <= MAX_REGION:
            raise ValueError('Expected nonempty UTF-8 text up to 4 MiB')
        return raw, b'\xff' * len(raw)
    raise ValueError('Choose hex, text or a binary file')


def memory_range(row, objects, size=None):
    if ('address' in row) == ('symbol' in row):
        raise ValueError('Choose one start address or ELF global variable')
    limit = 0
    if 'symbol' in row:
        name = row['symbol']
        if not isinstance(name, str) or name not in objects:
            raise ValueError(f'Global variable {name!s} unavailable in the loaded ELF')
        address, limit = objects[name]
    else:
        address = number(row['address'], 'Start address')
    if 'length' in row and 'end' in row:
        raise ValueError('Provide a length or an inclusive end address')
    if 'end' in row:
        length = number(row['end'], 'End address') - address + 1
    elif 'length' in row:
        length = number(row['length'], 'Length')
    else:
        length = limit if row.get('repeat') and limit else size or limit
    if not 0 < length <= MAX_REGION or address + length > 2**32:
        raise ValueError('Choose a valid memory region of 1 byte to 4 MiB')
    if limit and length > limit:
        raise ValueError(f'Region exceeds the {limit:,}-byte variable')
    return address, length


def masked(data, mask):
    return (int.from_bytes(data, 'little') & int.from_bytes(mask, 'little')).to_bytes(len(data), 'little')


def prepare_memory(row, objects, read_file):
    expected, mask = pattern(row, read_file)
    address, length = memory_range(row, objects, len(expected))
    if type(row.get('repeat', False)) is not bool:
        raise ValueError('Repeat must be true or false')
    if length != len(expected) and (not row.get('repeat') or length % len(expected)):
        raise ValueError(f'Expected {len(expected):,} bytes for a {length:,}-byte region. '
                         'Use an exact length or repeat a whole pattern.')
    if 'mask' in row:
        bits, _ = hex_bytes(row['mask'], False)
        if len(bits) == 1:
            bits *= len(mask)
        if len(bits) != len(mask):
            raise ValueError('Use one mask byte or one per pattern byte')
        mask = masked(mask, bits)
    if not any(mask):
        raise ValueError('The mask ignores every byte')
    count = length // len(expected)
    return address, expected * count, mask * count


def read_region(sim, address, length):
    t = sim.project.target
    ranges = [(t.ram_base, t.ram_end), (t.flash_base, t.flash_end)]
    if sim.project.startup in ('rom', 'sdk'):
        rom = t.native_id == 1 and sim.project.startup == 'rom'
        ranges.append((0, 0x8000 if rom else 0x4000))
        if rom:
            ranges.extend((base, base + t.flash_size) for base in (0x14000000, 0x1c000000))
            ranges.append((0x50100000, 0x50101000))
    if not any(start <= address and address + length <= end for start, end in ranges):
        raise ValueError('Range must fit in one readable SRAM, flash or ROM region')
    return b''.join(sim.engine.peek(address+i, min(65536, length-i)) for i in range(0, length, 65536))


@dataclass(frozen=True)
class MemoryComparison:
    address: int
    expected: bytes
    actual: bytes
    mask: bytes
    differences: bytes

    @classmethod
    def compare(cls, address, expected, actual, mask):
        if len(actual) != len(expected):
            raise ValueError('Incomplete memory read')
        xor = int.from_bytes(actual, 'little') ^ int.from_bytes(expected, 'little')
        changed = masked(xor.to_bytes(len(actual), 'little'), mask)
        return cls(address, expected, actual, mask, changed.translate(DIFF_FLAGS))

    @property
    def mismatches(self):
        return self.differences.count(1)

    @property
    def ignored(self):
        return self.mask.count(0)

    def stats(self):
        ignored, failed = self.ignored, self.mismatches
        compared = len(self.actual) - ignored
        return dict(address=f'0x{self.address:08X}', length=len(self.actual), compared=compared,
                    ignored=ignored, matched=compared-failed, mismatches=failed,
                    percent=100*(compared-failed)/compared)

    def offsets(self):
        pos = self.differences.find(b'\1')
        while pos >= 0:
            yield pos
            pos = self.differences.find(b'\1', pos+1)

    def detail(self, i):
        expected, actual, mask = self.expected[i], self.actual[i], self.mask[i]
        return dict(address=f'0x{self.address + i:08X}', offset=i, expected=f'{expected:02X}',
                    actual=f'{actual:02X}', mask=f'{mask:02X}', xor=f'{(actual ^ expected) & mask:02X}')


@dataclass(frozen=True)
class Result:
    name: str
    status: str
    location: str
    expected: str = ''
    actual: str = ''
    memory: MemoryComparison | None = None
    error: str = ''
    mask: str = ''


@dataclass(frozen=True)
class Report:
    suite: str
    board: str
    instructions: int
    time_ns: int
    core: int
    pc: int
    results: tuple[Result | None, ...]


def check_location(row):
    kind = row.get('type')
    if kind == 'memory' and 'symbol' in row:
        return str(row['symbol'])
    if kind == 'cpu':
        return f"CPU{row.get('core', '?')} · {row.get('register', '?')}"
    if kind == 'gpio':
        return f"GP{row.get('pin', '?')} · {row.get('field', 'input')}"
    address = row.get('address', '?')
    return f'0x{address:08X}' if type(address) is int else str(address)


def gpio_value(row, state, target):
    field = row.get('field', 'input')
    pin = number(row.get('pin'), 'GPIO pin', target.gpio_count-1)
    if field not in GPIO_FIELDS or row.get('expected') not in GPIO_FIELDS[field]:
        raise ValueError('Invalid GPIO field or expected level')
    if field == 'input':
        return state.pin(pin).name
    if field == 'direction':
        return 'OUT' if state.gpio_oe & (1 << pin) else 'IN'
    return 'HIGH' if state.gpio_out & (1 << pin) else 'LOW'


def register_value(row, sim, cores):
    if row['type'] == 'peripheral':
        address = number(row.get('address'), 'Register address')
        if address % 4 or not (0x40000000 <= address < 0x60000000 or 0xd0000000 <= address < 0xf0000000):
            raise ValueError('Choose a 4-byte aligned peripheral register address')
        return int.from_bytes(sim.engine.peek(address, 4), 'little')
    index = number(row.get('core'), 'Core', len(cores.core)-1)
    core = cores.core[index]
    if not core.available or not core.launched:
        raise ValueError(f'Core {index} is unavailable or waiting for launch')
    reg = str(row.get('register', '')).upper()
    reg = {'SP':'R13', 'LR':'R14', 'PC':'R15'}.get(reg, reg)
    if reg in REGISTERS[:16]:
        return core.registers[int(reg[1:])]
    if reg in ('XPSR', 'MSP', 'PSP', 'CONTROL', 'PRIMASK'):
        return getattr(core, reg.lower())
    raise ValueError('Unknown CPU register')


def check_fields(row):
    kind = row.get('type')
    if not isinstance(kind, str) or kind not in FIELDS:
        raise ValueError('Choose memory, gpio, cpu or peripheral')
    unknown = row.keys() - FIELDS[kind] - {'name', 'enabled', 'type', 'expected'}
    if unknown:
        raise ValueError('Unknown check fields ' + ', '.join(sorted(unknown)))
    return kind


def verify(sim, suite, read_file):
    """One worker command, with no event draining, execution or live GUI reads."""
    state = sim.engine.snapshot()
    if not state.available or not state.loaded:
        raise ValueError('Load firmware before checking')
    cores = sim.engine.cores()
    objects = None
    remaining = MAX_TOTAL
    results = []
    for row in suite['checks']:
        if not row.get('enabled', True):
            results.append(None)
            continue
        name, location = row['name'], check_location(row)
        try:
            kind = check_fields(row)
            memory = None
            register_mask = ''
            if kind == 'memory':
                if 'symbol' in row and objects is None:
                    objects = data_objects(sim.image)
                address, values, mask = prepare_memory(row, objects, read_file)
                if len(values) > remaining:
                    raise ValueError('Split this suite into groups of up to 16 MiB')
                remaining -= len(values)
                data = read_region(sim, address, len(values))
                memory = MemoryComparison.compare(address, values, data, mask)
                failures = memory.mismatches
                passed = failures == 0
                expected = f'{len(values):,} bytes'
                actual = f'{failures:,} mismatches' if failures else f'{len(data)-memory.ignored:,} matched'
            elif kind == 'gpio':
                actual = gpio_value(row, state, sim.project.target)
                expected = row['expected']
                passed = actual == expected
            else:
                value = register_value(row, sim, cores)
                bits = number(row.get('mask', 0xffffffff), 'Mask')
                if not bits:
                    raise ValueError('The mask ignores every bit')
                wanted = number(row.get('expected'), 'Expected value')
                passed = not ((value ^ wanted) & bits)
                expected, actual = f'0x{wanted:08X}', f'0x{value:08X}'
                if 'mask' in row:
                    register_mask = f'0x{bits:08X}'
            results.append(Result(name, 'Passed' if passed else 'Failed', location, expected,
                                  actual, memory, mask=register_mask))
        except (KeyError, OSError, TypeError, ValueError, RuntimeError) as error:
            results.append(Result(name, 'Error', location, error=str(error)))
    core = cores.active_core
    return Report(suite['name'], sim.project.board, state.instructions, state.time_ns,
                  core, cores.core[core].registers[15], tuple(results))


def capture(sim, row, read_file):
    """Capture a region even if the reference is missing but its size is explicit."""
    objects = data_objects(sim.image) if 'symbol' in row else {}
    if 'length' in row or 'end' in row or not ('file' in row or 'expected' in row):
        address, length = memory_range(row, objects)
    else:
        address, length = memory_range(row, objects, len(pattern(row, read_file)[0]))
    return read_region(sim, address, length)


def export_report(path, report):
    """Stream mismatch rows so a large failed comparison needs no extra table."""
    from .sd_storage import staged
    path = Path(path)
    meta = dict(suite=report.suite, board=report.board, instructions=report.instructions,
                time_ns=report.time_ns, core=report.core, pc=f'0x{report.pc:08X}')
    results = [r for r in report.results if r]
    with staged(path) as tmp, tmp.open('w', encoding='utf-8', newline='') as stream:
        if path.suffix.lower() == '.csv':
            writer = csv.writer(stream)
            writer.writerow([*meta, 'name', 'location', 'status', 'expected', 'actual', 'error',
                             'address', 'offset', 'mask', 'xor'])
            for r in results:
                prefix = [*meta.values(), r.name, r.location, r.status]
                writer.writerow([*prefix, r.expected, r.actual, r.error,
                                 f'0x{r.memory.address:08X}' if r.memory else '', '', r.mask, ''])
                if r.memory:
                    for i in r.memory.offsets():
                        d = r.memory.detail(i)
                        writer.writerow([*prefix, d['expected'], d['actual'], '', d['address'],
                                         d['offset'], d['mask'], d['xor']])
            return
        stream.write(json.dumps(meta)[:-1] + ', "checks": [')
        for index, r in enumerate(results):
            if index:
                stream.write(',')
            row = dict(name=r.name, location=r.location, status=r.status, expected=r.expected,
                       actual=r.actual, error=r.error)
            if r.mask:
                row['mask'] = r.mask
            if r.memory:
                row.update(r.memory.stats())
            stream.write('\n' + json.dumps(row)[:-1] + ', "differences": [')
            if r.memory:
                for j, i in enumerate(r.memory.offsets()):
                    if j:
                        stream.write(',')
                    stream.write(json.dumps(r.memory.detail(i)))
            stream.write(']}')
        stream.write('\n]}\n')
