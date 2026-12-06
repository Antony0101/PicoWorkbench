import json
from pathlib import Path

import pytest

from rp2040_sim.project import Component, Project
from rp2040_sim.project_files import save_folder
from rp2040_sim import demo


def test_project_roundtrip_and_relative_path_rebase(tmp_path):
    project = Project.demo()
    image = tmp_path / "original" / "firmware.elf"
    image.parent.mkdir()
    image.write_bytes(b"test")
    project.firmware = str(image)
    destination = tmp_path / "projects"
    destination.mkdir()
    project.save(destination / "circuit.json")
    saved = Project.load(destination / "circuit.json")
    assert saved.resolve(saved.firmware).resolve() == image
    assert saved.groups() == project.groups()
    new_dir = tmp_path / "another"
    new_dir.mkdir()
    saved.save(new_dir / "circuit.json")
    assert saved.resolve(saved.firmware).resolve() == image


def test_graph_uses_ids_not_geometry():
    project = Project.demo()
    before = project.groups()
    project.components[0].x += 200
    project.components[0].y -= 200
    assert project.groups() == before


def test_project_preserves_uncompiled_editor_source(tmp_path):
    project = Project.demo()
    project.source_text = 'void reset_handler(void) { /* unsaved edits */ }\n'
    path = tmp_path / "circuit.json"
    project.save(path)
    assert Project.load(path).source_text == project.source_text


def test_folder_save_materializes_source_firmware_and_linker_and_is_portable(tmp_path):
    folder = tmp_path / 'two cores'
    folder.mkdir()
    original = Project.multicore()
    source = demo.source('multicore') + '\n/* edited */\n'
    saved = save_folder(original, folder, source)
    assert original.path is None and not original.folder_project
    assert saved.path == folder / 'circuit.json'
    assert saved.folder_project and saved.source_text is None
    assert (folder / 'main.c').read_text() == source
    assert (folder / 'firmware.elf').read_bytes() == demo.image('multicore')
    assert (folder / 'direct.ld').read_text() == demo.linker()
    document = json.loads(saved.path.read_text())
    assert document['source'] == 'main.c' and document['firmware'] == 'firmware.elf'
    assert document['linker'] == 'direct.ld'
    moved = tmp_path / 'moved project'
    folder.rename(moved)
    reopened = Project.load(moved)
    assert reopened.folder_project
    assert reopened.resolve(reopened.source).read_text() == source
    assert reopened.resolve(reopened.firmware).read_bytes() == demo.image('multicore')


def test_micropython_folder_saves_empty_source_and_firmware(tmp_path):
    saved = save_folder(Project.micropython(), tmp_path, '')
    assert saved.source == 'main.py' and saved.source_text is None
    assert (tmp_path / 'main.py').read_text() == ''
    assert (tmp_path / 'firmware.uf2').read_bytes() == demo.image('micropython')
    assert not (tmp_path / 'direct.ld').exists()


def test_folder_save_copies_bound_files_without_modifying_originals(tmp_path):
    origin, folder = tmp_path / 'origin', tmp_path / 'copy'
    origin.mkdir(); folder.mkdir()
    for name, data in [('program.c', b'old source'), ('custom.ld', b'linker'),
                       ('custom.elf', b'firmware'), ('b2.bin', b'rom')]:
        (origin / name).write_bytes(data)
    project = Project(source=str(origin / 'program.c'), linker=str(origin / 'custom.ld'),
                      firmware=str(origin / 'custom.elf'), bootrom=str(origin / 'b2.bin'))
    saved = save_folder(project, folder, 'new source')
    assert (origin / 'program.c').read_text() == 'old source'
    assert (folder / 'program.c').read_text() == 'new source'
    assert saved.resolve(saved.linker).read_bytes() == b'linker'
    assert saved.resolve(saved.firmware).read_bytes() == b'firmware'
    assert saved.resolve(saved.bootrom).read_bytes() == b'rom'


