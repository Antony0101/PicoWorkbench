from importlib.resources import files
import hashlib
import json
from .targets import resolve_target

NAMES = ("blink", "workbench", "pio_blink", "dma_pio", "multicore", "sdk_blink", "sdk_uart", "sdk_flash", "sdk_dashboard", "micropython")


def dashboard_source():
    assets = files('rp2040_sim').joinpath('assets')
    return assets.joinpath('ssd1306.py').read_text() + '\n' + assets.joinpath('dashboard.py').read_text()


def _asset(name, board, target):
    if name not in NAMES:
        raise ValueError("Unknown bundled demo")
    selected = resolve_target(target, board=board)
    if selected.board == 'pico2':
        if name != 'micropython':
            raise ValueError('Pico 2 requires target-specific C source or firmware')
        return 'micropython-pico2'
    return name


def image(name="blink", *, board=None, target=None) -> bytes:
    asset = _asset(name, board, target)
    suffix = 'uf2' if name == 'micropython' else 'elf'
    data = bytes.fromhex(files("rp2040_sim").joinpath(f"assets/{asset}.{suffix}.hex").read_text())
    if asset == 'micropython-pico2':
        metadata = provenance(board='pico2')
        selected = resolve_target('pico2')
        from .rp2350_images import ROM_SHA256
        expected = dict(board=selected.board,chip=selected.chip,arm_profile=selected.arm_profile,
                        model_version=selected.model_version,startup='rom',rom_sha256=ROM_SHA256,
                        uf2_sha256=hashlib.sha256(data).hexdigest())
        if any(metadata.get(key) != value for key,value in expected.items()):
            raise ValueError('Bundled Pico 2 MicroPython firmware does not match its target provenance')
    return data


def provenance(*, board='pico') -> dict:
    asset = _asset('micropython', board, None)
    return json.loads(files('rp2040_sim').joinpath(f'assets/{asset}-provenance.json').read_text())


def source(name="blink", *, board=None, target=None) -> str:
    asset = _asset(name, board, target)
    suffix = 'py' if name == 'micropython' else 'c'
    return files("rp2040_sim").joinpath(f"assets/{asset}.{suffix}").read_text()


def linker() -> str:
    return files("rp2040_sim").joinpath("assets/direct.ld").read_text()
