"""Runner widget catalog and portable, data-only dashboard layouts."""
from copy import deepcopy
from uuid import uuid4

# Title, preferred height, column span, help.
CATALOG = {
    'cpu': ('CPU registers', 356, 1, 'Registers and condition flags. Follow CPU selects the core that executed most recently. Changing this view never schedules a core.'),
    'assembly': ('Assembly', 356, 1, 'Follow PC or type an even instruction address. Hover to see the machine code. Double-click a row to toggle an address breakpoint.'),
    'source': ('Source code', 356, 1, 'Read-only view of the loaded program. F7 builds C with line mappings. For Python choose Run → Load Python tracing firmware, then upload with F7.'),
    'irq': ('Interrupts', 280, 1, 'Inspect enabled, pending and active interrupts for either core.'),
    'breakpoints': ('Breakpoints', 250, 1, 'Enter an address or ELF function. Activate a listed breakpoint to remove it.'),
    'memory': ('Memory', 314, 1, 'Enter a hex or decimal address. SP and PC follow the selected core. Duplicate this card to watch another location. Amber marks changed bytes.'),
    'verification': ('Verification', 604, 2, 'Pause, step or stop at a breakpoint, then press Check now to compare memory, GPIO, CPU and peripheral registers. Create checks here or load a JSON suite. Ctrl+S keeps the suite and expected files in checks/.'),
    'stack': ('Stack', 314, 1, 'Center a little-endian memory view on the current stack pointer. The view stops at the SRAM boundary.'),
    'gpio': ('GPIO monitor', 314, 1, 'Filter by pin number or range. Input shows the sampled pin, Out shows the output latch. Z means floating and X means contention.'),
    'dma': ('DMA channels', 334, 2, 'Watch read and write pointers and remaining transfers. Filter by channel, e.g. 0,2-5.'),
    'dma_detail': ('DMA details', 480, 2, 'Select a channel for request, ring, chaining and interrupt details.'),
    'pio': ('PIO', 570, 2, 'Choose a PIO block and state machine. Inspection never consumes FIFO data.'),
    'adc': ('ADC inputs', 410, 1, 'Adjust the simulated ADC inputs. The controls share the same chip as the circuit.'),
    'pwm': ('PWM', 314, 1, 'Frequency and duty cycles by slice. Filter using a comma-separated list of slice numbers.'),
    'cores': ('Core overview', 560, 2, 'Launch state, registers, synchronization and core-specific details.'),
    'fifo': ('Inter-core FIFO', 205, 1, 'The two receive queues, in order. Viewing a queue never pops a value.'),
    'locks': ('Spinlocks', 205, 1, 'Currently held spinlocks and their owning cores. Reading this view does not acquire locks.'),
    'circuit': ('Live circuit', 410, 2, 'Interactive inputs and read-only wiring. Edit the design in Circuit.'),
    'serial': ('Serial terminal', 310, 1, 'UART output and shared UART0 input. Select UART1 for a read-only monitor.'),
    'logic': ('Logic analyzer', 430, 3, 'Inspect GPIO transitions and timing. Select channels above the trace.'),
    'plot': ('Serial plotter', 410, 2, 'Plot numeric samples from the selected UART.'),
    'bus': ('Bus inspector', 420, 2, 'Inspect captured I²C and SPI transactions. Type to filter.'),
    'sdcard': ('SD Card', 538, 2, 'Inspect SPI storage. Eject to change files or raw sectors. Reinsert and initialize from firmware. Save the project to retain temporary images.'),
    'files': ('Pico files', 490, 2, 'Manage the MicroPython filesystem using the UART REPL.'),
    'tools': ('Chip inspector', 410, 1, 'Switch between the original detailed inspectors or detach an individual tool.'),
    'output': ('Output tools', 350, 3, 'Tabbed serial, plots, bus traffic and device files.'),
}
# Tools which own interactive state are moved, never cloned.
SHARED = {'circuit', 'tools', 'output', 'adc', 'files', 'plot', 'serial'}
TAB_TOOLS = {'adc': 'io', 'files': 'files', 'plot': 'plot', 'serial': 'serial'}


