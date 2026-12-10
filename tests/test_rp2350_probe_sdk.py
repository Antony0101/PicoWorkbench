"""Contracts for the standalone RP2350 Phase 0 SDK probe."""
from pathlib import Path
import os
import shutil

import pytest

from tools.rp2350_probe.sdk import (
    DispatchModel, SOURCE_PINS, UnsupportedCoprocessor, decode_coprocessor,
    discover_sdk, dispatch_probe, inventory, run_probe, verify_sdk,
)


def test_custom_instruction_fields_and_undefined_disassembly():
    # Independent GNU assembler output from SDK CRT0 and DCP routines. Thumb
    # halfwords are little-endian in memory, not a reversed 32-bit ARM word.
    assert decode_coprocessor(bytes.fromhex("30ee10f7")) == {
        "coprocessor": 7, "variant2": False, "crm": 0, "kind": "mrc",
        "opcode1": 1, "opcode2": 0, "crn": 0, "rt": 15,
    }
    assert decode_coprocessor(bytes.fromhex("51fc0804")) == {
        "coprocessor": 4, "variant2": True, "crm": 8, "kind": "mrrc",
        "opcode1": 0, "rt": 0, "rt2": 1,
    }
    assert decode_coprocessor(bytes.fromhex("00ee0104"))["kind"] == "cdp"
    assert decode_coprocessor(bytes.fromhex("00bf")) is None
    assert decode_coprocessor(bytes.fromhex("41ec4000"))["rt2"] == 1
    text = """2000016c <_entry_point>:
20000174: ee30 f710             @ <UNDEFINED> instruction: 0xee30f710
2000017a: ec40 0780 mcrr 7, 8, r0, r0, cr0
20000184: 2000      movs r0, #0
20000186: f380 880a msr MSPLIM, r0
200001ba: 4788      blx r1
"""
    result = inventory(text)
    assert result["custom_counts"] == {"cp7:mrc": 1, "cp7:mcrr": 1}
    assert result["custom_instructions"][0]["function"] == "_entry_point"
    assert len(result["system_instructions"]) == 1
    assert len(result["indirect_call_sites"]) == 1


def test_bounded_dispatch_rejects_arithmetic_and_repeated_seed():
    model = DispatchModel()
    seed = decode_coprocessor(bytes.fromhex("41ec8007"))
    registers = [0] * 16
    registers[0], registers[1] = 123, 456
    model.execute(seed, registers)
    assert model.seeds[0] == (123, 456)
    with pytest.raises(UnsupportedCoprocessor, match="Repeated"):
        model.execute(seed, registers)
    for encoded in ("00ee0104", "10fe30f4", "51fc0804"):
        with pytest.raises(UnsupportedCoprocessor):
            model.execute(decode_coprocessor(bytes.fromhex(encoded)), registers)


def test_bad_sdk_selection_does_not_fall_back(tmp_path):
    with pytest.raises(RuntimeError, match="Selected SDK"):
        discover_sdk(tmp_path / "missing")


def test_sdk_source_pins_reject_modified_startup(tmp_path):
    # A forged version alone must not satisfy the gate.
    (tmp_path / "pico_sdk_version.cmake").write_text("# 2.2.0\n")
    with pytest.raises(RuntimeError, match="pinned SDK"):
        verify_sdk(tmp_path)
    assert "src/rp2_common/pico_crt0/crt0.S" in SOURCE_PINS


@pytest.mark.skipif(not os.environ.get("PICO_SDK_PATH"), reason="Pinned SDK source required for tamper checks")
@pytest.mark.parametrize("modified", ["pico_sdk_init.cmake", "CMakeLists.txt", "tools/CMakeLists.txt", "docs/CMakeLists.txt"])
def test_sdk_rejects_modified_cmake_inputs(tmp_path, modified):
    sdk = Path(os.environ["PICO_SDK_PATH"])
    for name in SOURCE_PINS:
        destination = tmp_path / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(sdk / name, destination)
    destination = tmp_path / modified
    destination.write_bytes(destination.read_bytes() + b"\n# modified startup input\n")
    with pytest.raises(RuntimeError, match=modified.replace(".", r"\.")):
        verify_sdk(tmp_path)


@pytest.mark.skipif(not shutil.which("arm-none-eabi-gcc"), reason="ARM GCC required")
def test_compiler_built_dispatch_fixture(tmp_path):
    pytest.importorskip("unicorn")
    result = dispatch_probe(tmp_path, "arm-none-eabi-gcc")
    assert result["passed"]
    assert result["gpio_out"] == 1 << 25
    assert result["dcp_engaged"] is False
    assert result["rejected_unsupported_count"] == 7
    assert len(result["native_outcomes"]) == 3


@pytest.mark.skipif(not os.environ.get("PICO_SDK_PATH"), reason="Set PICO_SDK_PATH to the pinned SDK for integration build")
def test_pinned_sdk_startup_inventory(tmp_path):
    result = run_probe(tmp_path, Path(os.environ["PICO_SDK_PATH"]))
    checks = {item["id"]: item["status"] for item in result["checks"]}
    assert checks["sdk.audit_pins"] == "pass"
    assert checks["sdk.build_profiles"] == "pass"
    assert checks["sdk.compiler_profile"] == "pass"
    assert checks["sdk.startup_inventory"] == "pass"
    assert checks["sdk.custom_dispatch"] == "pass"
    assert checks["sdk.rom_execution"] == "gap"
    assert (tmp_path / "startup_ram.dis").is_file()
    assert result["provenance"]["compiled_source_sha256"]
    assert result["startup_sources"]["rom_references"]
