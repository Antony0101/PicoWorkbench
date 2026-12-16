import argparse
from dataclasses import asdict
from pathlib import Path
import json
import sys


def parser():
    p = argparse.ArgumentParser(description="PicoWorkbench: open with [project-folder-or-file], or choose a command")
    commands = p.add_subparsers(dest="command")
    gui = commands.add_parser("gui", help="Open the desktop simulator (default)")
    gui.add_argument('location', nargs='?', type=Path, help='Project folder or circuit JSON file')
    gui.add_argument("--project", type=Path)
    gui.add_argument("--screenshot", type=Path, help="Save an offscreen-capable smoke-test screenshot and exit")
    run = commands.add_parser("run", help="Run firmware headlessly")
    run.add_argument("firmware", nargs="?", type=Path, help="ELF, target-specific Arm UF2 or flash binary; defaults to bundled demo")
    run.add_argument("--project", type=Path)
    run.add_argument('--board', choices=('pico', 'pico2'), help='Explicit board; must match --project when supplied')
    run.add_argument("--duration-ms", type=float, default=1000)
    run.add_argument("--clock-hz", type=int)
    run.add_argument("--startup", choices=("direct", "sdk", "rom"), help="Startup contract; rom executes the selected chip's pinned ROM")
    run.add_argument("--bootrom", type=Path, help="Official RP2040 B2 or RP2350 A2 ROM binary for the selected board")
    run.add_argument("--trace", type=Path, help="Write complete timestamped events as JSONL")
    run.add_argument("--replay", type=Path)
    run.add_argument("--script", type=Path, help="Execute Python source over the MicroPython UART raw REPL")
    run.add_argument("--save-flash", type=Path, help="Save the final flash binary, including MicroPython files")
    build = commands.add_parser("build", help="Compile a single C source file")
    build.add_argument("source", type=Path)
    build.add_argument("-o", "--output", type=Path, default=Path("build/firmware.elf"))
    build.add_argument("--linker", type=Path)
    build.add_argument('--board', choices=('pico', 'pico2'), default='pico')
    build.add_argument("--startup", choices=("direct", "sdk"), default="direct")
    project = commands.add_parser('build-project', help='Configure/build an existing Pico SDK CMake project')
    project.add_argument('root', type=Path)
    project.add_argument('--list-targets', action='store_true', help='Configure and print target metadata as JSON')
    project.add_argument('--target')
    project.add_argument('--board', choices=('pico', 'pico2'), default='pico')
    project.add_argument('-o', '--output', type=Path)
    project.add_argument('--sdk-path', default='')
    project.add_argument('--compiler', default='')
    project.add_argument('--cmake', default='')
    project.add_argument('--make', default='')
    project.add_argument('--host-cc', default='')
    project.add_argument('--host-cxx', default='')
    project.add_argument('--configuration', choices=('Debug', 'RelWithDebInfo'), default='Debug')
    project.add_argument('--define', action='append', default=[], metavar='KEY=VALUE')
    sdk = commands.add_parser('sdk', help='Explicitly install/remove the application-managed Pico SDK')
    sdk.add_argument('operation', choices=('install', 'remove', 'status'))
    sdk.add_argument('--archive', type=Path, help='Use a verified local SDK archive')
    sdk.add_argument('--yes', action='store_true', help='Confirm removal of the managed SDK')
    return p


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    commands = {'gui', 'run', 'build', 'build-project', 'sdk'}
    if argv and argv[0] not in commands and (not argv[0].startswith('-') or argv[0] in ('--', '--project', '--screenshot')):
        argv.insert(0, 'gui')
    args = parser().parse_args(argv)
    try:
        if args.command in (None, "gui"):
            location = getattr(args, 'location', None)
            project = getattr(args, 'project', None)
            if location is not None and project is not None:
                raise ValueError('Use a project location or --project, not both')
            project = location if location is not None else project
            if project is not None:
                project = project.expanduser().resolve()
                if not project.exists():
                    raise ValueError(f'Project location does not exist: {project}')
            from .gui.app import launch
            return launch(project, getattr(args, "screenshot", None))
        if args.command == 'sdk':
            from .sdk_install import install_sdk, managed_sdk, owned_sdk, remove_sdk
            if args.operation == 'install':
                print(install_sdk(archive=args.archive, progress=lambda text: print(text, file=sys.stderr)))
            elif args.operation == 'remove':
                if not args.yes:
                    raise ValueError(f'Confirm removal of {managed_sdk()} with --yes; this removes local changes inside that managed SDK')
                remove_sdk(managed_sdk())
                print('Managed SDK removed')
            else:
                print(json.dumps({'path': str(managed_sdk()), 'installed': owned_sdk(managed_sdk())}))
            return 0
        if args.command == 'build-project':
            from .sdk_tools import ToolchainProfile
            from .sdk_projects import ProjectBuilder, SdkProjectSpec
            definitions = {}
            for definition in args.define:
                if '=' not in definition:
                    raise ValueError('--define expects KEY=VALUE')
                key, value = definition.split('=', 1)
                definitions[key] = value
            if not args.list_targets and not args.target:
                raise ValueError('Choose --target or --list-targets')
            profile = ToolchainProfile.discover(board=args.board, **{name: getattr(args, name) for name in
                ('sdk_path', 'compiler', 'cmake', 'make', 'host_cc', 'host_cxx')})
            builder = ProjectBuilder(SdkProjectSpec(str(args.root), args.target, args.configuration, definitions),
                profile, target=args.board, log=lambda text: print(text, end='', file=sys.stderr))
            try:
                if args.list_targets:
                    print(json.dumps([{key: value for key, value in asdict(target).items() if key != 'compile_commands'}
                                      for target in builder.configure()], indent=2))
                else:
                    result = builder.build(args.output or Path('build') / (args.target + '.elf'))
                    if not result.manifest.verified:
                        raise RuntimeError('Build inputs changed; rebuild before loading: ' + '; '.join(result.manifest.reasons))
                    print(result.path)
                return 0
            except KeyboardInterrupt:
                builder.cancel()
                return 130
        if args.command == "build":
            from .build import build, SdkFirmwareBuild
            from .targets import get_target, starter_linker
            target = get_target(args.board)
            if args.startup == "sdk":
                if args.linker is not None:
                    raise ValueError("SDK builds use the SDK linker script; omit --linker")
                print(SdkFirmwareBuild(args.source, args.output, target=target).finish(), end="")
                print(args.output)
                return 0
            linker = args.linker
            if linker is None:
                linker = args.output.parent / "direct.ld"
                linker.parent.mkdir(parents=True, exist_ok=True)
                linker.write_text(starter_linker(target))
            print(build(args.source, args.output, linker, target=target), end="")
            print(args.output)
            return 0
        from .controller import Simulation
        from .engine import Stop
        from .project import Project
        from . import demo
        import math
        if not math.isfinite(args.duration_ms) or not 0 < args.duration_ms <= 86_400_000:
            raise ValueError("duration-ms must be positive and at most one day")
        project = Project.load(args.project) if args.project else Project.for_board(args.board or 'pico')
        if args.board and args.board != project.board:
            raise ValueError('--board must match the project board')
        if args.clock_hz is not None:
            project.clock_hz = args.clock_hz
        if args.startup is not None:
            project.startup = args.startup
        elif args.project is None and args.firmware and args.firmware.suffix.lower() in ('.uf2', '.bin'):
            project.startup = 'rom'
        if args.bootrom is not None:
            project.bootrom = str(args.bootrom.resolve())
        if args.script and args.replay:
            raise ValueError('Use either --script or --replay')
        if args.script and project.startup != 'rom':
            raise ValueError('--script requires ROM startup and MicroPython UART firmware')
        simulation = Simulation(project)
        trace = None
        try:
            simulation.engine.require_execution()
            image = args.firmware or (project.resolve(project.firmware) if project.firmware else None)
            if project.target.native_id == 1 and image is None and project.builtin != 'micropython':
                raise ValueError('Pico 2 requires a built direct-load ELF or a verified SDK ELF; build the project before running')
            if project.sdk_project and image is None:
                raise ValueError('SDK project requires a built firmware ELF; configure/build it first')
            simulation.load(image or demo.image(project.builtin, target=project.target))
            deadline = int(args.duration_ms * 1_000_000)
            trace = args.trace.open("w") if args.trace else None
            transfer = None
            if args.script:
                from .repl import PythonTransfer
                transfer = PythonTransfer(args.script.read_text())

            def consume(events):
                if transfer:
                    transfer.consume(simulation, events)
                for event in events:
                    if trace:
                        trace.write(json.dumps(asdict(event)) + "\n")
                    if event.kind == 2:
                        sys.stdout.write(chr(event.value))

            if args.replay:
                consume(simulation.replay(args.replay, deadline))
            else:
                while simulation.engine.snapshot().time_ns < deadline:
                    if transfer:
                        transfer.advance(simulation)
                    batch_deadline = min(deadline, simulation.engine.snapshot().time_ns + 10_000_000) if transfer else deadline
                    reason = simulation.run(batch_deadline)
                    consume(simulation.engine.events())
                    if transfer and transfer.done:
                        break
                    if reason not in (Stop.BUDGET, Stop.DEADLINE):
                        raise RuntimeError(f"Execution stopped: {reason.name}")
                if transfer and not transfer.done:
                    raise RuntimeError('Python program did not finish before duration-ms; increase the virtual-time limit')
                if transfer and transfer.stderr:
                    raise RuntimeError('Python execution failed: ' + transfer.stderr.decode('utf-8', 'replace'))
            state = simulation.engine.snapshot()
            if state.dropped_events:
                raise RuntimeError(f"Trace overflow: {state.dropped_events} events lost")
            if args.save_flash:
                args.save_flash.write_bytes(simulation.engine.flash_image())
            print(json.dumps({"time_ns": state.time_ns, "instructions": state.instructions,
                              "pc": f"0x{state.registers[15]:08x}", "gpio25": state.pin(25).name}),
                  file=sys.stderr)
            return 0
        finally:
            if trace:
                trace.close()
            simulation.close()
    except (RuntimeError, ValueError, OSError, ImportError) as error:
        print(f"rp2040-sim: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
