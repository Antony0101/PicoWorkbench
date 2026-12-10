"""Authoritative chip/board descriptions, separate from execution support.

RP2350 metadata is usable by project files and inspectors before its CPU and
peripherals are implemented. A descriptor is not a claim that firmware runs.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Target:
    board: str
    chip: str
    arm_profile: str
    native_id: int
    display_name: str
    cpu: str
    flash_base: int
    flash_size: int
    ram_base: int
    ram_size: int
    gpio_count: int
    core_count: int
    irq_count: int
    irq_banks: int
    pwm_slices: int
    pio_blocks: int
    pio_sms: int
    dma_channels: int
    dma_irq_count: int
    timer_count: int
    max_clock_hz: int
    sdk_platform: str
    compiler_flags: tuple[str, ...]
    execution_supported: bool
    model_version: int = 1

    @property
    def identity(self) -> str:
        return f"{self.board}:{self.arm_profile}:{self.model_version}"

    @property
    def ram_end(self) -> int:
        """Exclusive end of directly addressable SRAM."""
        return self.ram_base + self.ram_size

    @property
    def flash_end(self) -> int:
        return self.flash_base + self.flash_size

    @property
    def pwm_count(self) -> int:
        return self.pwm_slices

    @property
    def pio_count(self) -> int:
        return self.pio_blocks

    @property
    def dma_count(self) -> int:
        return self.dma_channels

    @property
    def startup_modes(self) -> tuple[str, ...]:
        # Metadata-only Pico 2 projects start with the direct C contract. SDK
        # and ROM contracts are enabled only by their implementation phases.
        return ("direct", "sdk", "rom") if self.execution_supported else ("direct",)


# Keep chip geometry and board flash/pin exposure in separate descriptions.
# Additional boards for one chip can reuse the same silicon description.
_CHIPS = {
    "rp2040": dict(
        arm_profile="rp2040-arm", native_id=0, cpu="Cortex-M0+",
        flash_base=0x10000000, ram_base=0x20000000, ram_size=264 * 1024,
        core_count=2, irq_count=32, irq_banks=1, pwm_slices=8,
        pio_blocks=2, pio_sms=4, dma_channels=12, dma_irq_count=2,
        timer_count=1, max_clock_hz=133_000_000, sdk_platform="rp2040",
        compiler_flags=("-mcpu=cortex-m0plus", "-mthumb"), execution_supported=True,
    ),
    "rp2350a": dict(
        arm_profile="rp2350-arm-s", native_id=1, cpu="Cortex-M33",
        flash_base=0x10000000, ram_base=0x20000000, ram_size=520 * 1024,
        core_count=2, irq_count=52, irq_banks=2, pwm_slices=12,
        pio_blocks=3, pio_sms=4, dma_channels=16, dma_irq_count=4,
        timer_count=2, max_clock_hz=150_000_000, sdk_platform="rp2350-arm-s",
        compiler_flags=("-mcpu=cortex-m33", "-mthumb", "-march=armv8-m.main+fp+dsp",
                        "-mfloat-abi=softfp", "-mcmse"), execution_supported=False,
    ),
}
_BOARDS = {
    "pico": dict(chip="rp2040", display_name="Raspberry Pi Pico", flash_size=2 * 1024 * 1024, gpio_count=30),
    "pico2": dict(chip="rp2350a", display_name="Raspberry Pi Pico 2", flash_size=4 * 1024 * 1024, gpio_count=30),
}
TARGETS = tuple(Target(board=name, **board, **_CHIPS[board["chip"]]) for name, board in _BOARDS.items())


def get_target(board: str = "pico", arm_profile: str | None = None) -> Target:
    """Validate an explicit board/profile combination; never guess another chip."""
    if not isinstance(board, str):
        raise ValueError("Board must be pico or pico2")
    target = next((item for item in TARGETS if item.board == board), None)
    if target is None:
        raise ValueError(f"Unsupported board: {board}")
    if arm_profile is not None and arm_profile != target.arm_profile:
        raise ValueError(f"Board {board} requires Arm profile {target.arm_profile}")
    return target


def resolve_target(target: Target | str | None = None, *, board: str | None = None,
                   arm_profile: str | None = None) -> Target:
    """Normalize callers' descriptors and reject contradictory/forged metadata."""
    if isinstance(target, Target):
        resolved = get_target(target.board, target.arm_profile)
        if target != resolved:
            raise ValueError("Target descriptor differs from the supported board profile")
    elif target is None:
        resolved = get_target("pico" if board is None else board, arm_profile)
    elif isinstance(target, str):
        resolved = get_target(target, arm_profile)
    else:
        raise ValueError("Target must be a supported board or Target descriptor")
    if board is not None and board != resolved.board:
        raise ValueError("Target and board selection disagree")
    if arm_profile is not None and arm_profile != resolved.arm_profile:
        raise ValueError("Target and Arm profile selection disagree")
    return resolved


def starter_source(target: Target | str) -> str:
    """Source text for a board-specific, unbuilt project."""
    target = resolve_target(target)
    if target.board == "pico":
        from . import demo
        return demo.source()
    from importlib.resources import files
    return files("rp2040_sim").joinpath("assets/pico2_starter.c").read_text()


def starter_linker(target: Target | str) -> str:
    target = resolve_target(target)
    if target.board == "pico":
        from . import demo
        return demo.linker()
    from importlib.resources import files
    return files("rp2040_sim").joinpath("assets/pico2_direct.ld").read_text()
