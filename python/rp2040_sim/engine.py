"""Owned, single-threaded interface to the native hardware engine."""
from dataclasses import dataclass
from enum import IntEnum
from pathlib import Path

# Load Unicorn from the active Python environment before the linked extension.
# Editable installs cannot use the extension's site-packages-relative RUNPATH.
import unicorn as _unicorn

from ._native import ffi, lib
from .targets import resolve_target


@dataclass(frozen=True)
class Capabilities:
    target_id: int
    execution_supported: bool
    flash_base: int
    flash_size: int
    ram_base: int
    ram_size: int
    gpio_count: int
    core_count: int
    irq_count: int
    irq_bank_count: int
    pwm_slice_count: int
    pio_count: int
    pio_sm_count: int
    dma_channel_count: int
    dma_irq_count: int
    timer_count: int
    clock_max_hz: int

    @classmethod
    def for_target(cls, target):
        out = ffi.new('sim_capabilities_t *')
        if lib.sim_get_target_capabilities(target.native_id, out, ffi.sizeof('sim_capabilities_t')):
            raise SimulationError('Native target capabilities unavailable; rebuild the package')
        if out.version != 1 or out.struct_size != ffi.sizeof('sim_capabilities_t'):
            raise SimulationError('Native capabilities version mismatch; rebuild the package')
        values = {key: int(getattr(out, key)) for key in cls.__dataclass_fields__}
        values['execution_supported'] = bool(values['execution_supported'])
        result = cls(**values)
        pairs = {'target_id': 'native_id', 'flash_base': 'flash_base', 'flash_size': 'flash_size',
                 'ram_base': 'ram_base', 'ram_size': 'ram_size', 'gpio_count': 'gpio_count',
                 'core_count': 'core_count', 'irq_count': 'irq_count', 'irq_bank_count': 'irq_banks',
                 'pwm_slice_count': 'pwm_slices', 'pio_count': 'pio_blocks', 'pio_sm_count': 'pio_sms',
                 'dma_channel_count': 'dma_channels', 'dma_irq_count': 'dma_irq_count',
                 'timer_count': 'timer_count', 'clock_max_hz': 'max_clock_hz',
                 'execution_supported': 'execution_supported'}
        if any(getattr(result, native) != getattr(target, python) for native, python in pairs.items()):
            raise SimulationError('Python/native target descriptions disagree; rebuild the package')
        return result


class Stop(IntEnum):
    BUDGET = 0
    DEADLINE = 1
    BREAKPOINT = 2
    IDLE = 3
    FAULT = 4
    NO_IMAGE = 5
    DEVICE_REQUEST = 6


class Drive(IntEnum):
    LOW = 0
    HIGH = 1
    FLOATING = 2
    CONFLICT = 3
    PULL_LOW = 4
    PULL_HIGH = 5


@dataclass(frozen=True)
class Event:
    time_ns: int
    sequence: int
    kind: int
    source: int
    value: int


@dataclass(frozen=True)
class DeviceRequest:
    id: int
    time_ns: int
    bus: int
    controller: int
    target: int
    value: int
    flags: int


@dataclass(frozen=True)
class Snapshot:
    time_ns: int
    instructions: int
    dropped_events: int
    registers: tuple[int, ...]
    xpsr: int
    gpio_out: int
    gpio_oe: int
    gpio_in: int
    gpio_floating: int
    gpio_conflict: int
    clock_hz: int
    stop: Stop
    loaded: bool
    pwm: tuple[tuple[int, ...], ...]
    available: bool = True

    pwm_available: bool = True

    def pin(self, pin: int) -> Drive:
        if self.gpio_conflict & (1 << pin):
            return Drive.CONFLICT
        if self.gpio_floating & (1 << pin):
            return Drive.FLOATING
        return Drive.HIGH if self.gpio_in & (1 << pin) else Drive.LOW


class SimulationError(RuntimeError):
    pass


