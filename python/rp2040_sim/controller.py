"""Headless application model, also used by the Qt simulation worker."""
from pathlib import Path
import hashlib
import json

from .engine import Drive, Engine, Event, Stop
from .components import RegisterSensor, SpiLoopback
from .oled import SSD1306
from .sdcard import SDCard
from .capture import BusCapture, BusExchange
from .project import Project


class Simulation:
    def __init__(self, project: Project | None = None):
        self.project = project or Project.demo()
        self.project.validate()
        self.engine = Engine(self.project.clock_hz, target=self.project.target)
        self.pressed: set[str] = set()
        self.recording: list[dict] = []
        self.image: bytes = b""
        self.provenance = None
        self.bus_capture = BusCapture()
        self._circuit()

    def close(self):
        self.engine.close()

    def _assert_target(self):
        """Mutable project metadata cannot retag an already-created engine."""
        if self.project.target != self.engine.target:
            raise ValueError('Changing project boards requires a new simulation')
        return self.engine.target

    def load(self, image: bytes | Path, *, startup: str | None = None, provenance=None):
        self._assert_target()
        data = image if isinstance(image, bytes) else image.read_bytes()
        mode = self.project.startup if startup is None else startup
        if self.project.target.native_id == 1 and mode == 'sdk' and provenance is None:
            from .sdk_projects import BuildManifest
            manifest_path = image if isinstance(image, Path) else self.project.resolve(self.project.firmware) if self.project.firmware else None
            if manifest_path:
                provenance = BuildManifest.load(manifest_path, target=self.project.target, startup=mode)
        self.engine.load(image, startup=mode, provenance=provenance, bootrom=self.project.resolve(self.project.bootrom) if self.project.bootrom else None)
        self.project.startup = mode
        self.image = data
        from copy import deepcopy
        self.provenance = deepcopy(provenance.to_dict() if hasattr(provenance, 'to_dict') else provenance)
        self.pressed.clear()
        self.recording.clear()
        self._circuit()

    def reset(self):
        self._assert_target()
        self.engine.reset()
        self.pressed.clear()
        self.recording.clear()
        self._circuit()

    def _circuit(self):
        self._assert_target()
        self.bus_capture.clear()
        self._bus_sequence = 0
        self.project.validate()
        self.groups = self.project.groups()
        self.pin_for_component = {}
        self.endpoint_pins = {}
        models = {'i2c_sensor': RegisterSensor, 'spi_loopback': SpiLoopback, 'ssd1306': SSD1306}
        self.devices = {c.id: models[c.kind]() for c in self.project.components if c.kind in models}
        root = self.project.path.parent if self.project.path else None
        self.cards = {c.id: SDCard(c.sd, root) for c in self.project.components if c.sd}
        self.devices.update(self.cards)
        for group in self.groups:
            pins = sorted(int(e.split("GP")[1]) for e in group if e.startswith("pico:GP"))
            if not pins:
                continue
            for pin in pins:
                if self.engine.capabilities.execution_supported:
                    self.engine.connect_gpio(pin, pins[0])
            for endpoint in group:
                self.endpoint_pins[endpoint] = pins
            for c in self.project.components:
                if c.id + ":signal" in group:
                    self.pin_for_component[c.id] = pins[0]
        if self.engine.capabilities.execution_supported:
            self._drive_components()

    def _drive_components(self):
        drives: dict[int, set[Drive]] = {}
        for c in self.project.components:
            if c.id not in self.pin_for_component:
                continue
            drive = (Drive.LOW if c.id in self.pressed else Drive.FLOATING) if c.kind == "button" else {
                "pullup": Drive.PULL_HIGH, "pulldown": Drive.PULL_LOW,
            }.get(c.kind, Drive.FLOATING)
            drives.setdefault(self.pin_for_component[c.id], set()).add(drive)
        for pin, values in sorted(drives.items()):
            if Drive.LOW in values and Drive.HIGH in values:
                drive = Drive.CONFLICT
            elif Drive.LOW in values:
                drive = Drive.LOW
            elif Drive.HIGH in values:
                drive = Drive.HIGH
            elif Drive.PULL_LOW in values and Drive.PULL_HIGH in values:
                # Both weak pulls cannot be represented by one drive; report this
                # explicitly rather than silently choosing one.
                raise ValueError(f"Opposing external pulls on GPIO{pin}")
            elif Drive.PULL_LOW in values:
                drive = Drive.PULL_LOW
            elif Drive.PULL_HIGH in values:
                drive = Drive.PULL_HIGH
            else:
                drive = Drive.FLOATING
            self.engine.gpio(pin, drive)

    def button(self, component: str, pressed: bool, record: bool = True):
        self._assert_target()
        self.engine.require_execution()
        if not any(c.id == component and c.kind == "button" for c in self.project.components):
            raise ValueError(f"Unknown button: {component}")
        if pressed:
            self.pressed.add(component)
        else:
            self.pressed.discard(component)
        self._drive_components()
        if record:
            self.recording.append({"time_ns": self.engine.snapshot().time_ns,
                                   "kind": "button", "component": component, "pressed": pressed})

    def uart(self, data: bytes, port: int = 0):
        self._assert_target()
        self.engine.uart(data, port)
        self.recording.append({"time_ns": self.engine.snapshot().time_ns,
                               "kind": "uart", "port": port, "hex": data.hex()})

    def adc(self, channel: int, value: int):
        self._assert_target()
        self.engine.adc(channel, value)
        self.recording.append({"time_ns": self.engine.snapshot().time_ns,
                               "kind": "adc", "channel": channel, "value": value})

    def gpio_input(self, pin: int, drive: Drive):
        self._assert_target()
        if not isinstance(pin, int) or isinstance(pin, bool) or not 0 <= pin < self.engine.capabilities.gpio_count:
            raise ValueError(f'GPIO input pin must be between 0 and {self.engine.capabilities.gpio_count - 1}')
        drive = Drive(drive)
        self.engine.gpio(pin, drive)
        self.recording.append({'time_ns': self.engine.snapshot().time_ns,
                               'kind': 'gpio', 'pin': pin, 'drive': int(drive)})

    def _device_response(self):
        request = self.engine.device_request()
        if request is None:
            raise RuntimeError("Engine stopped without a device request")
        candidates = []
        sd_bus = False
        state = self.engine.snapshot()
        for component in self.project.components:
            if (request.bus == 0 and component.kind not in ("i2c_sensor", "ssd1306")) or (request.bus == 1 and component.kind not in ("spi_loopback", "sdcard")):
                continue
            def pin(name):
                pins = self.endpoint_pins.get(component.id + ":" + name, [])
                return pins[0] if len(pins) == 1 else None

            def function(p, expected, *, need_input=True, need_output=True):
                base = 0x40028004 if self.engine.target.native_id == 1 else 0x40014004
                if p is None or int.from_bytes(self.engine.peek(base + p * 8), "little") & 31 != expected:
                    return False
                if self.engine.target.native_id == 1:
                    pad = int.from_bytes(self.engine.peek(0x40038004 + p * 4), 'little')
                    if pad & 0x100 or (need_output and pad & 0x80) or (need_input and not pad & 0x40):
                        return False
                return True

            if request.bus == 0:
                sda, scl = pin("sda"), pin("scl")
                if not (function(sda, 3) and function(scl, 3)):
                    continue
                if sda % 2 or scl % 2 != 1 or (sda // 2) % 2 != request.controller or (scl // 2) % 2 != request.controller:
                    continue
                if component.address != request.target:
                    continue
            else:
                mosi, miso, sck, cs = pin("mosi"), pin("miso"), pin("sck"), pin("cs")
                if not (function(mosi, 1, need_input=False) and function(miso, 1, need_output=False) and
                        function(sck, 1, need_input=False) and function(cs, 5, need_input=False)):
                    continue
                if not (mosi % 4 == 3 and miso % 4 == 0 and sck % 4 == 2):
                    continue
                if any((p // 8) % 2 != request.controller for p in (mosi, miso, sck)):
                    continue
                if self.engine.target.native_id == 1:
                    # CS is an output: its input buffer may be disabled.
                    # Use the mux/override output and OE, plus net conflicts,
                    # rather than GPIO_IN's input-enable-filtered readback.
                    status = int.from_bytes(self.engine.peek(0x40028000 + cs * 8), 'little')
                    if not status & (1 << 13) or (state.gpio_conflict | state.gpio_floating) & (1 << cs):
                        continue
                    active = not status & (1 << 9)
                else:
                    if state.pin(cs) not in (Drive.HIGH, Drive.LOW) or not state.gpio_oe & (1 << cs):
                        continue
                    active = state.pin(cs) == Drive.LOW
                if component.sd:
                    sd_bus = True
                    model = self.cards[component.id]
                    model.time = request.time_ns
                    active = model.select(self.engine.gpio_revision(cs), active)
                if not active:
                    continue
            candidates.append(component)
        result, ack, fault = 0xff if sd_bus else 0, sd_bus, ''
        try:
            if len(candidates) > 1:
                raise ValueError("Multiple external devices responded to the same bus transfer")
            if candidates:
                model = self.devices[candidates[0].id]
                ack = not (isinstance(model, SSD1306) and request.flags & 1)
                if ack:
                    result = model.exchange(request.value, request.flags)
            self.engine.complete_device(request, result, ack)
        except Exception as error:
            fault = str(error)
            raise
        finally:
            self._bus_sequence += 1
            self.bus_capture.append(BusExchange(self._bus_sequence, request.time_ns,
                'I2C' if request.bus == 0 else 'SPI', request.controller,
                request.target if request.bus == 0 else None,
                ','.join(c.id for c in candidates), request.value, result,
                request.flags, ack, fault))

    def run(self, deadline_ns=None, budget=10_000):
        self._assert_target()
        start = self.engine.snapshot().instructions
        while True:
            remaining = budget - (self.engine.snapshot().instructions - start)
            reason = self.engine.run(deadline_ns, max(0, remaining))
            if reason != Stop.DEVICE_REQUEST:
                return reason
            self._device_response()
            if remaining <= 0:
                return Stop.BUDGET

    def step(self):
        self._assert_target()
        reason = self.engine.step()
        if reason == Stop.DEVICE_REQUEST:
            self._device_response()
            return Stop.BUDGET
        return reason

    def export_recording(self, path: Path):
        self._assert_target()
        self.engine.require_execution()
        if any(card.host_modified for card in self.cards.values()):
            raise ValueError('Reset before recording after a host SD change')
        path.write_text(json.dumps({"schema": 2, "engine": "0.1.0", "startup": self._startup_identity(),
                                    "target": self._target_identity(),
                                    "firmware_sha256": hashlib.sha256(self.image).hexdigest(),
                                    "circuit_sha256": self._circuit_digest(),
                                    "inputs": self.recording}, indent=2) + "\n")

    def _startup_identity(self):
        if self.project.target.native_id==1 and self.project.startup=='rom':
            return 'rp2350-a2-rom'
        return {"direct": "direct-load", "sdk": "sdk-elf", "rom": "b2-rom"}[self.project.startup]

    def _target_identity(self):
        target = self._assert_target()
        rom_hash = None
        if self.project.startup == 'rom':
            from .images import bootrom
            rom_hash = hashlib.sha256(bootrom(self.project.resolve(self.project.bootrom) if self.project.bootrom else None,target=target)).hexdigest()
        identity = {'board': target.board, 'chip': target.chip, 'arm_profile': target.arm_profile,
                'model_version': target.model_version, 'compiler_flags': list(target.compiler_flags),
                'rom_sha256': rom_hash, 'backend': self.engine.backend_identity}
        if target.native_id == 1 and self.project.startup in ('sdk','rom'):
            from .sdk_profile import sdk_profile
            identity['sdk_profile'] = sdk_profile(target,self.project.startup)
        return identity

    def _circuit_digest(self, *, current=False):
        circuit = {"clock_hz": self.project.clock_hz,
                   "components": sorted((c.id, c.kind, c.address) for c in self.project.components),
                   "wires": sorted(tuple(sorted(w)) for w in self.project.wires)}
        if self.cards:
            circuit['sd'] = {k: (v.inserted, v.protected, v.media.identity() if current else v.initial_identity)
                             for k, v in self.cards.items()}
        if self.project.startup != "direct":
            circuit["startup"] = self.project.startup
        return hashlib.sha256(json.dumps(circuit, sort_keys=True).encode()).hexdigest()

    def replay(self, path: Path, deadline_ns: int, *, budget: int = 10_000) -> list[Event]:
        self._assert_target()
        if (not isinstance(deadline_ns, int) or isinstance(deadline_ns, bool) or
                not 0 <= deadline_ns < 1 << 64):
            raise ValueError('Replay deadline must be an unsigned 64-bit integer timestamp')
        if not isinstance(budget, int) or isinstance(budget, bool) or not 1 <= budget <= 1_000_000:
            raise ValueError('Replay budget must be between 1 and 1,000,000')
        if path.stat().st_size > 5_000_000:
            raise ValueError("Recording file is too large")
        document = json.loads(path.read_text())
        if (not isinstance(document, dict) or type(document.get('schema')) is not int or
                document.get("schema") not in (1, 2) or document.get("engine") != "0.1.0" or
                document.get("startup") != self._startup_identity()):
            raise ValueError("Unsupported recording format")
        recorded_target = document.get('target')
        if recorded_target is not None and (not isinstance(recorded_target, dict) or
                type(recorded_target.get('model_version')) is not int):
            raise ValueError('Recording belongs to a different target, model or startup profile')
        if document['schema'] == 1:
            if self.project.target.native_id != 0 or document.get('target') not in (None, self._target_identity()):
                raise ValueError('Legacy recording belongs to RP2040 only')
        elif document.get('target') != self._target_identity():
            raise ValueError('Recording belongs to a different target, model or startup profile')
        self.engine.require_execution()
        if document.get("firmware_sha256") != hashlib.sha256(self.image).hexdigest():
            raise ValueError("Recording belongs to a different firmware image")
        if document.get("circuit_sha256") != self._circuit_digest(current=True):
            raise ValueError("Recording belongs to a different circuit")
        inputs = document.get("inputs")
        if not isinstance(inputs, list):
            raise ValueError("Invalid recorded inputs")
        previous = 0
        for event in inputs:
            if not isinstance(event, dict):
                raise ValueError("Invalid recorded input")
            when = event.get("time_ns")
            if not isinstance(when, int) or isinstance(when, bool) or when < previous or when > deadline_ns:
                raise ValueError("Recorded timestamps must be ordered and within the replay deadline")
            kind = event.get("kind")
            if kind == "button":
                if not isinstance(event.get("pressed"), bool) or not any(
                    c.id == event.get("component") and c.kind == "button" for c in self.project.components):
                    raise ValueError("Invalid recorded button input")
            elif kind == "uart":
                port = event.get('port')
                if not isinstance(port, int) or isinstance(port, bool) or port not in (0, 1) or not isinstance(event.get("hex"), str):
                    raise ValueError("Invalid recorded UART input")
                try:
                    bytes.fromhex(event["hex"])
                except ValueError:
                    raise ValueError("Invalid recorded UART bytes") from None
            elif kind == "adc":
                channel, value = event.get("channel"), event.get("value")
                if (not isinstance(channel, int) or isinstance(channel, bool) or not 0 <= channel <= 4 or
                        not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 4095):
                    raise ValueError("Invalid recorded ADC input")
            elif kind == 'gpio':
                pin, drive = event.get('pin'), event.get('drive')
                if (not isinstance(pin, int) or isinstance(pin, bool) or not 0 <= pin < self.engine.capabilities.gpio_count or
                    not isinstance(drive, int) or isinstance(drive, bool) or drive not in range(6)):
                    raise ValueError('Invalid recorded GPIO input')
            else:
                raise ValueError("Unknown recorded input kind")
            previous = when
        self.load(self.image, provenance=self.provenance)  # Replay uses the validated original image and startup identity.
        events = []
        for event in inputs:
            while self.engine.snapshot().time_ns < event["time_ns"]:
                stop = self.run(event["time_ns"], budget)
                events.extend(self.engine.events())
                if int(stop) > 1:
                    raise ValueError(f"Replay interrupted: {stop.name}")
            if self.engine.snapshot().time_ns != event["time_ns"]:
                raise ValueError("Input timestamp is not an instruction boundary for this engine")
            if event["kind"] == "button":
                self.button(event["component"], event["pressed"], record=False)
            elif event["kind"] == "uart":
                self.engine.uart(bytes.fromhex(event["hex"]), event["port"])
            elif event["kind"] == "adc":
                self.engine.adc(event["channel"], event["value"])
            elif event['kind'] == 'gpio':
                self.engine.gpio(event['pin'], Drive(event['drive']))
            else:
                raise ValueError("Unknown recorded input kind")
        while self.engine.snapshot().time_ns < deadline_ns:
            stop = self.run(deadline_ns, budget)
            events.extend(self.engine.events())
            if int(stop) > 1:
                raise ValueError(f"Replay interrupted: {stop.name}")
        if self.engine.snapshot().dropped_events:
            raise ValueError("Trace overflow during replay")
        return events
