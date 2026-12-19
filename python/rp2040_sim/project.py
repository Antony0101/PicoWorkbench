"""Versioned circuit files; screen geometry never determines connectivity."""
from dataclasses import asdict, dataclass, field
from pathlib import Path
import json
import math
import re
from .demo import NAMES
from .sd_storage import SDConfig
from .sdk_projects import SdkProjectSpec
from .targets import get_target, starter_source

SCHEMA = 2
PINS = {"led": ("signal",), "button": ("signal",), "pullup": ("signal",),
        "pulldown": ("signal",), "probe": ("signal",),
        "i2c_sensor": ("sda", "scl"), "ssd1306": ("sda", "scl"), "spi_loopback": ("mosi", "miso", "sck", "cs")}
PINS['sdcard'] = PINS['spi_loopback']
KINDS = set(PINS)
ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")


@dataclass
class Component:
    id: str
    kind: str
    x: float = 600
    y: float = 200
    label: str = ""
    address: int | None = None
    sd: SDConfig | None = None

    def __post_init__(self):
        if self.kind == 'sdcard':
            if self.sd is None:
                self.sd = SDConfig()
            elif isinstance(self.sd, dict):
                self.sd = SDConfig(**self.sd)
        if self.address is None:
            self.address = 0x3c if self.kind == 'ssd1306' else 0x48


