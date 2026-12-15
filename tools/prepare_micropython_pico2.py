"""Build the separate hash-pinned Pico 2 Arm Secure MicroPython UART profile."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import shutil
import shlex
import subprocess
import sys
import tarfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'python'))
sys.path.insert(0,str(ROOT/'tools'))
from prepare_micropython import SOURCES,prepare_source,digest
from rp2040_sim.build import compiler
from rp2040_sim.images import elf_flash,uf2,validate_elf
from rp2040_sim.rp2350_images import ROM_SHA256,inspect_flash
from rp2040_sim.sdk_build import cmake_command
from rp2040_sim.targets import get_target

PROFILE=ROOT/'firmware/micropython_pico2'

def verify_sources():
    """Do not attest local vendor edits as the hash-pinned upstream sources."""
    for name,repo,revision,sha,destination in SOURCES:
        archive=ROOT/f'.tools/downloads/{name}.tar.gz'
        if digest(archive)!=sha:raise RuntimeError(f'Source archive changed: {name}')
        with tarfile.open(archive) as bundle:
            for member in bundle:
                if not member.isfile():continue
                relative=member.name.partition('/')[2]
                path=ROOT/destination/relative
                if not path.is_file() or path.read_bytes()!=bundle.extractfile(member).read():
                    raise RuntimeError(f'Vendor source differs from pinned archive: {path}')

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'build/micropython-pico2-uart')
    parser.add_argument('--no-package',action='store_true',help='Build/probe without replacing packaged assets')
    args=parser.parse_args()
    for item in SOURCES:prepare_source(*item)
    verify_sources()
    mp=ROOT/'.tools/micropython-1.26.1';sdk=ROOT/'.tools/pico-sdk-micropython-1.26.1'
    env=dict(os.environ,SOURCE_DATE_EPOCH='1757548800',MICROPY_GIT_TAG='v1.26.1')
    env.pop('MICROPY_GIT_HASH',None) # archive builds must not inherit the workspace Git identity
    for name in ('CFLAGS','CXXFLAGS','CPPFLAGS','LDFLAGS'):env.pop(name,None)
    subprocess.run(['make','-C',str(mp/'mpy-cross'),'-j4'],env=env,check=True)
    cc=compiler();cc=str(Path(shutil.which(cc) or cc).resolve())
    output=args.output.resolve();output.mkdir(parents=True,exist_ok=True);command=cmake_command()
    compiler_version=subprocess.check_output([cc,'--version'],text=True).splitlines()[0]
    profile_hashes={p.name:digest(p) for p in sorted(PROFILE.iterdir()) if p.is_file()}
    identity={'profile':profile_hashes,'compiler':compiler_version,'compiler_path':cc,
              'compiler_sha256':digest(Path(cc)),
              'sources':[(item[0],item[3]) for item in SOURCES],'platform':'rp2350-arm-s',
              'git_tag':env['MICROPY_GIT_TAG'],'source_date_epoch':env['SOURCE_DATE_EPOCH']}
    cache=output/('build-'+hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()[:16])
    subprocess.run(command+['-S',str(mp/'ports/rp2'),'-B',str(cache),
        f'-DPICO_SDK_PATH_OVERRIDE={sdk}',f'-DPICO_TOOLCHAIN_PATH={Path(cc).parent.parent}',
        '-DPICO_NO_PICOTOOL=1','-DMICROPY_BOARD=SIM_PICO2_ARM',
        '-DPICO_PLATFORM=rp2350-arm-s',f'-DMICROPY_BOARD_DIR={PROFILE}',
        f'-DMICROPY_LIB_DIR={PROFILE}',f'-DPython3_EXECUTABLE={sys.executable}',
        '-DCMAKE_EXPORT_COMPILE_COMMANDS=ON'],env=env,check=True)
    subprocess.run(command+['--build',str(cache),'--parallel','4'],env=env,check=True)
    target=get_target('pico2');elf=(cache/'firmware.elf').read_bytes()
    attributes=validate_elf(elf,target=target)['attributes']
    if attributes.get('TAG_CPU_ARCH')!=17 or attributes.get('TAG_ABI_VFP_ARGS',0)!=0:
        raise RuntimeError('MicroPython requires Armv8-M Mainline and the softfp ABI')
    commands=cache/'compile_commands.json'
    architecture=[arg for arg in shlex.split(json.loads(commands.read_text())[0]['command'])
                  if arg.startswith(('-mcpu=','-march=','-mthumb','-mfloat-abi=','-mfpu=','-mcmse'))]
    (output/'firmware.elf').write_bytes(elf)
    flash=elf_flash(elf,target=target);image=uf2(flash,target=target)
    if len(flash)>1024*1024:raise RuntimeError('Firmware overlaps the LittleFS partition')
    from io import BytesIO
    from elftools.elf.elffile import ELFFile
    symbols=ELFFile(BytesIO(elf)).get_section_by_name('.symtab')
    memory={s.name:s['st_value'] for s in symbols.iter_symbols() if s.name in (
        '__GcHeapStart','__GcHeapEnd','__StackBottom','__StackTop','__data_start__','__data_end__')}
    if not (target.ram_base<=memory['__GcHeapStart']<memory['__GcHeapEnd']<=memory['__StackBottom']<memory['__StackTop']<=target.ram_end):
        raise RuntimeError('MicroPython heap/stack exceeds Pico 2 SRAM')
    (output/'firmware.uf2').write_bytes(image);(output/'firmware.bin').write_bytes(flash)
    manifest={'schema':1,'version':'1.26.1','board':target.board,'chip':target.chip,
        'arm_profile':target.arm_profile,'model_version':target.model_version,'startup':'rom',
        'profile':'SIM_PICO2_ARM UART; USB disabled','rom_sha256':ROM_SHA256,
        'compiler':compiler_version,'build_identity':identity,'compiler_architecture_flags':architecture,
        'elf_attributes':attributes,'compile_commands_sha256':digest(commands),
        'sources':{name:{'repository':repo,'revision':revision,'archive_sha256':sha} for name,repo,revision,sha,_ in SOURCES},
        'profile_sha256':profile_hashes,
        'uf2_sha256':hashlib.sha256(image).hexdigest(),'elf_sha256':hashlib.sha256(elf).hexdigest(),
        'flash_sha256':hashlib.sha256(flash).hexdigest(),'image':inspect_flash(flash),
        'flash_size':target.flash_size,'ram_size':target.ram_size,'memory_symbols':memory,'filesystem_offset':1024*1024,
        'filesystem_size':3*1024*1024,'source_date_epoch':env['SOURCE_DATE_EPOCH']}
    (output/'provenance.json').write_text(json.dumps(manifest,indent=2)+'\n')
    if not args.no_package:
        assets=ROOT/'python/rp2040_sim/assets'
        (assets/'micropython-pico2.uf2.hex').write_text(image.hex()+'\n')
        (assets/'micropython-pico2-provenance.json').write_text(json.dumps(manifest,indent=2)+'\n')
        shutil.copyfile(PROFILE/'blink.py',assets/'micropython-pico2.py')
        notices=[('MicroPython 1.26.1',mp/'LICENSE'),('MbedTLS',mp/'lib/mbedtls/LICENSE'),
                 ('TinyUSB',mp/'lib/tinyusb/LICENSE'),('Pico SDK',sdk/'LICENSE.TXT')]
        text='PICO 2 MICROPYTHON FIRMWARE NOTICES\nSee also SDK-NOTICES.txt for compiler/C runtime notices.\n'
        for name,path in notices:text+='\n===== '+name+' =====\n'+path.read_text()+'\n'
        cmsis=sdk/'src/rp2_common/cmsis/stub/CMSIS/Core/Include/core_cm33.h'
        text+='\n===== CMSIS Cortex-M33 attribution (Apache-2.0, full text above) =====\n'+cmsis.read_text().split('*/',1)[0]+'*/\n'
        (assets/'MICROPYTHON-PICO2-NOTICES.txt').write_text(text)
    print(f'Built Pico 2 Arm UART profile: {len(image)} UF2 bytes; SHA256 {manifest["uf2_sha256"]}',flush=True)

if __name__=='__main__':main()
