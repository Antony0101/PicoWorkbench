"""The production backend stays private even after global stock Unicorn loads."""
import ctypes
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from bindings import backend


ROOT = Path(__file__).resolve().parents[1]


def test_explicit_backend_archive_must_match_pin(tmp_path, monkeypatch):
    archive = tmp_path / 'changed.tar.gz'
    archive.write_bytes(b'a different engine')
    monkeypatch.setenv('PICOWORKBENCH_UNICORN_ARCHIVE', str(archive))
    with pytest.raises(RuntimeError, match='SHA256 mismatch'):
        backend.source_archive(tmp_path)


def test_offline_backend_requires_an_explicit_available_source(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, 'ROOT', tmp_path)
    monkeypatch.delenv('PICOWORKBENCH_UNICORN_ARCHIVE', raising=False)
    monkeypatch.setenv('PICOWORKBENCH_OFFLINE', '1')
    with pytest.raises(RuntimeError, match='Offline backend build requires'):
        backend.source_archive(tmp_path)


def test_production_extension_contains_the_pinned_private_backend():
    from rp2040_sim import _native

    patch_inputs = [Path(backend.__file__), backend.HEADER, backend.PATCHES / 'mclass_state.c',
                    backend.PATCHES / 'fp_permission.c', backend.PATCHES / 'ppb_permission.c',
                    backend.PATCHES / 'security_lookup.c', backend.ACCESS_HEADER,
                    backend.PATCHES / 'bus_permission.c']
    patch_hash = hashlib.sha256(b''.join(path.read_bytes() for path in patch_inputs)).hexdigest()
    expected = f'unicorn-{backend.VERSION}:{backend.ARCHIVE_SHA256}:mclass-{patch_hash}'
    assert _native.ffi.string(_native.lib.sim_backend_identity()).decode() == expected
    if not shutil.which('nm') or not shutil.which('readelf'):
        pytest.skip('Native symbol inspection requires nm/readelf')
    symbols = subprocess.check_output(['nm', '-D', '--defined-only', _native.__file__], text=True)
    assert not any(line.split()[-1].startswith(('uc_', 'helper_', 'cpu_')) for line in symbols.splitlines())
    dependencies = subprocess.check_output(['readelf', '-d', _native.__file__], text=True)
    assert 'libunicorn' not in dependencies


