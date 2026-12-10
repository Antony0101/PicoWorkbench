"""Evidence integrity: native failures and missing checks cannot pass Phase 0."""
import json
from pathlib import Path
import sys

import pytest

from tools.rp2350_probe.runner import (
    REQUIRED_OBSERVATIONS, REQUIRED_PASSES, STAGES, execute_worker,
    main, summarize, validate_result,
)


def evidence():
    return {stage: {"checks": [
        {"id": name, "status": "pass", "detail": "Measured expected result"}
        for name in sorted(REQUIRED_PASSES[stage])
    ] + [
        {"id": name, "status": "gap", "detail": "Measured integration limit"}
        for name in sorted(REQUIRED_OBSERVATIONS[stage])
    ]} for stage in STAGES}


def test_completion_requires_measured_extension_and_all_stages():
    results = evidence()
    summary = summarize(results, prerequisites_passed=True)
    assert summary["phase0_complete"]
    assert summary["counts"]["gap"] > 0
    assert not summary["stock_backend_ready"]
    assert not summary["rp2350_runtime_available"]
    del results["backend"]
    assert not summarize(results, prerequisites_passed=True)["phase0_complete"]


@pytest.mark.parametrize("mutation", ["missing", "fail", "gap"])
def test_required_cpu_oracle_cannot_be_removed_or_downgraded(mutation):
    results = evidence()
    checks = results["cpu"]["checks"]
    if mutation == "missing":
        checks.pop(0)
    else:
        checks[0]["status"] = mutation
    assert not summarize(results, prerequisites_passed=True)["phase0_complete"]


def test_gap_inventory_and_prerequisites_are_required():
    results = evidence()
    assert not summarize(results, prerequisites_passed=False)["phase0_complete"]
    results["sdk"]["checks"] = [check for check in results["sdk"]["checks"]
                                if check["id"] != "sdk.rom_execution"]
    assert not summarize(results, prerequisites_passed=True)["phase0_complete"]


@pytest.mark.parametrize("value", [{}, {"checks": []}, {"checks": [True]},
    {"checks": [{"id": "x", "status": "skipped", "detail": "Missing dependency"}]},
    {"checks": [{"id": "x", "status": "pass", "detail": ""}]},
    {"checks": [{"id": "x", "status": "pass", "detail": "a"}] * 2}])
def test_malformed_worker_evidence_is_rejected(value):
    with pytest.raises(ValueError):
        validate_result(value)


def test_worker_crash_cannot_reuse_stale_success(tmp_path):
    path = tmp_path / "result.json"
    path.write_text(json.dumps(evidence()["cpu"]))
    result = execute_worker([sys.executable, "-c", "import os; os._exit(7)"], path, timeout=5)
    assert result["checks"][0]["status"] == "fail"
    assert result["returncode"] == 7
    assert not path.exists()
    assert Path(result["log"]).exists()


def test_worker_timeout_is_a_failure(tmp_path):
    result = execute_worker([sys.executable, "-c", "import time; time.sleep(30)"],
                            tmp_path / "result.json", timeout=0.1)
    assert result["checks"][0]["status"] == "fail"
    assert "timed out" in result["checks"][0]["detail"]


def test_zero_exit_without_evidence_is_a_failure(tmp_path):
    result = execute_worker([sys.executable, "-c", "pass"], tmp_path / "result.json", timeout=5)
    assert result["checks"][0]["status"] == "fail"
    assert "Invalid worker evidence" in result["checks"][0]["detail"]


def test_missing_compiler_writes_failed_report(tmp_path):
    path = tmp_path / "report.json"
    assert main(["--compiler", "rp2350-intentionally-missing-gcc", "--output", str(path)]) == 1
    report = json.loads(path.read_text())
    assert "Compiler not found" in report["prerequisite_error"]
    assert not report["summary"]["phase0_complete"]
    assert report["results"] == {}


@pytest.mark.parametrize("timeout", ["nan", "inf", "-inf", "0", "-1"])
def test_invalid_timeout_is_rejected_before_spawning(timeout):
    with pytest.raises(SystemExit) as error:
        main([f"--timeout={timeout}"])
    assert error.value.code == 2