def test_sdk_folder_save_copies_source_tree_and_preserves_layout(tmp_path):
    from rp2040_sim.sdk_projects import SdkProjectSpec
    root, folder = tmp_path / 'sdk project', tmp_path / 'copy'
    (root / 'src').mkdir(parents=True); folder.mkdir()
    (root / 'CMakeLists.txt').write_text('project(example)\n')
    (root / 'src/main.c').write_text('old source')
    (root / 'src/values.h').write_text('#define VALUE 1\n')
    (root / 'build').mkdir()
    (root / 'build/large-cache').write_text('generated')
    project = Project(startup='sdk', source=str(root / 'src/main.c'),
                      sdk_project=SdkProjectSpec(str(root)))
    saved = save_folder(project, folder, 'new source')
    assert saved.sdk_project.root == '.' and saved.source == 'src/main.c'
    assert (folder / 'src/main.c').read_text() == 'new source'
    assert (folder / 'src/values.h').read_text() == '#define VALUE 1\n'
    assert (folder / 'CMakeLists.txt').read_text() == 'project(example)\n'
    assert (root / 'src/main.c').read_text() == 'old source'
    assert not (folder / 'build').exists() and not saved.firmware
    assert save_folder(saved, folder, 'latest source').source == 'src/main.c'
    assert (folder / 'src/main.c').read_text() == 'latest source'


def test_save_folder_as_copies_extra_files_without_recursing_into_destination(tmp_path):
    first = save_folder(Project.demo(), tmp_path, 'source')
    (tmp_path / 'helper.h').write_text('header')
    destination = tmp_path / 'another project'
    destination.mkdir()
    copied = save_folder(first, destination, 'edited')
    assert (destination / 'helper.h').read_text() == 'header'
    assert (destination / 'main.c').read_text() == 'edited'
    assert not (destination / destination.name).exists()
    assert copied.resolve(copied.firmware).is_file()


def test_folder_save_failure_preserves_existing_files_and_project(tmp_path, monkeypatch):
    import rp2040_sim.project_files as storage
    saved = save_folder(Project.demo(), tmp_path, 'original')
    before = (tmp_path / 'circuit.json').read_bytes()
    replace, calls = storage.os.replace, []

    def fail_once(source, target):
        calls.append(target)
        if len(calls) == 2:
            raise OSError('disk full')
        return replace(source, target)

    monkeypatch.setattr(storage.os, 'replace', fail_once)
    saved.name = 'new name'
    with pytest.raises(OSError, match='disk full'):
        save_folder(saved, tmp_path, 'edited')
    assert (tmp_path / 'main.c').read_text() == 'original'
    assert (tmp_path / 'circuit.json').read_bytes() == before
    assert saved.source == 'main.c'
    assert not list(tmp_path.glob('.picoworkbench-save-*'))


def test_folder_save_missing_artifact_and_symlink_do_not_replace_files(tmp_path):
    project = Project(firmware=str(tmp_path / 'missing.elf'))
    (tmp_path / 'main.c').write_text('keep me')
    with pytest.raises(OSError):
        save_folder(project, tmp_path, 'new source')
    assert (tmp_path / 'main.c').read_text() == 'keep me'
    outside = tmp_path / 'outside.c'
    outside.write_text('outside')
    (tmp_path / 'main.c').unlink()
    (tmp_path / 'main.c').symlink_to(outside)
    with pytest.raises(ValueError, match='outside'):
        save_folder(Project.demo(), tmp_path, 'new source')
    assert outside.read_text() == 'outside'


@pytest.mark.parametrize("edit", [
    lambda p: p.components.append(Component("led1", "led")),
    lambda p: p.wires.append(("pico:GP30", "led1:signal")),
    lambda p: p.wires.append(("led1:signal", "pico:GP25")),
    lambda p: setattr(p.components[0], "kind", "not-a-component"),
    lambda p: setattr(p.components[0], "x", float("nan")),
    lambda p: setattr(p, "clock_hz", -1),
])
def test_invalid_circuits_fail_validation(edit):
    project = Project.demo()
    edit(project)
    with pytest.raises(ValueError):
        project.validate()


def test_schema_rejection(tmp_path):
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps({"schema": 999, "board": "pico"}))
    with pytest.raises(ValueError, match="schema"):
        Project.load(path)


def test_pending_build_startup_preserves_saved_firmware_policy(tmp_path):
    project = Project.demo()
    project.build_startup = 'rom'
    path = tmp_path/'pending.json'
    project.save(path)
    restored = Project.load(path)
    assert restored.startup == 'direct' and restored.build_mode == 'rom'
    document = json.loads(path.read_text())
    document.pop('build_startup')
    path.write_text(json.dumps(document))
    assert Project.load(path).build_mode == 'direct'


@pytest.mark.parametrize('mode', ['invalid', 1, False])
def test_invalid_build_startup_is_rejected(mode):
    project = Project.demo()
    project.build_startup = mode
    with pytest.raises(ValueError, match='Build startup'):
        project.validate()