@dataclass(frozen=True)
class PioStateMachine:
    enabled: bool
    pc: int
    x: int
    y: int
    isr: int
    osr: int
    in_count: int
    out_count: int
    clkdiv: int
    execctrl: int
    shiftctrl: int
    pinctrl: int
    delay: int
    stalled: int
    exec_pending: bool
    tx: tuple[int, ...]
    rx: tuple[int, ...]


@dataclass(frozen=True)
class PioSnapshot:
    irq: int
    fdebug: int
    out: int
    oe: int
    instructions: tuple[int, ...]
    sm: tuple[PioStateMachine, ...]
    available: bool = True
    gpio_base: int = 0
    pio_version: int = 0


@dataclass(frozen=True)
class DmaChannel:
    read_addr: int
    write_addr: int
    remaining: int
    reload: int
    ctrl: int
    waiting: bool
    rp2350: bool = False

    @property
    def busy(self) -> bool:
        return bool(self.ctrl & (1 << (26 if self.rp2350 else 24)))


@dataclass(frozen=True)
class DmaSnapshot:
    intr: int
    inte: tuple[int, ...]
    intf: tuple[int, ...]
    ints: tuple[int, ...]
    timers: tuple[int, ...]
    channels: tuple[DmaChannel, ...]
    available: bool = True
    rp2350: bool = False


@dataclass(frozen=True)
class MpuRegion:
    rbar: int
    rlar: int

    @property
    def enabled(self) -> bool:
        return bool(self.rlar & 1)

    @property
    def base(self) -> int:
        return self.rbar & ~31

    @property
    def limit(self) -> int:
        return self.rlar | 31

    @property
    def read_only(self) -> bool:
        return bool(self.rbar & 4)

    @property
    def execute_never(self) -> bool:
        return bool(self.rbar & 1)


@dataclass(frozen=True)
class MpuSnapshot:
    ctrl: int
    rnr: int
    mair: tuple[int, ...]
    regions: tuple[MpuRegion, ...]
    cfsr: int
    mmfar: int
    hfsr: int
    shcsr: int
    available: bool = True

    @property
    def enabled(self) -> bool:
        return bool(self.ctrl & 1)


@dataclass(frozen=True)
class FaultSnapshot:
    cfsr: int
    hfsr: int
    mmfar: int
    bfar: int
    shcsr: int
    available: bool = True


@dataclass(frozen=True)
class SecurityBank:
    msp: int
    psp: int
    msplim: int
    psplim: int
    control: int
    primask: int
    basepri: int
    faultmask: int
    vtor: int
    cpacr: int
    mpu: MpuSnapshot
    faults: FaultSnapshot


@dataclass(frozen=True)
class SecuritySnapshot:
    secure: bool
    sau_ctrl: int
    sau_rnr: int
    sau_regions: tuple[tuple[int, int], ...]
    nsacr: int
    sfsr: int
    sfar: int
    aircr: int
    itns: int
    banks: tuple[SecurityBank, ...]
    available: bool = True


@dataclass(frozen=True)
class CoreSnapshot:
    instructions: int
    launched: bool
    sleeping: int
    registers: tuple[int, ...]
    xpsr: int
    msp: int
    psp: int
    control: int
    primask: int
    nvic_enable: int
    nvic_pending: int
    irq_levels: int
    vtor: int
    scr: int
    systick_ctrl: int
    systick_load: int
    systick_value: int
    event_flag: bool
    fifo_status: int
    rx: tuple[int, ...]
    irq_banks: tuple[tuple[int, int, int, int], ...] = ()
    available: bool = True
    basepri: int = 0
    faultmask: int = 0
    msplim: int = 0
    psplim: int = 0
    fp_registers: tuple[int, ...] = ()
    fpscr: int = 0
    mpu: MpuSnapshot | None = None
    faults: FaultSnapshot | None = None
    security: SecuritySnapshot | None = None


