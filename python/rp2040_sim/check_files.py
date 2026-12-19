"""Project-local suites and their inputs. Pending edits belong to the document."""
from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path
import re

from .verification import MAX_FILE, parse_suite, relative_file


def local_path(root, name):
    path = root
    if path.is_symlink():
        raise ValueError('The checks directory must be inside this project')
    for part in relative_file(name).split('/'):
        path = path / part
        if path.is_symlink():
            raise ValueError(f'Symbolic links are unavailable in checks/{name}')
    return path


def read_limited(path):
    if not path.is_file():
        raise ValueError(f'Missing verification file {path.name}')
    with path.open('rb') as stream:
        data = stream.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise ValueError(f'{path.name} exceeds the 16 MiB input limit')
    return data


@dataclass(frozen=True)
class Inputs:
    root: Path | None
    pending: dict[str, bytes]

    def read(self, name):
        relative_file(name)
        if name in self.pending:
            return self.pending[name]
        if self.root is None:
            raise ValueError(f'Missing verification file {name}')
        return read_limited(local_path(self.root, name))


def encode(suite):
    data = (json.dumps(suite, indent=2, ensure_ascii=False) + '\n').encode()
    if len(data) > MAX_FILE:
        raise ValueError('Suite exceeds 16 MiB. Use a separate pattern file.')
    parse_suite(data)
    return data


class CheckStore:
    """The widget layout stores only a suite filename, never host paths or bytes."""

    def __init__(self, project):
        self.root = None
        self.pending = {}
        self.base = {}
        self.revisions = {}
        self.bind(project)

    def bind(self, project):
        self.root = (project.path.parent / 'checks' if project.path and
                     (project.folder_project or project.path.name == 'circuit.json') else None)
        self.discard()

    def inputs(self):
        return Inputs(self.root, self.pending.copy())

    def names(self):
        names = {n for n in self.pending if n.endswith('.json') and '/' not in n}
        try:
            if self.root and self.root.is_dir() and not self.root.is_symlink():
                names.update(p.name for p in self.root.glob('*.json') if p.is_file() and not p.is_symlink())
        except OSError:
            # Keep other dashboards usable. Reading or saving the suite reports the error.
            pass
        return sorted(names, key=str.casefold)

    def disk_stamp(self, name):
        if self.root:
            try:
                s = local_path(self.root, name).stat()
                return s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns
            except FileNotFoundError:
                pass
            except (OSError, ValueError) as error:
                return str(error)

    def conflicts(self):
        return [key for key, stamp in self.base.items() if stamp != self.disk_stamp(key)]

    def stamp(self, names):
        return tuple((n, self.revisions.get(n, 0), self.disk_stamp(n)) for n in names)

    def available_name(self, name, additions=()):
        name = relative_file(name)
        path = Path(name)
        index = 1
        while True:
            stamp = self.disk_stamp(name)
            if isinstance(stamp, str):
                raise ValueError(stamp)
            if stamp is None and name not in additions and name not in self.pending:
                return name
            index += 1
            name = str(path.with_name(f'{path.stem}-{index}{path.suffix}'))

    def stage(self, changes):
        for key in changes:
            relative_file(key)
            if self.root:
                local_path(self.root, key)
        for key, data in changes.items():
            if key not in self.base:
                self.base[key] = self.disk_stamp(key)
            self.pending[key] = data
            self.revisions[key] = self.revisions.get(key, 0) + 1

    def discard(self, names=None):
        for key in list(self.pending) if names is None else names:
            self.pending.pop(key, None)
            self.base.pop(key, None)
            self.revisions.pop(key, None)

    def create(self, title, checks=(), additions=None):
        stem = re.sub(r'[^A-Za-z0-9_-]+', '-', title).strip('-')[:80] or 'suite'
        name = self.available_name(stem + '.json', additions or ())
        self.update(name, dict(version=1, name=title), list(checks), additions)
        return name

    def suite(self, name):
        return parse_suite(self.inputs().read(name))

    def import_pattern(self, path, additions):
        path = Path(path)
        if path.suffix.lower() == '.json':
            raise ValueError('Choose a binary or text pattern. Use Load for JSON suites.')
        if self.root and path.resolve().is_relative_to(self.root.resolve()):
            key = path.resolve().relative_to(self.root.resolve()).as_posix()
            self.inputs().read(key)
            return key
        key = self.available_name(path.name, additions)
        additions[key] = read_limited(path)
        return key

    def import_suite(self, path):
        path = Path(path)
        if self.root and path.parent.resolve() == self.root.resolve():
            self.suite(path.name)
            return path.name
        suite = parse_suite(read_limited(path))
        additions, renamed = {}, {}
        for row in suite['checks']:
            if 'file' in row:
                key = row['file']
                if key not in renamed:
                    source = local_path(path.parent, key)
                    renamed[key] = self.import_pattern(source, additions)
                row['file'] = renamed[key]
        name = self.available_name(path.stem + '.json', additions)
        additions[name] = encode(suite)
        self.stage(additions)
        return name

    def update(self, name, suite, rows, additions=None):
        updated = deepcopy(suite)
        updated['checks'] = rows
        self.stage({**(additions or {}), name: encode(updated)})

    def add_to_save(self, folder, files):
        destination = folder / 'checks'
        if self.root == destination:
            conflicts = self.conflicts()
            if conflicts:
                raise ValueError(f'External change in checks/{conflicts[0]}. Reload or save to another folder.')
        elif self.root and self.root.is_dir() and not self.root.is_symlink():
            for path in self.root.rglob('*'):
                if path.is_file() and not path.is_symlink():
                    key = path.relative_to(self.root).as_posix()
                    rel = Path('checks') / key
                    if rel not in files:
                        files[rel] = local_path(self.root, key).read_bytes()
        for key, data in self.pending.items():
            local_path(destination, key)
            files[Path('checks') / key] = data
        if self.root != destination:
            for rel, data in files.items():
                if rel.parts[0] == 'checks' and len(rel.parts) > 1:
                    target = local_path(destination, rel.relative_to('checks').as_posix())
                    if target.exists() and (target.stat().st_size != len(data) or target.read_bytes() != data):
                        raise ValueError(f'Choose another folder to avoid replacing {rel}')

    def save(self):
        from .project_files import _write_files
        files = {}
        self.add_to_save(self.root.parent, files)
        _write_files(self.root.parent, files)
        self.discard()

