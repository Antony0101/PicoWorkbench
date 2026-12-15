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
    from rp2040_sim.build import require_build_target, selected_target, sdk_cache_directory, target_build_identity
    selected = selected_target(board=args.board, arm_profile=args.arm_profile)
    require_build_target(selected, sdk=True)
    identity=target_build_identity(selected,startup=args.startup,rom_sha256=args.rom_sha256)
    source, output, sdk, toolchain = args.source, args.output, args.sdk, args.toolchain
    source_stat = source.stat()
    source_data = source.read_bytes()
    project = sdk_cache_directory(output.parent, selected, startup=args.startup, rom_sha256=args.rom_sha256)
    project.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(__file__).parent / "assets/sdk.CMakeLists.txt", project / "CMakeLists.txt")
    command = cmake_command()
    from rp2040_sim.sdk_profile import profile_cmake, verify_sdk_core, validate_commands, SDK_ROOT_FILES
    if selected.native_id == 1:
        verify_sdk_core(sdk)
        from rp2040_sim.sdk_tools import ToolchainProfile
        from rp2040_sim.sdk_projects import digest
        profile = ToolchainProfile.discover(sdk_path=str(sdk), compiler=str(toolchain/'bin/arm-none-eabi-gcc'), target=selected)
        paths = [source, profile_cmake(), Path(__file__), Path(__file__).parent/'assets/sdk.CMakeLists.txt']
        paths += [sdk/name for name in SDK_ROOT_FILES]
        paths += [p for directory in ('src', 'cmake', 'external') for p in (sdk/directory).rglob('*') if p.is_file()]
        baseline = {str(p.resolve()): digest(p) for p in paths}
        import hashlib
        baseline[str(source.resolve())] = hashlib.sha256(source_data).hexdigest()
        stamps = {p: (Path(p).stat().st_mtime_ns, Path(p).stat().st_ctime_ns, Path(p).stat().st_ino) for p in baseline}
        stamps[str(source.resolve())] = (source_stat.st_mtime_ns, source_stat.st_ctime_ns, source_stat.st_ino)
    (project / 'editor.c').write_bytes(source_data)
    subprocess.run(command + ["-S", str(project), "-B", str(project / "out"),
                   f"-DPICO_SDK_PATH={sdk}", f"-DPICO_TOOLCHAIN_PATH={toolchain}",
                   f"-DPICO_BOARD={selected.board}", f"-DPICO_PLATFORM={selected.sdk_platform}",
                   "-DPICO_NO_PICOTOOL=1", f'-DCMAKE_BUILD_TYPE={"RelWithDebInfo" if selected.native_id == 1 else "Release"}',
                   "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
                   *([f'-DCMAKE_PROJECT_INCLUDE={profile_cmake()}',f'-DPICOWORKBENCH_STARTUP={args.startup}'] if selected.native_id == 1 else []),
                   *([f'-DCMAKE_MAKE_PROGRAM={os.environ["RP2040_SDK_MAKE"]}'] if os.environ.get('RP2040_SDK_MAKE') else [])], check=True)
    cache = (project / 'out/CMakeCache.txt').read_text()
    import re
    for key, value in (('PICO_BOARD', selected.board), ('PICO_PLATFORM', selected.sdk_platform)):
        if not re.search(rf'^{key}:[^=]+={re.escape(value)}$', cache, re.M):
            raise RuntimeError(f'Configured {key} differs from the selected target')
    if args.configure_only:
        return
    if selected.native_id == 1:
        import json
        validate_commands(json.loads((project / 'out/compile_commands.json').read_text()))
    subprocess.run(command + ["--build", str(project / "out"), "--parallel", "4"], check=True)
    if selected.native_id == 1:
        from rp2040_sim.sdk_projects import BuildManifest
        from rp2040_sim.sdk_profile import sdk_profile
        import hashlib, uuid
        if any(digest(p) != expected or (Path(p).stat().st_mtime_ns, Path(p).stat().st_ctime_ns, Path(p).stat().st_ino) != stamps[p]
               for p, expected in baseline.items()):
            raise RuntimeError('SDK build inputs changed during compilation; rebuild from stable sources')
        verify_sdk_core(sdk)
        image = (project/'out/editor.elf').read_bytes()
        manifest = BuildManifest(uuid.uuid4().hex, 0, str(source.parent.resolve()), 'editor', 'RelWithDebInfo',
            profile.to_dict(), baseline, hashlib.sha256(image).hexdigest(), True,
            board=selected.board, chip=selected.chip, arm_profile=selected.arm_profile,
            model_version=selected.model_version, compiler_flags=selected.compiler_flags,
            startup=args.startup,rom_sha256=identity['rom_sha256'],sdk_profile=sdk_profile(selected,args.startup),
            text_hashes={str(source.resolve()): hashlib.sha256(source_data.decode().encode()).hexdigest()})
        from rp2040_sim.project_files import _write_files
        _write_files(output.parent.resolve(), {Path(output.name): image,
                    Path(output.name+'.manifest.json'): (json.dumps(manifest.to_dict(), indent=2)+'\n').encode()})
    else:
        shutil.copyfile(project / "out/editor.elf", output)
        Path(str(output)+'.manifest.json').unlink(missing_ok=True)


if __name__ == "__main__":
    main()
