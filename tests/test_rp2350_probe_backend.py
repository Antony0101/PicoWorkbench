"""The bounded backend extension is built and tested without replacing Unicorn."""
import json
import os
from pathlib import Path
import shutil

import pytest

from tools.rp2350_probe.backend import ARCHIVE_SHA256, prepare, run_probe


ROOT = Path(__file__).resolve().parents[1]


def test_backend_source_pin_rejects_modified_archive(tmp_path):
    archive = tmp_path / "wrong-source.tar.gz"
    archive.write_bytes(b"a different source release")
    with pytest.raises(ValueError, match="SHA256"):
        prepare(tmp_path / "output", archive)
    assert not (tmp_path / "output").exists()


@pytest.fixture(scope="module")
def evidence(tmp_path_factory):
    archive = Path(os.environ.get("RP2350_PROBE_BACKEND_ARCHIVE",
                   ROOT / "build/rp2350-phase0-resources/unicorn-2.1.4.tar.gz"))
    if not archive.exists():
        pytest.skip("Pinned Unicorn source archive required; set RP2350_PROBE_BACKEND_ARCHIVE")
    for tool in ("cmake", "ninja", "arm-none-eabi-gcc"):
        if not shutil.which(tool):
            pytest.skip(f"Backend integration requires {tool}")
    from unicorn.unicorn_py3.unicorn import uclib
    original_library = uclib._name
    result = run_probe(tmp_path_factory.mktemp("m33-backend"), archive)
    assert uclib._name == original_library
    assert result["loaded_library"] != original_library
    return result


def test_actual_mclass_cpacr_changes_instruction_permission(evidence):
    checks = {check["id"]: check for check in evidence["checks"]}
    assert not [check for check in checks.values() if check["status"] != "pass"], checks
    assert checks["prototype_actual_cpacr"]["observed"]["enabled_s2_bits"] == "0x40400000"
    assert checks["prototype_actual_cpacr"]["observed"]["permission_change_invalidates_translation"]
    assert evidence["build"]["archive_sha256"] == ARCHIVE_SHA256
    json.dumps(evidence)  # CLI/report consumers need no custom encoders.


def test_host_written_banks_are_guest_visible_and_context_local(evidence):
    checks = {check["id"]: check for check in evidence["checks"]}
    assert checks["prototype_reset_security"]["observed"]["secure"] == 1
    assert checks["prototype_guest_stack_limits"]["observed"] == {
        "1": ["0x20001100", "0x20002100"], "0": ["0x20001000", "0x20002000"]}
    assert checks["prototype_hidden_contexts"]["observed"]["context_order"] == [0, 1, 0, 1, 1, 0]
    assert checks["prototype_hidden_contexts"]["observed"]["both_security_banks"]


def test_native_api_rejects_invalid_requests(evidence):
    from unicorn import UC_ERR_ARG
    checks = {check["id"]: check for check in evidence["checks"]}
    errors = checks["prototype_api_rejections"]["observed"]
    assert {"bad_version", "bad_field", "bad_bank", "null_output", "null_engine",
            "security_write", "unbanked_hfsr", "wrong_model", "uninitialized",
            "during_execution"} <= errors.keys()
    assert set(errors.values()) == {UC_ERR_ARG}