@dataclass
class Project:
    name: str = "Untitled circuit"
    firmware: str = ""
    source: str = ""
    linker: str = ""
    builtin: str = "blink"
    source_text: str | None = None
    clock_hz: int = 1_000_000
    startup: str = "direct"
    bootrom: str = ""
    components: list[Component] = field(default_factory=list)
    wires: list[tuple[str, str]] = field(default_factory=list)
    path: Path | None = field(default=None, repr=False)
    build_startup: str | None = None
    sdk_project: SdkProjectSpec | None = None
    folder_project: bool = False
    board: str = "pico"
    arm_profile: str | None = None

    @property
    def target(self):
        return get_target(self.board, self.arm_profile)

    @classmethod
    def for_board(cls, board="pico", arm_profile=None):
        """Create an editable project without borrowing another chip's binary."""
        target = get_target(board, arm_profile)
        if target.board == "pico":
            project = cls.demo()
            project.arm_profile = target.arm_profile
            return project
        return cls(name="Pico 2 Arm project", board=target.board,
                   arm_profile=target.arm_profile, builtin="",
                   source_text=starter_source(target))

    @property
    def build_mode(self):
        """Next editor build; startup continues to describe the saved firmware."""
        return self.build_startup or self.startup

    @classmethod
    def demo(cls):
        return cls(name="Pico blink + button", components=[
            Component("led1", "led", 620, 140, "External LED"),
            Component("button1", "button", 620, 330, "Hold to blink faster"),
            Component("probe1", "probe", 620, 490, "GPIO25 probe"),
        ], wires=[("pico:GP25", "led1:signal"),
                  ("pico:GP14", "button1:signal"), ("pico:GP25", "probe1:signal")])

    @classmethod
    def workbench(cls):
        return cls(name="RP2040 peripheral workbench", builtin="workbench", components=[
            Component("led1", "led", 620, 100, "Blink on GP25"),
            Component("button1", "button", 620, 240, "Hold to blink faster"),
            Component("sensor", "i2c_sensor", 620, 380, "ID=42, temperature=25"),
            Component("loopback", "spi_loopback", 620, 560, "Echo each SPI byte"),
            Component("pwm_led", "led", 880, 120, "GP0: PWM 1kHz, 25%"),
        ], wires=[("pico:GP25", "led1:signal"), ("pico:GP14", "button1:signal"),
                  ("pico:GP4", "sensor:sda"), ("pico:GP5", "sensor:scl"),
                  ("pico:GP19", "loopback:mosi"), ("pico:GP16", "loopback:miso"),
                  ("pico:GP18", "loopback:sck"), ("pico:GP17", "loopback:cs"),
                  ("pico:GP0", "pwm_led:signal")])

    @classmethod
    def pio_blink(cls):
        return cls(name="PIO blink · CPU asleep", builtin="pio_blink", components=[
            Component("led1", "led", 620, 140, "PIO0 SM0 · 2 Hz"),
            Component("probe1", "probe", 620, 330, "GPIO25 PIO waveform"),
        ], wires=[("pico:GP25", "led1:signal"), ("pico:GP25", "probe1:signal")])

    @classmethod
    def dma_pio(cls):
        return cls(name="DMA to PIO · CPU asleep", builtin="dma_pio", components=[
            Component("led1", "led", 620, 140, "DMA0 → PIO0 SM0"),
            Component("probe1", "probe", 620, 330, "GPIO25 · six pulses"),
        ], wires=[("pico:GP25", "led1:signal"), ("pico:GP25", "probe1:signal")])

    @classmethod
    def multicore(cls):
        return cls(name="Two cores · FIFO and shared memory", builtin="multicore", components=[
            Component("led1", "led", 620, 140, "Core 1 · GPIO25"),
            Component("probe1", "probe", 620, 330, "Core 0 sends work every 250 ms"),
        ], wires=[("pico:GP25", "led1:signal"), ("pico:GP25", "probe1:signal")])

    @classmethod
    def sdk_blink(cls):
        return cls(name="Pico SDK 2.2.0 blink", builtin="sdk_blink", startup="sdk", components=[
            Component("led1", "led", 620, 140, "SDK sleep_ms(250)"),
            Component("probe1", "probe", 620, 330, "GPIO25 SDK waveform"),
        ], wires=[("pico:GP25", "led1:signal"), ("pico:GP25", "probe1:signal")])

    @classmethod
    def sdk_uart(cls):
        return cls(name="Pico SDK 2.2.0 UART", builtin="sdk_uart", startup="sdk")

    @classmethod
    def pico2_sdk(cls, uart=False):
        from . import demo
        project = cls.for_board('pico2')
        project.name = 'Pico 2 SDK UART' if uart else 'Pico 2 SDK blink'
        project.startup = 'sdk'
        project.source_text = demo.source('sdk_uart' if uart else 'sdk_blink')
        if not uart:
            project.components = cls.sdk_blink().components
            project.wires = cls.sdk_blink().wires
        return project

    @classmethod
    def rom_blink(cls):
        project = cls.sdk_blink()
        project.name = "B2 ROM + boot2 + SDK blink"
        project.startup = 'rom'
        return project

    @classmethod
    def rom_flash(cls):
        return cls(name="B2 ROM + SDK flash erase/program", builtin="sdk_flash", startup="rom")

    @classmethod
    def micropython(cls, board='pico'):
        project = cls.rom_blink()
        target = get_target(board)
        project.board = target.board
        project.arm_profile = target.arm_profile
        project.name = f'{target.display_name} MicroPython 1.26.1 · UART REPL'
        project.builtin = 'micropython'
        project.clock_hz = 10_000_000
        project.components[0].label = 'Python GPIO25 output'
        project.components[1].label = 'GPIO25 Python waveform'
        return project

    def resolve(self, value: str) -> Path:
        p = Path(value)
        return (self.path.parent if self.path else Path.cwd()) / p if not p.is_absolute() else p

    @classmethod
    def dashboard(cls, python=False):
        from . import demo
        project = cls.micropython() if python else cls(name='C temperature dashboard', builtin='sdk_dashboard', startup='sdk')
        project.name = ('MicroPython' if python else 'C') + ' temperature dashboard'
        project.clock_hz = 10_000_000
        project.components = [Component('oled', 'ssd1306', 600, 100, 'Temperature from ADC0'),
                              Component('sensor', 'i2c_sensor', 600, 330, 'Register sensor'),
                              Component('loopback', 'spi_loopback', 600, 500, 'SPI loopback')]
        project.wires = [('pico:GP4', 'oled:sda'), ('pico:GP5', 'oled:scl'),
                         ('pico:GP4', 'sensor:sda'), ('pico:GP5', 'sensor:scl'),
                         ('pico:GP19', 'loopback:mosi'), ('pico:GP16', 'loopback:miso'),
                         ('pico:GP18', 'loopback:sck'), ('pico:GP17', 'loopback:cs')]
        if python:
            project.source_text = demo.dashboard_source()
        return project

    def endpoints(self) -> set[str]:
        return {f"pico:GP{p}" for p in range(self.target.gpio_count)} | {
            f"{c.id}:{pin}" for c in self.components for pin in PINS.get(c.kind, ())}

    def validate(self):
        target = self.target
        if not isinstance(self.folder_project, bool):
            raise ValueError('Invalid project folder flag')
        if self.sdk_project is not None:
            if not isinstance(self.sdk_project, SdkProjectSpec):
                raise ValueError('Invalid SDK project binding')
            self.sdk_project.validate()
            if self.builtin == 'micropython' or self.build_mode not in ('sdk', 'rom'):
                raise ValueError('Imported SDK projects require C and SDK/ROM build startup')
        if not isinstance(self.name, str) or len(self.name) > 256:
            raise ValueError("Invalid project name")
        if self.startup not in ("direct", "sdk", "rom"):
            raise ValueError("Startup must be direct, sdk or rom")
        if self.build_startup not in (None, 'direct', 'sdk', 'rom'):
            raise ValueError('Build startup must be direct, sdk or rom')
        if self.builtin == 'micropython' and self.build_startup not in (None, 'rom'):
            raise ValueError('The MicroPython profile requires ROM boot')
        if self.builtin == 'micropython' and self.startup != 'rom':
            raise ValueError('The MicroPython profile requires ROM boot')
        if target.board != "pico" and self.builtin not in ('', 'micropython'):
            raise ValueError("Pico 2 has no bundled firmware; select target-specific source or firmware")
        if self.builtin not in NAMES and not (target.board == "pico2" and self.builtin == ""):
            raise ValueError("Unknown bundled firmware")
        if self.source_text is not None and (not isinstance(self.source_text, str) or len(self.source_text) > 500_000):
            raise ValueError("Invalid embedded source text")
        if not isinstance(self.clock_hz, int) or isinstance(self.clock_hz, bool) or not 1000 <= self.clock_hz <= target.max_clock_hz:
            raise ValueError("Invalid virtual instruction clock")
        if len(self.components) > 128 or len(self.wires) > 512:
            raise ValueError("Project exceeds component/wire limits")
        seen = {"pico"}
        cards = set()
        for c in self.components:
            if not isinstance(c, Component) or not isinstance(c.id, str) or not ID.fullmatch(c.id) or c.id in seen:
                raise ValueError("Duplicate or invalid component identifier")
            seen.add(c.id)
            if c.kind not in KINDS:
                raise ValueError(f"Unsupported component type: {c.kind}")
            if c.kind == 'sdcard':
                if not isinstance(c.sd, SDConfig):
                    raise ValueError('Invalid SD configuration')
                c.sd.validate()
                if c.sd.media.size != c.sd.size_mib << 20:
                    raise ValueError('SD capacity does not match the media')
                if c.sd.media in cards or c.sd.image and c.sd.image in cards:
                    raise ValueError('SD cards must use independent images')
                cards.update((c.sd.media, c.sd.image))
            elif c.sd is not None:
                raise ValueError('SD settings require an SD card')
            if not all(isinstance(v, (int, float)) and math.isfinite(v) and abs(v) <= 100000 for v in (c.x, c.y)):
                raise ValueError("Invalid component position")
            if not isinstance(c.label, str) or len(c.label) > 256:
                raise ValueError("Invalid component label")
            if not isinstance(c.address, int) or not 8 <= c.address <= 119:
                raise ValueError("Device address must be between 0x08 and 0x77")
            if c.kind == 'ssd1306' and c.address not in (0x3c, 0x3d):
                raise ValueError('SSD1306 address must be 0x3C or 0x3D')
        endpoints, wires = self.endpoints(), set()
        for wire in self.wires:
            if not isinstance(wire, (tuple, list)) or len(wire) != 2 or not all(isinstance(e, str) for e in wire):
                raise ValueError("A wire must have two endpoint identifiers")
            a, b = wire
            if a not in endpoints or b not in endpoints or a == b:
                raise ValueError(f"Invalid wire endpoints: {a}, {b}")
            key = tuple(sorted((a, b)))
            if key in wires:
                raise ValueError("Duplicate wire")
            wires.add(key)
        if not all(isinstance(v, str) for v in (self.firmware, self.source, self.linker, self.bootrom)):
            raise ValueError("Firmware, source, and linker paths must be strings")

    def groups(self) -> list[set[str]]:
        self.validate()
        parent = {e: e for e in self.endpoints()}

        def find(e):
            while parent[e] != e:
                parent[e] = parent[parent[e]]
                e = parent[e]
            return e

        for a, b in self.wires:
            parent[find(a)] = find(b)
        result: dict[str, set[str]] = {}
        for e in sorted(parent):
            result.setdefault(find(e), set()).add(e)
        return list(result.values())

    def _document(self, path: Path):
        self.validate()
        path = path.resolve()
        paths = {}
        import os
        for key in ("firmware", "source", "linker", "bootrom"):
            value = getattr(self, key)
            paths[key] = os.path.relpath(self.resolve(value), path.parent) if value else ""
        document = {"schema": SCHEMA, "board": self.board, "arm_profile": self.target.arm_profile, "name": self.name,
                    "builtin": self.builtin,
                    "source_text": self.source_text,
                    "clock_hz": self.clock_hz, "startup": self.startup, **paths,
                    "components": [asdict(c) for c in self.components], "wires": self.wires}
        for component in document['components']:
            if component['sd'] is None:
                del component['sd']
        if self.build_startup is not None:
            document['build_startup'] = self.build_startup
        if self.folder_project:
            document['folder_project'] = True
        if self.sdk_project is not None:
            document['sdk_project'] = asdict(self.sdk_project)
            document['sdk_project']['root'] = os.path.relpath(self.resolve(self.sdk_project.root), path.parent)
        return document

    def save(self, path: Path):
        path = path.resolve()
        from .project_files import write_project
        write_project(self, path, {})

    def _saved(self, document, path):
        self.path = path
        for key in ("firmware", "source", "linker", "bootrom"):
            setattr(self, key, document[key])
        if self.sdk_project is not None:
            self.sdk_project.root = document['sdk_project']['root']

    @classmethod
    def open_location(cls, path):
        """Open a saved project or stage a new project in an existing folder."""
        path = Path(path).expanduser().resolve()
        if path.is_dir() and not (path / 'circuit.json').exists():
            project = cls.demo()
            project.name = path.name or 'Untitled circuit'
            project.path = path / 'circuit.json'
            project.folder_project = True
            return project
        return cls.load(path)

    @classmethod
    def load(cls, path: Path):
        path = Path(path)
        if path.is_dir():
            path = path / 'circuit.json'
        if path.stat().st_size > 1_000_000:
            raise ValueError("Project file is too large")
        d = json.loads(path.read_text())
        if not isinstance(d, dict) or type(d.get("schema")) is not int or d.get("schema") not in (1, SCHEMA):
            raise ValueError("Unsupported project schema or board")
        if d["schema"] == 1:
            if d.get("board") != "pico" or "arm_profile" in d:
                raise ValueError("Schema 1 supports only the RP2040 Pico board")
            target = get_target()
        else:
            if not isinstance(d.get("arm_profile"), str):
                raise ValueError("Schema 2 requires an explicit Arm profile")
            target = get_target(d.get("board"), d["arm_profile"])
        allowed = {"schema", "board", "arm_profile", "name", "clock_hz", "startup", "build_startup", "bootrom", "firmware", "source", "source_text", "linker", "builtin", "components", "wires", "sdk_project", "folder_project"}
        if set(d) - allowed:
            raise ValueError("Unknown project fields")
        try:
            project = cls(name=d.get("name", "Untitled circuit"), firmware=d.get("firmware", ""),
                          board=target.board, arm_profile=target.arm_profile,
                          source=d.get("source", ""), linker=d.get("linker", ""),
                          builtin=d.get("builtin", "blink" if target.board == "pico" else ""),
                          source_text=d.get("source_text"),
                          folder_project=d.get('folder_project', False),
                          clock_hz=d.get("clock_hz", 1_000_000),
                          startup=d.get("startup", "direct"),
                          build_startup=d.get('build_startup'),
                          sdk_project=SdkProjectSpec(**d['sdk_project']) if d.get('sdk_project') is not None else None,
                          bootrom=d.get("bootrom", ""),
                          components=[Component(**c) for c in d.get("components", [])],
                          wires=d.get("wires", []), path=path.resolve())
            project.validate()
        except (TypeError, KeyError, AttributeError) as error:
            raise ValueError(f"Malformed project: {error}") from error
        return project
