"""Independent Phase 0 oracles, including a deliberately corrupt fixture."""
import shutil

import pytest

from tools.rp2350_probe import cpu


@pytest.fixture(scope="module")
def built_cpu(tmp_path_factory):
    if not shutil.which("arm-none-eabi-gcc"):
        pytest.skip("Phase 0 CPU fixtures require arm-none-eabi-gcc")
    return cpu._build(tmp_path_factory.mktemp("m33-cpu"), "arm-none-eabi-gcc")


@pytest.fixture
def report(monkeypatch, tmp_path, built_cpu):
    monkeypatch.setattr(cpu, "_build", lambda *_args: built_cpu)
    return cpu.run_cpu_probe(tmp_path)


def _checks(report):
    return {check["id"]: check for check in report["checks"]}


def test_compiler_and_architectural_oracles(report):
    checks = _checks(report)
    expected_passes = {
        "cpu.thumb2_divide_dsp", "cpu.compiler_arithmetic", "cpu.fpu_arithmetic",
        "cpu.mask_registers", "cpu.stack_selection", "cpu.two_context_isolation",
        "cpu.stack_limit_detection",
    }
    assert {identifier for identifier, check in checks.items() if check["status"] == "pass"} == expected_passes
    assert not [check for check in checks.values() if check["status"] == "fail"]
    assert checks["cpu.compiler_arithmetic"]["observed"] == {"R0": 0xFFFFFFF9}
    assert checks["cpu.fpu_arithmetic"]["observed"]["S2"] == 0x40400000
    assert checks["cpu.mask_registers"]["observed"]["R5"] == 0x40


def test_both_contexts_preserve_all_fp_registers_and_banked_limits(report):
    check = _checks(report)["cpu.two_context_isolation"]
    alternations = check["observed"]["alternations"]
    assert [item["context"] for item in alternations] == [0, 1, 0, 1]
    for item in alternations:
        assert {f"S{number}" for number in range(32)} <= item["public"].keys()
        assert set(item["guest_observed_banked"]) == set(cpu.BANKED_NAMES)
    assert alternations[0] == alternations[2]
    assert alternations[1] == alternations[3]
    assert alternations[0]["guest_observed_banked"]["MSPLIM"] != alternations[1]["guest_observed_banked"]["MSPLIM"]


def test_diagnostic_success_does_not_claim_system_adapter_support(report):
    checks = _checks(report)
    gaps = {"cpu.extended_state_api", "cpu.fp_disabled_access", "cpu.fp_context_control", "cpu.stack_limit_fault"}
    assert all(checks[name]["status"] == "gap" for name in gaps)
    assert "MSPLIM" in checks["cpu.extended_state_api"]["observed"]["missing_named_registers"]
    assert checks["cpu.fp_disabled_access"]["observed"]["mapped_cpacr"] == 0
    assert checks["cpu.fp_disabled_access"]["observed"]["s2"] == 0x40400000
    assert "diagnostic" in checks["cpu.two_context_isolation"]["observed"]["banked_access"]
    assert checks["cpu.stack_limit_detection"]["observed"]["before_sp"] == checks["cpu.stack_limit_detection"]["observed"]["after_sp"]


def test_corrupt_compiler_result_fails_its_oracle(monkeypatch, tmp_path, built_cpu):
    segments, symbols, provenance = built_cpu
    corrupt = dict(segments)
    address = symbols["cpu_compiler_arithmetic"]
    # Replace the compiler function with MOVS r0,#0; BX lr. A runner which only
    # checks that code executes would miss this successful but incorrect result.
    for base, data in corrupt.items():
        if base <= address < base + len(data):
            replacement = bytearray(data)
            offset = address - base
            replacement[offset:offset + 4] = bytes.fromhex("00207047")
            corrupt[base] = bytes(replacement)
            break
    else:
        pytest.fail("Compiler fixture was not present in the ELF load segments")
    monkeypatch.setattr(cpu, "_build", lambda *_args: (corrupt, symbols, provenance))
    checks = _checks(cpu.run_cpu_probe(tmp_path))
    assert checks["cpu.compiler_arithmetic"]["status"] == "fail"
    assert "expected" in checks["cpu.compiler_arithmetic"]["detail"]
    assert checks["cpu.thumb2_divide_dsp"]["status"] == "pass"


def test_fixture_is_reproducible_across_build_directories(tmp_path):
    if not shutil.which("arm-none-eabi-gcc"):
        pytest.skip("Phase 0 CPU fixtures require arm-none-eabi-gcc")
    first = cpu._build(tmp_path / "one", "arm-none-eabi-gcc")
    second = cpu._build(tmp_path / "two", "arm-none-eabi-gcc")
    assert first[0] == second[0]
    assert first[1] == second[1]
    assert first[2]["elf_sha256"] == second[2]["elf_sha256"]


def test_missing_compiler_is_an_actionable_prerequisite(tmp_path):
    with pytest.raises(RuntimeError, match="compiler not found"):
        cpu.run_cpu_probe(tmp_path, cc="pico-workbench-definitely-missing-compiler")