@dataclass(frozen=True)
class CoresSnapshot:
    core: tuple[CoreSnapshot, ...]
    spinlocks: int
    spinlock_owner: tuple[int, ...]
    boot_stage: int
    proc1_off: bool
    next_core: int
    active_core: int
    available: bool = True
    doorbells: tuple[int, ...] = (0, 0)


class Engine:
    def __init__(self, clock_hz: int = 1_000_000, *, board=None, arm_profile=None, target=None):
        if lib.sim_abi_version() != 1:
            raise SimulationError("Native ABI version mismatch; rebuild the package")
        self.target = resolve_target(target, board=board, arm_profile=arm_profile)
        self.capabilities = Capabilities.for_target(self.target)
        self.backend_identity = ffi.string(lib.sim_backend_identity()).decode('ascii')
        if (not isinstance(clock_hz, int) or isinstance(clock_hz, bool) or
                not 1000 <= clock_hz <= self.capabilities.clock_max_hz):
            raise ValueError(f"clock_hz must be between 1,000 and {self.capabilities.clock_max_hz:,}")
        handle = lib.sim_create_target(self.target.native_id, clock_hz)
        if handle == ffi.NULL:
            raise SimulationError(f"Could not create the native {self.target.display_name} engine")
        self._handle = ffi.gc(handle, lib.sim_destroy)

    @property
    def handle(self):
        if self._handle is None:
            raise SimulationError("Engine has been closed")
        return self._handle

    def close(self):
        if self._handle is not None:
            ffi.release(self._handle)
            self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _check(self, result):
        if result < 0:
            error = ffi.string(lib.sim_error(self.handle)).decode("utf-8", "replace")
            raise SimulationError(error or "Invalid operation, address, or queue capacity exceeded")
        return result

    @staticmethod
    def _snapshot_version(out):
        if out.version != 2 or out.struct_size != ffi.sizeof(out[0]):
            raise SimulationError('Native snapshot version mismatch; rebuild the package')

    def require_execution(self):
        self.handle
        if not self.capabilities.execution_supported:
            raise SimulationError(f'{self.target.display_name}: execution requires Phase 2; project editing is available')

    def load(self, image: bytes | str | Path, *, startup: str = "direct", bootrom=None, provenance=None):
        self.require_execution()
        if startup not in ("direct", "sdk", "rom"):
            raise ValueError("startup must be direct, sdk or rom")
        path = Path(image) if isinstance(image, (str, Path)) else None
        if path and path.stat().st_size > 64 * 1024 * 1024:
            raise ValueError('Firmware image exceeds 64 MiB input limit')
        data = path.read_bytes() if path else image
        if not isinstance(data, bytes):
            raise TypeError("image must be bytes or a filesystem path")
        from .images import validate_image
        rom = None
        try:
            if provenance is None and path:
                import json
                manifest_path = Path(str(path) + '.manifest.json')
                if manifest_path.is_file():
                    if manifest_path.stat().st_size > 20_000_000:
                        raise ValueError('Firmware manifest is too large')
                    provenance = json.loads(manifest_path.read_text())
            metadata = provenance.to_dict() if hasattr(provenance, 'to_dict') else provenance
            if metadata is not None:
                if not isinstance(metadata, dict):
                    raise ValueError('Invalid firmware manifest')
                import hashlib
                if 'elf_sha256' in metadata and metadata['elf_sha256'] != hashlib.sha256(data).hexdigest():
                    raise ValueError('Firmware no longer matches its build manifest')
                if metadata.get('rom_sha256') and startup != 'rom':
                    raise ValueError('Firmware ROM identity contradicts the selected startup')
                if metadata.get('schema') == 2 and startup == 'rom' and not metadata.get('rom_sha256'):
                    raise ValueError('Firmware manifest is missing its ROM identity')
            validate_image(data, target=self.target, provenance=metadata, startup=startup)
            if startup == 'rom':
                import hashlib
                from .images import bootrom as get_rom
                rom = get_rom(bootrom,target=self.target)
                if metadata and metadata.get('rom_sha256') and metadata['rom_sha256'] != hashlib.sha256(rom).hexdigest():
                    raise ValueError('Firmware ROM identity does not match the selected ROM')
        except ValueError as error:
            raise SimulationError(str(error)) from error
        if startup == "rom":
            from .images import elf_flash
            if data.startswith(b'\x7fELF'):
                try:
                    data = elf_flash(data, target=self.target)
                except ValueError as error:
                    raise SimulationError(str(error)) from error
            loader = lib.sim_load_uf2 if data.startswith(b'UF2\n') or (path and path.suffix.lower() == '.uf2') else lib.sim_load_flash
            self._check(loader(self.handle, data, len(data), rom, len(rom)))
        else:
            loader = lib.sim_load_elf_sdk if startup == "sdk" else lib.sim_load_elf
            self._check(loader(self.handle, data, len(data)))

    def reset(self):
        self.require_execution()
        self._check(lib.sim_reset(self.handle))

    def flash_image(self) -> bytes:
        self.require_execution()
        caps = self.capabilities
        return b''.join(self.peek(caps.flash_base + offset, min(65536, caps.flash_size - offset))
                        for offset in range(0, caps.flash_size, 65536))

    def snapshot(self) -> Snapshot:
        out = ffi.new("sim_snapshot_v2_t *")
        self._check(lib.sim_snapshot_v2(self.handle, out, ffi.sizeof('sim_snapshot_v2_t')))
        self._snapshot_version(out)
        pwm = []
        pwm_available = True
        for index in range(self.capabilities.pwm_slice_count):
            item = ffi.new('sim_pwm_snapshot_v2_t *')
            self._check(lib.sim_pwm_snapshot_v2(self.handle, index, item, ffi.sizeof('sim_pwm_snapshot_v2_t')))
            self._snapshot_version(item)
            pwm.append((int(item.csr), int(item.div), int(item.cc), int(item.top)))
            pwm_available = pwm_available and bool(item.available)
        return Snapshot(
            int(out.time_ns), int(out.instructions), int(out.dropped_events),
            tuple(out.registers), int(out.xpsr), int(out.gpio_out), int(out.gpio_oe),
            int(out.gpio_in), int(out.gpio_floating), int(out.gpio_conflict),
            int(out.clock_hz), Stop(out.stop_reason), bool(out.loaded),
            tuple(pwm), bool(out.available), pwm_available,
        )

    def run(self, deadline_ns: int | None = None, budget: int = 10_000) -> Stop:
        self.require_execution()
        if not 0 <= budget <= 1_000_000:
            raise ValueError("Instruction budget must be between 0 and 1,000,000")
        deadline = (1 << 64) - 1 if deadline_ns is None else deadline_ns
        if not 0 <= deadline < 1 << 64:
            raise ValueError("Deadline must fit in an unsigned 64-bit timestamp")
        reason = Stop(lib.sim_run_until(self.handle, deadline, budget))
        if reason == Stop.FAULT:
            raise SimulationError(ffi.string(lib.sim_error(self.handle)).decode())
        return reason

    def step(self) -> Stop:
        self.require_execution()
        reason = Stop(lib.sim_step(self.handle))
        if reason == Stop.FAULT:
            raise SimulationError(ffi.string(lib.sim_error(self.handle)).decode())
        return reason

    def pio(self, block: int = 0) -> PioSnapshot:
        if not isinstance(block, int) or isinstance(block, bool) or not 0 <= block < self.capabilities.pio_count:
            raise ValueError(f'PIO block must be between 0 and {self.capabilities.pio_count - 1}')
        wrapper = ffi.new('sim_pio_snapshot_v2_t *')
        self._check(lib.sim_pio_snapshot_v2(self.handle, block, wrapper, ffi.sizeof('sim_pio_snapshot_v2_t')))
        self._snapshot_version(wrapper)
        out = wrapper.state
        machines = tuple(PioStateMachine(
            bool(sm.enabled), int(sm.pc), int(sm.x), int(sm.y), int(sm.isr), int(sm.osr),
            int(sm.in_count), int(sm.out_count), int(sm.clkdiv), int(sm.execctrl),
            int(sm.shiftctrl), int(sm.pinctrl), int(sm.delay), int(sm.stalled), bool(sm.exec_pending),
            tuple(sm.tx)[:sm.tx_count], tuple(sm.rx)[:sm.rx_count],
        ) for sm in out.sm)
        return PioSnapshot(int(out.irq), int(out.fdebug), int(out.out), int(out.oe),
                           tuple(out.instructions), machines, bool(wrapper.available),
                           int.from_bytes(self.peek(0x50200168+block*0x100000), 'little') if self.target.native_id == 1 else 0,
                           1 if self.target.native_id == 1 else 0)

    def dma(self) -> DmaSnapshot:
        if self.target.native_id == 1:
            channels = []
            irqs = []
            for index in range(self.capabilities.dma_channel_count):
                out = ffi.new('sim_dma_channel_snapshot_v2_t *')
                self._check(lib.sim_dma_channel_snapshot_v2(self.handle, index, out, ffi.sizeof('sim_dma_channel_snapshot_v2_t')))
                self._snapshot_version(out)
                c = out.state
                channels.append(DmaChannel(c.read_addr, c.write_addr, c.remaining, c.reload, c.ctrl, bool(c.waiting), True))
            for index in range(self.capabilities.dma_irq_count):
                out = ffi.new('sim_dma_irq_snapshot_v2_t *')
                self._check(lib.sim_dma_irq_snapshot_v2(self.handle, index, out, ffi.sizeof('sim_dma_irq_snapshot_v2_t')))
                self._snapshot_version(out)
                irqs.append((out.inte, out.intf, out.ints))
            timers = tuple(int.from_bytes(self.peek(0x50000440+4*i), 'little') for i in range(4))
            return DmaSnapshot(int(out.intr), tuple(i[0] for i in irqs), tuple(i[1] for i in irqs),
                               tuple(i[2] for i in irqs), timers, tuple(channels), bool(out.available), True)
        out = ffi.new("sim_dma_snapshot_t *")
        self._check(lib.sim_dma_snapshot(self.handle, out))
        channels = tuple(DmaChannel(int(c.read_addr), int(c.write_addr), int(c.remaining),
                                    int(c.reload), int(c.ctrl), bool(c.waiting)) for c in out.channels)
        return DmaSnapshot(int(out.intr), tuple(out.inte), tuple(out.intf), tuple(out.ints),
                           tuple(out.timers), channels)

    def security(self, core: int = 0) -> SecuritySnapshot:
        if not 0<=core<self.capabilities.core_count:
            raise ValueError('Security core is outside target capabilities')
        out=ffi.new('sim_security_snapshot_v2_t *')
        self._check(lib.sim_security_snapshot_v2(self.handle,core,out,ffi.sizeof('sim_security_snapshot_v2_t')))
        self._snapshot_version(out)
        banks=[]
        for b in out.bank:
            mpu=MpuSnapshot(int(b.mpu_ctrl),int(b.mpu_rnr),tuple(b.mair),
                tuple(MpuRegion(int(b.rbar[i]),int(b.rlar[i])) for i in range(8)),
                int(b.cfsr),int(b.mmfar),int(b.hfsr),int(b.shcsr),bool(out.available))
            faults=FaultSnapshot(int(b.cfsr),int(b.hfsr),int(b.mmfar),int(b.bfar),int(b.shcsr),bool(out.available))
            banks.append(SecurityBank(*(int(getattr(b,key)) for key in
                ('msp','psp','msplim','psplim','control','primask','basepri','faultmask','vtor','cpacr')),mpu,faults))
        return SecuritySnapshot(bool(out.secure),int(out.sau_ctrl),int(out.sau_rnr),
            tuple((int(out.sau_rbar[i]),int(out.sau_rlar[i])) for i in range(8)),int(out.nsacr),
            int(out.sfsr),int(out.sfar),int(out.aircr),int(out.itns[0])|(int(out.itns[1])<<32),tuple(banks),bool(out.available))

    def faults(self, core: int = 0) -> FaultSnapshot:
        if not 0 <= core < self.capabilities.core_count:
            raise ValueError('Fault core is outside target capabilities')
        out = ffi.new('sim_fault_snapshot_v2_t *')
        self._check(lib.sim_fault_snapshot_v2(self.handle, core, out, ffi.sizeof('sim_fault_snapshot_v2_t')))
        self._snapshot_version(out)
        return FaultSnapshot(int(out.cfsr), int(out.hfsr), int(out.mmfar), int(out.bfar),
                             int(out.shcsr), bool(out.available))

    def mpu(self, core: int = 0) -> MpuSnapshot:
        if not 0 <= core < self.capabilities.core_count:
            raise ValueError('Invalid MPU core index')
        out = ffi.new('sim_mpu_snapshot_v2_t *')
        self._check(lib.sim_mpu_snapshot_v2(self.handle, core, out, ffi.sizeof('sim_mpu_snapshot_v2_t')))
        self._snapshot_version(out)
        regions = tuple(MpuRegion(int(out.rbar[i]), int(out.rlar[i])) for i in range(out.region_count))
        return MpuSnapshot(int(out.ctrl), int(out.rnr), tuple(out.mair), regions,
                           int(out.cfsr), int(out.mmfar), int(out.hfsr), int(out.shcsr), bool(out.available))

    def cores(self) -> CoresSnapshot:
        def irq_banks(core):
            banks = []
            for bank in range(self.capabilities.irq_bank_count):
                out = ffi.new('sim_irq_bank_snapshot_v2_t *')
                self._check(lib.sim_irq_bank_snapshot_v2(self.handle, core, bank, out, ffi.sizeof('sim_irq_bank_snapshot_v2_t')))
                self._snapshot_version(out)
                banks.append((int(out.enabled), int(out.pending), int(out.active), int(out.levels)))
            return tuple(banks)

        if self.target.native_id == 1:
            cores = []
            for core in range(self.capabilities.core_count):
                state = ffi.new('sim_core_snapshot_v2_t *')
                self._check(lib.sim_core_snapshot_v2(self.handle, core, state, ffi.sizeof('sim_core_snapshot_v2_t')))
                self._snapshot_version(state)
                c = state.state
                banks = irq_banks(core)
                cores.append(CoreSnapshot(int(c.instructions), bool(c.launched), int(c.sleeping), tuple(c.registers),
                                          int(c.xpsr),int(c.msp),int(c.psp),int(c.control),int(c.primask),
                                          sum(b[0] << (32*i) for i,b in enumerate(banks)),
                                          sum(b[1] << (32*i) for i,b in enumerate(banks)),
                                          sum(b[3] << (32*i) for i,b in enumerate(banks)),
                                          int(c.vtor),int(c.scr),int(c.systick_ctrl),int(c.systick_load),int(c.systick_value),
                                          bool(c.event_flag),int(c.fifo_status),tuple(c.rx)[:c.rx_count],banks,bool(state.available),
                                          int(state.basepri), int(state.faultmask), int(state.msplim),
                                          int(state.psplim), tuple(state.fp_registers), int(state.fpscr), self.mpu(core), self.faults(core),self.security(core)))
            meta = ffi.new('sim_multicore_snapshot_v2_t *')
            self._check(lib.sim_multicore_snapshot_v2(self.handle, meta, ffi.sizeof('sim_multicore_snapshot_v2_t')))
            self._snapshot_version(meta)
            return CoresSnapshot(tuple(cores), int(meta.spinlocks), tuple(meta.spinlock_owner),
                                 int(meta.boot_stage), bool(meta.proc1_off), int(meta.next_core),
                                 int(meta.active_core), bool(meta.available), tuple(meta.doorbells))
        out = ffi.new("sim_cores_snapshot_t *")
        self._check(lib.sim_cores_snapshot(self.handle, out))
        cores = tuple(CoreSnapshot(
            int(c.instructions), bool(c.launched), int(c.sleeping), tuple(c.registers),
            int(c.xpsr), int(c.msp), int(c.psp), int(c.control), int(c.primask),
            int(c.nvic_enable), int(c.nvic_pending), int(c.irq_levels), int(c.vtor), int(c.scr),
            int(c.systick_ctrl), int(c.systick_load), int(c.systick_value), bool(c.event_flag),
            int(c.fifo_status), tuple(c.rx)[:c.rx_count],
            irq_banks(index),
        ) for index, c in enumerate(out.core))
        return CoresSnapshot(cores, int(out.spinlocks), tuple(out.spinlock_owner), int(out.boot_stage),
                             bool(out.proc1_off), int(out.next_core), int(out.active_core))

    def peek(self, address: int, length: int = 4) -> bytes:
        self.require_execution()
        if not 0 <= address <= 0xffffffff or not 1 <= length <= 65536:
            raise ValueError("Invalid memory address or length")
        buf = ffi.new("uint8_t[]", length)
        if lib.sim_peek_memory(self.handle, address, buf, length):
            raise SimulationError(f"Memory unavailable at 0x{address:08x} ({length} bytes)")
        return bytes(ffi.buffer(buf, length))

    def breakpoint(self, address: int, enabled: bool = True):
        self.require_execution()
        if not 0 <= address <= 0xffffffff:
            raise ValueError("Invalid breakpoint address")
        self._check(lib.sim_breakpoint(self.handle, address, enabled))

    def connect_gpio(self, pin: int, net: int):
        self.require_execution()
        self._check(lib.sim_connect_gpio(self.handle, pin, net))

    def gpio_revision(self, pin: int) -> int:
        return lib.sim_gpio_revision(self.handle, pin)

    def device_request(self) -> DeviceRequest | None:
        self.require_execution()
        out = ffi.new("sim_device_request_t *")
        if self._check(lib.sim_get_device_request(self.handle, out)) == 0:
            return None
        return DeviceRequest(int(out.id), int(out.time_ns), out.bus, out.controller,
                             out.target, out.value, out.flags)

    def complete_device(self, request: DeviceRequest, value: int, acknowledged: bool):
        self.require_execution()
        self._check(lib.sim_complete_device_request(self.handle, request.id, value, acknowledged))

    def gpio(self, pin: int, drive: Drive, time_ns: int | None = None):
        self.require_execution()
        when = self.snapshot().time_ns if time_ns is None else time_ns
        self._check(lib.sim_schedule_gpio(self.handle, when, pin, int(drive)))

    def uart(self, data: bytes, port: int = 0, time_ns: int | None = None):
        self.require_execution()
        when = self.snapshot().time_ns if time_ns is None else time_ns
        for byte in data:
            self._check(lib.sim_schedule_uart(self.handle, when, port, byte))

    def adc(self, channel: int, value: int, time_ns: int | None = None):
        self.require_execution()
        when = self.snapshot().time_ns if time_ns is None else time_ns
        self._check(lib.sim_schedule_adc(self.handle, when, channel, value))

    def events(self) -> list[Event]:
        buf = ffi.new("sim_event_t[]", 8192)
        count = lib.sim_drain_events(self.handle, buf, 8192)
        return [Event(int(e.time_ns), int(e.sequence), e.kind, e.source, e.value) for e in buf[0:count]]
