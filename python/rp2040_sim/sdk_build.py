"""Build the supported SDK profile using a locally installed SDK and toolchain.

The subprocess entry point keeps configure/build and their children in the
cancelable process group created by SdkFirmwareBuild. It never downloads tools.
"""
from importlib.util import find_spec
from pathlib import Path
import argparse
import os
import shutil
import subprocess
import sys


def sdk_path(configured='') -> Path:
    root = Path(__file__).resolve().parents[2]
    # This module is also a subprocess script; avoid relative imports here.
    local = root / '.tools/pico-sdk-2.2.0'
    managed = Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local/share')) / 'picoworkbench/tools/pico-sdk-2.2.0'
    path = Path(configured or os.environ.get('PICO_SDK_PATH') or (local if local.is_dir() else managed)).expanduser().resolve()
    if not (path / "external/pico_sdk_import.cmake").is_file():
        raise RuntimeError("Set PICO_SDK_PATH to a Pico SDK 2.2.0 checkout; see docs/sdk-startup.md")
    return path


def cmake_command() -> list[str]:
    if os.environ.get('CMAKE'):
        return [os.environ['CMAKE']]
    if find_spec("cmake"):
        return [sys.executable, "-m", "cmake"]
    executable = shutil.which("cmake")
    if executable:
        return [executable]
    raise RuntimeError("Install CMake 3.25 or newer to build SDK firmware")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('source', 'output', 'sdk', 'toolchain'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--configure-only', action='store_true')
    parser.add_argument('--board', default='pico')
    parser.add_argument('--arm-profile')
    parser.add_argument('--startup', choices=('sdk', 'rom'), default='sdk')
    parser.add_argument('--rom-sha256', default='')
    args = parser.parse_args()
    # Also executed as a script by SdkFirmwareBuild, outside package context.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from rp2040_sim.build import require_build_target, selected_target, sdk_cache_directory
    selected = selected_target(board=args.board, arm_profile=args.arm_profile)
    require_build_target(selected, sdk=True)
    source, output, sdk, toolchain = args.source, args.output, args.sdk, args.toolchain
    project = sdk_cache_directory(output.parent, selected, startup=args.startup, rom_sha256=args.rom_sha256)
    project.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, project / "editor.c")
    shutil.copyfile(Path(__file__).parent / "assets/sdk.CMakeLists.txt", project / "CMakeLists.txt")
    command = cmake_command()
    subprocess.run(command + ["-S", str(project), "-B", str(project / "out"),
                   f"-DPICO_SDK_PATH={sdk}", f"-DPICO_TOOLCHAIN_PATH={toolchain}",
                   f"-DPICO_BOARD={selected.board}", f"-DPICO_PLATFORM={selected.sdk_platform}",
                   "-DPICO_NO_PICOTOOL=1", "-DCMAKE_BUILD_TYPE=Release",
                   "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
                   *([f'-DCMAKE_MAKE_PROGRAM={os.environ["RP2040_SDK_MAKE"]}'] if os.environ.get('RP2040_SDK_MAKE') else [])], check=True)
    cache = (project / 'out/CMakeCache.txt').read_text()
    import re
    for key, value in (('PICO_BOARD', selected.board), ('PICO_PLATFORM', selected.sdk_platform)):
        if not re.search(rf'^{key}:[^=]+={re.escape(value)}$', cache, re.M):
            raise RuntimeError(f'Configured {key} differs from the selected target')
    if args.configure_only:
        return
    subprocess.run(command + ["--build", str(project / "out"), "--parallel", "4"], check=True)
    shutil.copyfile(project / "out/editor.elf", output)


if __name__ == "__main__":
    main()
