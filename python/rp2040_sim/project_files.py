"""Save editable projects and their local artifacts in a selected directory."""
from contextlib import ExitStack
from copy import deepcopy
from .sd_storage import Media, copy_image
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import os
import shutil

from . import demo
from .targets import starter_linker


EXCLUDED = {'.git', '.venv', '.tools', '__pycache__', '.pytest_cache', 'build', 'dist',
            'CMakeFiles'}


def _tree_files(root, destination):
    for directory, names, files in os.walk(root):
        directory = Path(directory)
        names[:] = [name for name in names if name not in EXCLUDED and
                    not name.startswith(('cmake-build-', '.picoworkbench-save-')) and
                    not (directory / name / 'CMakeCache.txt').is_file() and
                    not (directory / name).is_symlink() and
                    (directory / name).resolve() != destination]
        for name in files:
            if name == '.git':
                continue
            path = directory / name
            relative = path.relative_to(root)
            if relative.parts[0] == 'checks' and path.is_symlink():
                continue
            if relative.parent == Path('storage') and path.suffix == '.img':
                continue  # Card images have their own sparse staging path.
            yield relative, path.read_bytes()


def _write_files(folder, files):
    """Stage all writes before replacement; restore previous files on failure."""
    with TemporaryDirectory(prefix='.picoworkbench-save-', dir=folder) as temporary:
        stage = Path(temporary)
        pending = []
        for relative, data in files.items():
            target = folder / relative
            if target.is_symlink() or not target.resolve().is_relative_to(folder):
                raise ValueError(f'Project file points outside the selected folder: {relative}')
            if isinstance(data, Media) and target.exists():
                raise ValueError(f'Refusing to overwrite existing media: {relative}')
            if target.exists() and target.stat().st_size == len(data) and target.read_bytes() == data:
                continue
            staged, backup = stage / 'new' / relative, stage / 'old' / relative
            staged.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(data, Media):
                copy_image(data.ensure(), staged, data.size)
            else:
                staged.write_bytes(data)
            existed = target.exists()
            if existed:
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, backup)
                shutil.copymode(target, staged)
            target.parent.mkdir(parents=True, exist_ok=True)
            pending.append((target, staged, backup, existed))
        committed = []
        try:
            for item in pending:
                target, staged, _, _ = item
                os.replace(staged, target)
                committed.append(item)
        except OSError:
            for target, _, backup, existed in reversed(committed):
                if existed:
                    os.replace(backup, target)
                else:
                    target.unlink()
            raise


def write_project(project, path, files):
    """Save the card and document together, then switch live handles to the new files."""
    document = project._document(path)
    root = project.path.parent if project.path else None
    folder = path.parent
    cards = []
    with ExitStack() as locks:
        for component, entry in zip(project.components, document['components']):
            if not component.sd:
                continue
            media = component.sd.bind(root)
            locks.enter_context(media.lock)
            original = media.ensure()
            if (folder / 'storage').is_symlink():
                raise ValueError('Cannot save SD images through a symlink')
            if original.parent == folder / 'storage':
                relative = original.relative_to(folder)
            else:
                relative = Path('storage') / (component.id + '.img')
                number = 1
                while (folder / relative).exists() or relative in files:
                    relative = Path('storage') / f'{component.id}-{number}.img'
                    number += 1
                files[relative] = media
            entry['sd']['image'] = str(relative)
            cards.append((component.sd, relative))
        if path.parent.name == 'storage' and path.suffix == '.img':
            raise ValueError('Choose a JSON document outside the disk images')
        files[Path(path.name)] = (json.dumps(document, indent=2) + '\n').encode()
        _write_files(folder, files)
        for config, relative in cards:
            config.media.attach(folder / relative)
            config.image = str(relative)
        project._saved(document, path)