@pytest.fixture(scope='module')
def private_library(tmp_path_factory):
    """Link the same static archive/visibility options as CFFI and CMake."""
    for tool in ('cc', 'cmake', 'ninja', 'nm', 'readelf'):
        if not shutil.which(tool):
            pytest.skip(f'Private backend integration requires {tool}')
    prepared = backend.prepare()
    root = tmp_path_factory.mktemp('private-unicorn')
    source = root / 'probe.c'
    source.write_text(r'''
#include "mclass_backend.h"
#include <unicorn/arm.h>
#include <stdint.h>
#include <string.h>

int pw_backend_probe(int enabled) {
    uc_engine *cpu = 0;
    uc_err error = uc_open(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS, &cpu);
    if (error) return 1000 + error;
    if ((error = uc_ctl_set_cpu_model(cpu, UC_CPU_ARM_CORTEX_M33))) return 1100 + error;
    uint32_t control = 0;
    if ((error = uc_reg_read(cpu, UC_ARM_REG_CONTROL, &control))) return 1200 + error;
    /* These compiler-built Thumb-2 bytes are the independent Phase 0 fixture:
     * VMOV.F32 S0,#1; VMOV.F32 S1,#2; VADD.F32 S2,S0,S1. */
    const uint8_t code[] = {0xb7,0xee,0x00,0x0a, 0xf0,0xee,0x00,0x0a, 0x30,0xee,0x20,0x1a};
    if ((error = uc_mem_map(cpu, 0x10000000, 4096, UC_PROT_ALL))) return 1300 + error;
    if ((error = uc_mem_write(cpu, 0x10000000, code, sizeof(code)))) return 1400 + error;
    if ((error = uc_probe_mclass_write(cpu, 1, UC_PROBE_FPCCR, 1, 0))) return 1500 + error;
    if ((error = uc_probe_mclass_write(cpu, 1, UC_PROBE_CPACR, 1, enabled ? 0x00f00000 : 0))) return 1600 + error;
    if ((error = uc_probe_mclass_write(cpu, 1, UC_PROBE_MSPLIM, 1, 0x20001000))) return 1700 + error;
    uint32_t limit = 0;
    if ((error = uc_probe_mclass_read(cpu, 1, UC_PROBE_MSPLIM, 1, &limit))) return 1800 + error;
    if (limit != 0x20001000) return 1900;
    if (uc_probe_mclass_write(cpu, 1, UC_PROBE_EXCEPTION, 0, 0) != UC_ERR_ARG) return 1910;
    if (uc_probe_mclass_read(cpu, 1, UC_PROBE_EXCEPTION, 1, &limit) != UC_ERR_ARG) return 1920;
    if (uc_probe_mclass_write(cpu, 1, UC_PROBE_MSP, 1, 0x20082000) ||
        uc_probe_mclass_write(cpu, 1, UC_PROBE_PSP, 1, 0x20080000) ||
        uc_probe_mclass_write(cpu, 1, UC_PROBE_BASEPRI, 1, 0x80) ||
        uc_probe_mclass_write(cpu, 1, UC_PROBE_CONTROL, 1, 3)) return 1921;
    /* Guest MRS is intentionally hidden, while host inspection stays raw. */
    if (uc_reg_read(cpu, UC_ARM_REG_MSP, &limit) || limit) return 1922;
    if (uc_probe_mclass_read(cpu, 1, UC_PROBE_MSP, 1, &limit) || limit != 0x20082000) return 1923;
    if (uc_probe_mclass_read(cpu, 1, UC_PROBE_PSP, 1, &limit) || limit != 0x20080000) return 1924;
    if (uc_probe_mclass_read(cpu, 1, UC_PROBE_BASEPRI, 1, &limit) || limit != 0x80) return 1925;
    if (uc_probe_mclass_write(cpu, 1, UC_PROBE_CONTROL, 1, 16) != UC_ERR_ARG) return 1926;
    if (uc_probe_mclass_read(cpu, 1, UC_PROBE_CONTROL, 1, &limit) || limit != 3) return 1927;
    if (uc_probe_mclass_write(cpu, 1, UC_PROBE_CONTROL, 1, 0) ||
        uc_probe_mclass_write(cpu, 1, UC_PROBE_BASEPRI, 1, 0)) return 1928;
    if (uc_reg_read(cpu, UC_ARM_REG_MSP, &limit) || limit != 0x20082000) return 1929;
    uc_probe_mclass_mpu_t mpu = {0}, copy;
    mpu.ctrl = 5; mpu.rnr = 7; mpu.mair[0] = 0xff;
    mpu.rbar[7] = 0x20080005; mpu.rlar[7] = 0x20080001;
    if (uc_probe_mclass_mpu_write(cpu, 1, 1, &mpu)) return 2020;
    if (uc_probe_mclass_mpu_read(cpu, 1, 1, &copy) || memcmp(&copy, &mpu, sizeof(mpu))) return 2030;
    uint32_t denied = 0;
    if (uc_probe_mclass_mpu_access(cpu, 1, 0x20080000, 4, 1, &denied) != UC_ERR_WRITE_PROT || denied != 0x20080000) return 2040;
    if (uc_probe_mclass_mpu_access(cpu, 1, 0x20080000, 4, 0, &denied)) return 2050;
    if (uc_probe_mclass_mpu_access_as(cpu, 1, 0x20080000, 4, 0, 0, &denied) != UC_ERR_READ_PROT) return 2051;
    if (uc_probe_mclass_mpu_access_as(cpu, 1, 0x20080000, 4, 0, 2, &denied) != UC_ERR_ARG) return 2052;
    if (uc_probe_mclass_mpu_access(cpu, 1, 0x20080000, 4, 2, &denied) != UC_ERR_FETCH_PROT) return 2060;
    if (uc_probe_mclass_mpu_access(cpu, 1, 0, 513, 0, &denied) != UC_ERR_ARG) return 2070;
    if (uc_probe_mclass_mpu_read(cpu, 1, 2, &copy) != UC_ERR_ARG) return 2080;
    if (uc_probe_mclass_write(cpu, 1, UC_PROBE_FAULT_ADDRESS, 0, 0) != UC_ERR_ARG) return 2090;
    copy = mpu; copy.rnr = 8;
    if (uc_probe_mclass_mpu_write(cpu, 1, 1, &copy) != UC_ERR_ARG) return 2091;
    if (uc_probe_mclass_mpu_read(cpu, 1, 1, &copy) || memcmp(&copy, &mpu, sizeof(mpu))) return 2092;
    mpu.ctrl = 0;
    if (uc_probe_mclass_mpu_write(cpu, 1, 1, &mpu)) return 2093;
    error = uc_emu_start(cpu, 0x10000001, 0x1000000c, 0, 3);
    uint32_t bits = 0;
    if (!error && uc_reg_read(cpu, UC_ARM_REG_S2, &bits)) return 2000;
    if (!enabled && error == UC_ERR_EXCEPTION) {
        uint32_t trap = 0;
        if (uc_probe_mclass_read(cpu, 1, UC_PROBE_EXCEPTION, 0, &trap) ||
            trap != UC_PROBE_EXCEPTION_NO_COPROCESSOR) return 2010;
    }
    int result = enabled ? (error ? 2100 + error : bits == 0x40400000 ? 0 : 2200) :
                           (error == UC_ERR_EXCEPTION ? 0 : 2300 + error);
    uc_close(cpu);
    return result;
}
''')
    library = root / 'private-probe.so'
    subprocess.run(['cc', '-shared', '-fPIC', '-I', prepared['include'], '-I', str(ROOT / 'engine/include'),
                    str(source), prepared['archive'], '-Wl,--exclude-libs,ALL', '-Wl,-Bsymbolic',
                    '-lm', '-lpthread', '-o', str(library)], check=True, capture_output=True, text=True)
    return library


def test_private_archive_symbols_are_not_exported_or_dynamically_required(private_library):
    symbols = subprocess.check_output(['nm', '-D', '--defined-only', str(private_library)], text=True)
    assert 'pw_backend_probe' in symbols
    assert not any(line.split()[-1].startswith(('uc_', 'helper_', 'cpu_')) for line in symbols.splitlines())
    dependencies = subprocess.check_output(['readelf', '-d', str(private_library)], text=True)
    assert 'libunicorn' not in dependencies


def test_real_m33_permission_and_state_api_survive_global_stock_library(private_library):
    script = r'''
import ctypes,json,sys,unicorn
from unicorn.unicorn_py3.unicorn import uclib
stock=ctypes.CDLL(uclib._name, mode=ctypes.RTLD_GLOBAL)
private=ctypes.CDLL(sys.argv[1])
probe=private.pw_backend_probe
probe.argtypes=[ctypes.c_int]
probe.restype=ctypes.c_int
print(json.dumps([probe(0),probe(1),probe(0)]))
'''
    result = subprocess.run([sys.executable, '-c', script, str(private_library)],
                            capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [0, 0, 0]