def preset(name):
    def pair(kind, **options):
        return [dict(kind=kind, title=f'{CATALOG[kind][0]} · {i}', options=dict(core=i, **options)) for i in range(2)]

    def memory(title, address):
        return dict(kind='memory', title=title, options=dict(address=address))

    presets = {
        'General debugging': ['source', 'assembly', 'cpu', 'memory', 'stack', 'gpio', 'circuit', 'tools', 'output'],
        'Multicore': [*pair('cpu'), 'fifo', *pair('assembly'), 'locks', *pair('stack'), memory('Shared SRAM', '0x20000000')],
        'Circuit monitoring': ['circuit', 'gpio', 'logic', 'adc', 'pwm', 'serial'],
        'Memory debugging': ['cpu', 'stack', memory('SRAM', '0x20000000'), memory('Flash', '0x10000000'), 'assembly', 'source'],
        'GPIO monitoring': ['gpio'],
        'DMA & PIO': [dict(kind='dma', span=3), memory('Source', '0x20000000'), memory('Destination', '0x20000100'),
                      dict(kind='dma', span=1, options=dict(filter='0')), 'pio', 'gpio'],
        'MicroPython': ['source', 'serial', 'gpio', 'circuit', 'memory', 'files'],
        'SD storage': ['sdcard', 'serial', 'circuit', 'bus', 'adc'],
        'Verification': ['verification', 'cpu', 'memory', 'gpio', 'source', 'assembly'],
        'Empty': [],
    }
    if name is None:
        return tuple(presets)
    return validate(dict(version=1, name=name, widgets=[dict(kind=x) if isinstance(x, str) else x for x in presets[name]]))


def validate(data):
    """Validate the entire layout before replacing any live widgets."""
    if not isinstance(data, dict) or data.get('version') != 1 or not isinstance(data.get('widgets'), list):
        raise ValueError('Expected a PicoWorkbench layout, version 1')
    if len(data['widgets']) > 128:
        raise ValueError('A layout can contain up to 128 widgets')
    result = dict(version=1, name=str(data.get('name', 'Custom'))[:70], locked=data.get('locked') is True,
                  scroll=bounded(data.get('scroll'), 0, 0, 500000), widgets=[])
    ids, shared = set(), set()
    for entry in data['widgets']:
        if not isinstance(entry, dict) or not isinstance(entry.get('kind'), str) or entry['kind'] not in CATALOG:
            raise ValueError('Unknown widget type')
        kind = entry['kind']
        if kind in shared:
            raise ValueError('Duplicate shared tool')
        if kind in SHARED:
            shared.add(kind)
        title, height, span, _ = CATALOG[kind]
        uid = entry.get('id')
        if not isinstance(uid, str) or not uid or len(uid) > 64 or uid in ids:
            uid = uuid4().hex
        ids.add(uid)
        options = entry.get('options', {})
        if not isinstance(options, dict):
            raise ValueError('Invalid widget options')
        clean = {}
        for key, value in options.items():
            if key in ('address', 'filter', 'pins', 'card') and isinstance(value, str):
                clean[key] = value[:256]
            if key == 'suite' and kind == 'verification' and isinstance(value, str):
                if (len(value) <= 255 and value.lower().endswith('.json')
                        and not any(c in value for c in '/\\:\0')):
                    clean[key] = value
            if key in ('core', 'mode', 'format', 'length', 'width', 'block', 'machine', 'channel', 'uart') and type(value) is int:
                clean[key] = bounded(value, 0, 0, 63)
            if key == 'sector':
                clean[key] = bounded(value, 0, 0, 8388607)
            if key == 'tab':
                clean[key] = bounded(value, 0, 0, 3)
            if key == 'follow' and type(value) is bool:
                clean[key] = value
        result['widgets'].append(dict(id=uid, kind=kind, options=clean, title=str(entry.get('title') or title)[:80],
            height=bounded(entry.get('height'), height, 175, 1800), span=bounded(entry.get('span'), span, 1, 3),
            collapsed=entry.get('collapsed') is True, floating=entry.get('floating') is True,
            geometry=str(entry.get('geometry', ''))[:512]))
    return result


def bounded(value, default, low, high):
    return min(high, max(low, value)) if type(value) is int else default


def widget_spec(kind, copy=None):
    spec = deepcopy(copy) if copy else dict(kind=kind)
    for key in ('id', 'geometry', 'floating', 'collapsed'):
        spec.pop(key, None)
    return validate(dict(version=1, widgets=[spec]))['widgets'][0]