def save_folder(project, folder, source_text, *, checks=None):
    """Return a saved copy, leaving the current project intact on failure."""
    project.validate()
    target = project.target
    folder = Path(folder).resolve()
    if not folder.is_dir():
        raise ValueError('Choose an existing project folder, or create one in the folder picker.')
    saved = deepcopy(project)
    files = {}
    new_folder = bool(project.folder_project and project.path and not project.path.exists())
    def destination(relative):
        if not new_folder:
            return relative
        original, index = relative, 2
        while (folder / relative).exists():
            relative = original.with_name(f'{original.stem}-{index}{original.suffix}')
            index += 1
        return relative
    source = project.resolve(project.source).resolve() if project.source else None
    if project.folder_project and project.path and project.path.parent != folder:
        files.update(_tree_files(project.path.parent, folder))
    if project.sdk_project:
        root = project.resolve(project.sdk_project.root).resolve()
        if not (root / 'CMakeLists.txt').is_file():
            raise ValueError('The attached SDK project is missing its CMakeLists.txt.')
        if source and not source.is_relative_to(root):
            raise ValueError('Select a source inside the SDK project before saving a project folder.')
        if root != folder:
            files.update(_tree_files(root, folder))
        saved.sdk_project.root = str(folder)
        relative_source = source.relative_to(root) if source else None
    else:
        if source and project.folder_project and project.path and source.is_relative_to(project.path.parent):
            relative_source = source.relative_to(project.path.parent)
        else:
            relative_source = Path(source.name if source else 'main.py' if project.builtin == 'micropython' else 'main.c')
            relative_source = destination(relative_source)
    if relative_source is not None:
        files[relative_source] = source_text.encode('utf-8')
        saved.source = str(folder / relative_source)
    else:
        saved.source = ''
    saved.source_text = None if relative_source is not None else source_text

    for key, default in (('firmware', 'firmware'), ('linker', 'direct'), ('bootrom', 'bootrom')):
        value = getattr(project, key)
        if value:
            original = project.resolve(value)
            relative = Path(default + original.suffix)
            content = original.read_bytes()
            if target.board != 'pico':
                if key == 'firmware':
                    from .images import validate_image
                    provenance = None
                    if content.startswith(b'\x7fELF') and project.startup in ('sdk','rom'):
                        from .sdk_projects import BuildManifest
                        provenance = BuildManifest.load(original, target=target, startup=project.startup)
                        if provenance is None and project.startup=='sdk':
                            raise ValueError('Pico 2 SDK firmware is missing a matching verified build manifest')
                        if provenance is not None:
                            files[Path(str(relative)+'.manifest.json')] = (json.dumps(provenance.to_dict(), indent=2)+'\n').encode()
                    validate_image(content, target=target, startup=project.startup, provenance=provenance)
                    if project.startup=='rom' and content.startswith(b'\x7fELF'):
                        from .images import elf_flash
                        elf_flash(content,target=target)
                elif key == 'bootrom':
                    from .images import bootrom
                    bootrom(content,target=target)
            files[relative] = content
            setattr(saved, key, str(folder / relative))
        elif key == 'firmware' and not project.sdk_project and (target.board == 'pico' or project.builtin == 'micropython'):
            relative = Path('firmware.uf2' if project.builtin == 'micropython' else 'firmware.elf')
            relative = destination(relative)
            files[relative] = demo.image(project.builtin, target=target)
            saved.firmware = str(folder / relative)
        elif key == 'linker' and not project.sdk_project and project.build_mode == 'direct':
            relative = destination(Path('direct.ld'))
            files[relative] = starter_linker(target).encode('utf-8')
            saved.linker = str(folder / relative)
    saved.folder_project = True
    if project.builtin == 'micropython' and saved.firmware:
        relative = Path(saved.firmware).relative_to(folder)
        metadata = demo.provenance(board=target.board)
        import hashlib
        if hashlib.sha256(files[relative]).hexdigest() == metadata['uf2_sha256']:
            files[Path(str(relative)+'.provenance.json')] = (json.dumps(metadata, indent=2)+'\n').encode()
    path = folder / 'circuit.json'
    if checks is not None:
        checks.add_to_save(folder, files)
    write_project(saved, path, files)
    if checks is not None:
        checks.bind(saved)
    return saved
