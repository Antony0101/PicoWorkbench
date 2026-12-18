"""Build optional line-reporting variants without modifying the pinned UART builds."""
import gzip
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from elftools.elf.elffile import ELFFile
from prepare_micropython import ROOT, SOURCES, compiler, cmake_command, elf_flash, uf2, prepare_source
from prepare_micropython_pico2 import verify_sources
from rp2040_sim.targets import get_target

# Same bytecode prelude layout as the exception handler in MicroPython 1.26.1.
# No UART traffic or allocation. Only raw-REPL source has the <stdin> filename.
TRACE = """
volatile uint32_t workbench_line;
static __attribute__((noinline)) void workbench_tick(mp_code_state_t *frame, const byte *pc) {
    #if MICROPY_EMIT_BYTECODE_USES_QSTR_TABLE
    qstr file = frame->fun_bc->context->constants.qstr_table[0];
    #else
    qstr file = frame->fun_bc->context->constants.source_file;
    #endif
    if (file != MP_QSTR__lt_stdin_gt_) {
        workbench_line = 0;
        return;
    }
    const byte *p = frame->fun_bc->bytecode;
    MP_BC_PRELUDE_SIG_DECODE(p);
    MP_BC_PRELUDE_SIZE_DECODE(p);
    const byte *end = p + n_info;
    for (size_t i = 0; i < 1 + n_pos_args + n_kwonly_args; ++i) {
        p = mp_decode_uint_skip(p);
    }
    workbench_line = mp_bytecode_get_source_line(p, end, pc - (end + n_cell));
}
#define TRACE(ip) workbench_tick(code_state, ip)
"""


def main():
    for source in SOURCES:
        prepare_source(*source)
    verify_sources()
    root = ROOT / 'build/python-trace'
    mp = root / 'micropython'
    shutil.copytree(ROOT / '.tools/micropython-1.26.1', mp, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns('build', '__pycache__'))
    vm = mp / 'py/vm.c'
    original = vm.read_text()
    assert original.count('#define TRACE(ip)\n') == 1
    vm.write_text(original.replace('#define TRACE(ip)\n', TRACE))
    env = dict(os.environ, SOURCE_DATE_EPOCH='1757548800', MICROPY_GIT_TAG='v1.26.1')
    env.pop('MICROPY_GIT_HASH', None)
    subprocess.run(['make', '-C', str(mp / 'mpy-cross'), '-j4'], env=env, check=True)
    cc = Path(shutil.which(compiler())).resolve()
    sdk = ROOT / '.tools/pico-sdk-micropython-1.26.1'
    assets = ROOT / 'python/rp2040_sim/assets'
    for board in ('pico', 'pico2'):
        target = get_target(board)
        output = root / board
        profile = ROOT / 'firmware' / ('micropython_pico2' if board == 'pico2' else 'micropython')
        options = ['-DMICROPY_BOARD=SIM_PICO2_ARM', '-DPICO_PLATFORM=rp2350-arm-s'] if board == 'pico2' else ['-DMICROPY_BOARD=SIM_PICO']
        subprocess.run(cmake_command() + ['-S', str(mp/'ports/rp2'), '-B', str(output),
            f'-DPICO_SDK_PATH_OVERRIDE={sdk}', f'-DPICO_TOOLCHAIN_PATH={cc.parent.parent}',
            '-DPICO_NO_PICOTOOL=1', *options, f'-DMICROPY_BOARD_DIR={profile}',
            f'-DMICROPY_LIB_DIR={profile}', f'-DPython3_EXECUTABLE={sys.executable}'], env=env, check=True)
        subprocess.run(cmake_command() + ['--build', str(output), '--parallel', '6'], env=env, check=True)
        elf = (output / 'firmware.elf').read_bytes()
        table = ELFFile(BytesIO(elf)).get_section_by_name('.symtab')
        address = table.get_symbol_by_name('workbench_line')[0]['st_value']
        assert target.ram_base <= address <= target.ram_end - 4
        flash = elf_flash(elf, target=target)
        assert len(flash) <= target.flash_size - (3*1024*1024 if board == 'pico2' else 1408*1024)
        image = uf2(flash, target=target)
        metadata = dict(board=board, version='1.26.1', address=address,
                        compiler=subprocess.check_output([cc, '--version'], text=True).splitlines()[0],
                        vm_sha256=hashlib.sha256(vm.read_bytes()).hexdigest(),
                        sha256=hashlib.sha256(image).hexdigest())
        (assets / f'trace-{board}.uf2.gz').write_bytes(gzip.compress(image, mtime=0))
        (assets / f'trace-{board}.json').write_text(json.dumps(metadata, indent=2)+'\n')


if __name__ == '__main__':
    main()
