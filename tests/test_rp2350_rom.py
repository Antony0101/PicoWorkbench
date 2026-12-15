"""Real pinned A2 reset-to-flash execution, public loading and project identity."""
import json
from pathlib import Path
import shutil
from contextlib import closing

import pytest

from rp2040_sim.build import SdkFirmwareBuild,ROOT,target_build_identity
from rp2040_sim.engine import Engine,Stop,SimulationError
from rp2040_sim.images import bootrom,elf_flash,uf2,validate_image
from rp2040_sim.rp2350_images import ROM_SHA256
from rp2040_sim.sdk_projects import BuildManifest
from rp2040_sim.controller import Simulation
from rp2040_sim.project import Project
from rp2040_sim.project_files import save_folder
from test_rp2350_phase7_images import flash_image


@pytest.fixture(scope='module')
def rom():
    path=ROOT/'.tools/bootrom-rp2350-a2.bin'
    if not path.is_file():pytest.skip('Prepare the official RP2350 A2 ROM locally')
    return bootrom(path,board='pico2')


def finish(e,budget):
    for _ in range(100000):
        stop=e.run(budget=budget)
        if stop!=Stop.BUDGET:return stop
    pytest.fail('A2 ROM did not reach the flash application breakpoint')


@pytest.mark.parametrize('container',['raw','uf2'])
@pytest.mark.parametrize('budget',[1,31,4096])
def test_real_rom_reset_boots_picobin_application_and_reset_repeats(rom,container,budget):
    data=bytes(flash_image())
    if container=='uf2':data=uf2(data,board='pico2')
    with Engine(board='pico2',clock_hz=150_000_000) as e:
        e.load(data,startup='rom',bootrom=rom)
        assert e.snapshot().registers[15]==0x88 and not e.snapshot().instructions
        assert e.snapshot().registers[13]==0xf0000000
        assert finish(e,budget)==Stop.BREAKPOINT
        state=e.snapshot()
        assert state.registers[15]==0x10000082 and state.instructions>10000
        assert e.peek(0,16)==rom[:16] # diagnostic writes to physical ROM were ignored
        assert e.security().secure and e.security().sau_ctrl==1
        e.reset();assert e.snapshot().registers[15]==0x88
        assert finish(e,budget)==Stop.BREAKPOINT
        assert e.snapshot()==state


@pytest.fixture(scope='module')
def sdk_image(tmp_path_factory):
    sdk=ROOT/'build/rp2350-phase2-resources/pico-sdk-2.2.0'
    if not sdk.is_dir() or not shutil.which('arm-none-eabi-gcc'):
        pytest.skip('Pinned SDK and Arm compiler required')
    root=tmp_path_factory.mktemp('a2-sdk-boot')
    source=root/'main.c';source.write_bytes((ROOT/'firmware/rp2350_phase7/unprivileged.c').read_bytes())
    output=root/'firmware.elf'
    SdkFirmwareBuild(source,output,target='pico2',startup='rom',options={'sdk_path':str(sdk)}).finish(timeout=120)
    return output


def test_real_rom_runs_rebuilt_sdk_user_mode_svc_and_mpu_example(rom,sdk_image):
    manifest=BuildManifest.load(sdk_image,board='pico2',startup='rom',rom_sha256=ROM_SHA256)
    assert manifest is not None and manifest.sdk_profile=='rp2350-rom-a2-v1' and manifest.current()
    from rp2040_sim.targets import get_target
    assert manifest.model_version==get_target('pico2').model_version
    expected=b'User MPU: SVC=2 faults=1 CFSR=00000082 value=55667788\r\n'
    outcomes=[]
    for budget in (1,97,4096):
        with Engine(board='pico2',clock_hz=150_000_000) as e:
            e.load(sdk_image,startup='rom',bootrom=rom)
            assert finish(e,budget)==Stop.BREAKPOINT
            events=e.events();assert bytes(x.value for x in events if x.kind==2)==expected
            assert e.faults().cfsr==0x82 and e.snapshot().gpio_out&(1<<25)
            outcomes.append((e.snapshot(),events,e.security()))
    assert outcomes[0]==outcomes[1]==outcomes[2]


def test_rom_project_folder_relocation_and_replay_identity(rom,tmp_path):
    image=tmp_path/'firmware.uf2';image.write_bytes(uf2(bytes(flash_image()),board='pico2'))
    rom_path=tmp_path/'a2.bin';rom_path.write_bytes(rom)
    project=Project(board='pico2',startup='rom',firmware=str(image),bootrom=str(rom_path),builtin='')
    (tmp_path/'saved').mkdir()
    saved=save_folder(project,tmp_path/'saved','/* source retained */')
    moved=tmp_path/'relocated';shutil.move(str(tmp_path/'saved'),moved)
    reopened=Project.load(moved/'circuit.json')
    with closing(Simulation(reopened)) as sim:
        sim.load(reopened.resolve(reopened.firmware))
        recording=tmp_path/'replay.json';sim.export_recording(recording)
        doc=json.loads(recording.read_text())
        assert doc['startup']=='rp2350-a2-rom' and doc['target']['rom_sha256']==ROM_SHA256
        assert doc['target']['sdk_profile']=='rp2350-rom-a2-v1'
        with pytest.raises(ValueError,match='Replay interrupted: BREAKPOINT'):
            sim.replay(recording,1_000_000_000,budget=4096)
        assert sim.engine.snapshot().stop==Stop.BREAKPOINT
    identity=target_build_identity(board='pico2',startup='rom')
    assert identity['rom_sha256']==ROM_SHA256 and identity['sdk_profile']=='rp2350-rom-a2-v1'


def test_bad_rom_or_image_keeps_public_engine_unchanged(rom):
    with Engine(board='pico2') as e:
        e.load(bytes(flash_image()),startup='rom',bootrom=rom)
        e.step();before=e.snapshot()
        with pytest.raises(SimulationError,match='A2'):
            e.load(bytes(flash_image()),startup='rom',bootrom=bytes(32768))
        with pytest.raises(SimulationError,match='PICOBIN'):
            e.load(bytes(256),startup='rom',bootrom=rom)
        assert e.snapshot()==before
