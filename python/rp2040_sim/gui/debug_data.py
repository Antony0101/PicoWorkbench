"""Read-only, frame-coherent debugger data. All engine access stays on the worker."""
import gzip
import hashlib
from importlib.resources import files
import json
import re


def trace_profile(target):
    resources = files('rp2040_sim').joinpath('assets')
    name = f'trace-{target.board}'
    meta = json.loads(resources.joinpath(name + '.json').read_text())
    image = gzip.decompress(resources.joinpath(name + '.uf2.gz').read_bytes())
    address = meta['address']
    if (meta['board'] != target.board or not target.ram_base <= address <= target.ram_end - 4
            or hashlib.sha256(image).hexdigest() != meta['sha256']):
        raise ValueError('Python tracing profile does not match this board')
    return image, address


def python_location(transfer, engine, address):
    if not transfer:
        return 0, ''
    if transfer.stderr:
        frames = re.findall(rb'File "<stdin>", line (\d{1,6})', transfer.stderr)
        return (int(frames[-1]), 'Traceback') if frames else (0, '')
    if address and transfer.phase == 'execute' and transfer.ack == b'OK' and not transfer.eot_count:
        try:
            return int.from_bytes(engine.peek(address, 4), 'little'), 'Live Python'
        except (ValueError, RuntimeError):
            pass
    return 0, ''


def read_regions(sim, state, cores, last_core, specs):
    """Resolve register-relative addresses and deduplicate identical memory reads."""
    target = sim.project.target
    cache = {}
    results = {}
    for spec in specs:
        mode, address, length, index = spec
        try:
            if not state.loaded or not state.available:
                raise ValueError('Load firmware to inspect memory')
            if mode != 'fixed':
                core = cores.core[last_core if index == -1 else index]
                if not core.launched:
                    raise ValueError('Core is waiting for launch')
                address = core.registers[15] & ~1 if mode == 'pc' else core.registers[13]
                if mode == 'stack' and target.ram_base < address <= target.ram_end:
                    address = max(target.ram_base, min(address - length // 2, target.ram_end - length))
            if not 0 <= address < 2**32 or not 1 <= length <= 4096:
                raise ValueError('Invalid memory range')
            if target.flash_base <= address < target.flash_end:
                length = min(length, target.flash_end - address)
            elif target.ram_base <= address < target.ram_end:
                length = min(length, target.ram_end - address)
            elif address < 0x8000 and sim.project.startup in ('sdk', 'rom'):
                end = 0x8000 if target.native_id == 1 and sim.project.startup == 'rom' else 0x4000
                length = min(length, end - address)
            elif not (target.native_id == 1 and sim.project.startup == 'rom' and
                      any(base <= address < base + target.flash_size for base in (0x14000000, 0x1c000000))):
                length = 4  # MMIO debug reads are single aligned words.
            key = address, length
            if key not in cache:
                cache[key] = sim.engine.peek(address, length)
            results[spec] = address, cache[key], ''
        except (ValueError, RuntimeError, IndexError) as error:
            results[spec] = address, b'', str(error)
    return results
