#!/usr/bin/env python3
"""Install this checkout's PicoWorkbench shell command and desktop launchers."""
import argparse
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MARKER = 'Installed by PicoWorkbench tools/install_desktop.py'


def write_owned(path, content, mode=0o644):
    if path.exists() and MARKER.encode() not in path.read_bytes():
        raise ValueError(f'Refusing to replace an unrelated file: {path}')
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(content)
    try:
        temporary.chmod(mode)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def desktop_argument(path):
    # Quote the Exec argument, then escape the desktop entry's string layer.
    text = str(path).replace('%', '%%')
    text = ''.join('\\'+c if c in '\\"`$' else c for c in text)
    return '"' + text.replace('\\', '\\\\') + '"'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--python', type=Path, default=ROOT/'.venv/bin/python', help='Python environment with PicoWorkbench and GUI dependencies installed')
    parser.add_argument('--bin-dir', type=Path, default=Path.home()/'.local/bin')
    parser.add_argument('--data-dir', type=Path, default=Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share'))
    parser.add_argument('--desktop-dir', type=Path, help='Desktop shortcut directory (defaults to XDG desktop or ~/Desktop)')
    parser.add_argument('--no-desktop', action='store_true', help='Install the application-menu entry without a desktop-folder copy')
    args = parser.parse_args(argv)
    try:
        # Keep the venv path: resolving the interpreter symlink selects system Python.
        python = args.python.expanduser().absolute()
        if not python.is_file():
            raise ValueError(f'Python not found: {python}; install the app in .venv first')
        subprocess.run([str(python), '-c', 'import rp2040_sim.cli; import PySide6.QtWidgets'], check=True)
        command = args.bin_dir.expanduser().absolute()/'picoworkbench'
        data = args.data_dir.expanduser().absolute()
        icon = data/'icons/hicolor/scalable/apps/picoworkbench.svg'
        entry = data/'applications/picoworkbench.desktop'
        desktop = args.desktop_dir
        if desktop is None:
            xdg = shutil.which('xdg-user-dir')
            result = subprocess.run([xdg, 'DESKTOP'], capture_output=True, text=True) if xdg else None
            desktop = Path(result.stdout.strip()).expanduser() if result and result.returncode == 0 and result.stdout.strip() else Path.home()/'Desktop'
            if desktop == Path.home():
                desktop = Path.home()/'Desktop'
        desktop = desktop.expanduser().absolute()/'picoworkbench.desktop'
        for path in (python, command, icon, entry, desktop):
            if '\n' in str(path) or '\r' in str(path):
                raise ValueError('Launcher paths must not contain newlines')
        wrapper = f'#!/bin/sh\n# {MARKER}\nexec {shlex.quote(str(python))} -m rp2040_sim "$@"\n'
        launch = ('[Desktop Entry]\nType=Application\nName=PicoWorkbench\n'
                  'Comment=Design circuits and run Pico or Pico 2 firmware\n'
                  f'# {MARKER}\nExec={desktop_argument(command)} %f\n'
                  f'Icon={str(icon).replace(chr(92), chr(92)*2)}\n'
                  'Terminal=false\nStartupNotify=true\nStartupWMClass=picoworkbench\n'
                  'Categories=Development;IDE;\nKeywords=Pico;RP2040;RP2350;MicroPython;\n')
        outputs = [(command, wrapper, 0o755), (icon, (ROOT/'python/rp2040_sim/assets/picoworkbench.svg').read_text(), 0o644), (entry, launch, 0o644)]
        if not args.no_desktop:
            outputs.append((desktop, launch, 0o755))
        # Check conflicts before writing any of the launchers.
        for path, _, _ in outputs:
            if path.exists() and MARKER.encode() not in path.read_bytes():
                raise ValueError(f'Refusing to replace an unrelated file: {path}')
        for path, text, mode in outputs:
            write_owned(path, text, mode)
            print(f'Installed {path}')
        update = shutil.which('update-desktop-database')
        if update:
            subprocess.run([update, str(entry.parent)], check=True)
        if str(command.parent) not in os.environ.get('PATH', '').split(os.pathsep):
            print(f'Add this directory to your shell PATH: {command.parent}')
        print('Run: picoworkbench [project-folder-or-file]')
        return 0
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f'Launcher installation failed: {error}\n')


if __name__ == '__main__':
    raise SystemExit(main())
