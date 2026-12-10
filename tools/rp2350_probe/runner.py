"""Run native CPU experiments in bounded child processes and retain evidence."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
PROFILE_PATH = Path(__file__).with_name("profile.json")
STAGES = ("cpu", "exceptions", "sdk", "backend")
SCRIPT = ROOT / "tools/probe_rp2350.py"
REQUIRED_PASSES = {
    "cpu": {"cpu.thumb2_divide_dsp", "cpu.compiler_arithmetic", "cpu.fpu_arithmetic",
            "cpu.mask_registers", "cpu.stack_selection", "cpu.two_context_isolation",
            "cpu.stack_limit_detection"},
    "exceptions": {f"synthetic_{form}_{stack}" for form in ("bx16", "pop16", "pop32", "ldr32")
                   for stack in ("msp", "psp")} | {"synthetic_alignment", "synthetic_nested",
                                                  "synthetic_masks", "synthetic_eager_fp"},
    "sdk": {"sdk.audit_pins", "sdk.build_profiles", "sdk.compiler_profile", "sdk.startup_inventory", "sdk.custom_dispatch"},
    "backend": {"prototype_reset_security", "prototype_guest_stack_limits", "prototype_actual_cpacr",
                "prototype_hidden_contexts", "prototype_api_rejections"},
}
REQUIRED_OBSERVATIONS = {
    "cpu": {"cpu.extended_state_api", "cpu.fp_disabled_access", "cpu.fp_context_control", "cpu.stack_limit_fault"},
    "exceptions": {"native_exception_ownership", "hidden_system_state_api"},
    "sdk": {"sdk.native_custom_instructions", "sdk.rom_execution"},
    "backend": set(),
}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    temporary.replace(path)


def validate_result(value: object) -> dict:
    """Missing evidence and malformed child output must not become a pass."""
    if not isinstance(value, dict) or not isinstance(value.get("checks"), list) or not value["checks"]:
        raise ValueError("Probe must return a nonempty checks list")
    seen = set()
    for check in value["checks"]:
        if not isinstance(check, dict):
            raise ValueError("Check must be an object")
        identifier = check.get("id")
        if not isinstance(identifier, str) or not identifier or identifier in seen:
            raise ValueError("Check IDs must be nonempty and unique")
        seen.add(identifier)
        if check.get("status") not in ("pass", "gap", "fail"):
            raise ValueError(f"Invalid status for {identifier}")
        if not isinstance(check.get("detail"), str) or not check["detail"]:
            raise ValueError(f"Missing explanation for {identifier}")
    return value


def failed_result(detail: str, **evidence) -> dict:
    return {"checks": [{"id": "worker.execution", "status": "fail", "detail": detail}], **evidence}


def stage_ready(stage: str, value: dict) -> bool:
    validate_result(value)
    checks = {check["id"]: check["status"] for check in value["checks"]}
    required = REQUIRED_PASSES[stage] | REQUIRED_OBSERVATIONS[stage]
    return (required <= checks.keys() and
            all(checks[name] == "pass" for name in REQUIRED_PASSES[stage]) and
            "fail" not in checks.values())


def execute_worker(command: list[str], result_path: Path, *, timeout: float, env: dict | None = None) -> dict:
    """A native abort or hang becomes a failed stage; never reuse an old result."""
    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.unlink(missing_ok=True)
    log_path = result_path.with_suffix(".log")
    with log_path.open("w") as log:
        try:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT,
                                       env=env, start_new_session=True)
        except OSError as error:
            return failed_result(str(error), log=str(log_path))
        try:
            code = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            # Include child compilers/builders so a timed-out experiment cannot
            # leave a native build running after its report has been written.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass  # The worker exited between the timeout and the signal.
            process.wait()
            return failed_result(f"Worker timed out after {timeout:g} seconds", log=str(log_path))
    if code:
        return failed_result(f"Worker exited with code {code}", returncode=code, log=str(log_path))
    try:
        value = validate_result(json.loads(result_path.read_text()))
    except (OSError, ValueError) as error:
        return failed_result(f"Invalid worker evidence: {error}", log=str(log_path))
    return {**value, "log": str(log_path)}


def summarize(results: dict[str, dict], *, prerequisites_passed: bool) -> dict:
    counts = {status: 0 for status in ("pass", "gap", "fail")}
    for value in results.values():
        for check in value["checks"]:
            counts[check["status"]] += 1
    complete = (prerequisites_passed and set(results) == set(STAGES) and
                all(stage_ready(stage, results[stage]) for stage in STAGES))
    # A completed feasibility study is not a completed RP2350 emulator. Gaps
    # remain visible even when the selected extension strategy is demonstrated.
    return {
        "phase0_complete": complete,
        "counts": counts,
        "decision": "unicorn_2_1_4_with_mclass_state_extension" if complete else "incomplete",
        "stock_backend_ready": False,
        "rp2350_runtime_available": False,
        "next_step": "Phase 1 target plumbing; production M33 adapter required before Phase 2 execution" if complete else "Resolve failed or missing probe stages",
    }


def toolchain(compiler: str, profile: dict) -> dict:
    selected = shutil.which(compiler)
    if not selected:
        raise ValueError(f"Compiler not found: {compiler}")
    path = Path(selected).resolve()
    def query(*options):
        return subprocess.check_output([str(path), *options], text=True, timeout=10).strip()
    target, version = query("-dumpmachine"), query("-dumpfullversion", "-dumpversion")
    if target != profile["compiler"]["target"] or version != profile["compiler"]["version"]:
        raise ValueError(f"Compiler {target} {version} differs from pinned {profile['compiler']}")
    return {"path": str(path), "version": version, "target": target,
            "banner": query("--version").splitlines()[0], "sha256": digest(path)}


def worker(args) -> int:
    # Imports stay here: loading different native libraries into the parent
    # would defeat process isolation and contaminate later measurements.
    import unicorn
    from unicorn.unicorn_py3 import unicorn as binding
    profile = json.loads(PROFILE_PATH.read_text())
    if unicorn.__version__ != profile["unicorn"]["version"]:
        raise ValueError(f"Expected Unicorn {profile['unicorn']['version']}, found {unicorn.__version__}")
    directory = args.build_dir / args.worker
    if args.worker == "cpu":
        from .cpu import run_cpu_probe
        value = run_cpu_probe(directory, cc=args.compiler)
    elif args.worker == "exceptions":
        from .exceptions import run
        value = run(directory, compiler=args.compiler)
    elif args.worker == "sdk":
        from .sdk import run_probe
        value = run_probe(directory, sdk_path=args.sdk_path, compiler=args.compiler)
    else:
        if args.backend_source_archive is None:
            raise ValueError("The backend stage requires --backend-source-archive (pinned Unicorn source)")
        from .backend import run_probe
        value = run_probe(directory, source_archive=args.backend_source_archive, compiler=args.compiler)
    validate_result(value)
    library = Path(binding.uclib._name).resolve()
    value["backend"] = {"python_version": unicorn.__version__, "native_library": str(library),
                        "native_sha256": digest(library)}
    write_json(args.worker_result, value)
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk-path", type=Path, help="Local unmodified Pico SDK 2.2.0 tree")
    parser.add_argument("--compiler", default="arm-none-eabi-gcc")
    parser.add_argument("--backend-source-archive", type=Path, help="Unicorn 2.1.4 archive; SHA256 checked before extraction")
    parser.add_argument("--output", type=Path, default=ROOT / "build/rp2350-phase0/report.json")
    parser.add_argument("--build-dir", type=Path)
    parser.add_argument("--stage", action="append", choices=STAGES, help="Run selected stages; a partial run never completes Phase 0")
    parser.add_argument("--timeout", type=float, default=300, help="Maximum seconds per stage, including native compilation")
    parser.add_argument("--worker", choices=STAGES, help=argparse.SUPPRESS)
    parser.add_argument("--worker-result", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--timeout must be finite and positive")
    args.output = args.output.resolve()
    args.build_dir = (args.build_dir or args.output.parent / "work").resolve()
    if args.sdk_path:
        args.sdk_path = args.sdk_path.expanduser().resolve()
    if args.backend_source_archive:
        args.backend_source_archive = args.backend_source_archive.expanduser().resolve()
    if args.worker:
        if args.worker_result is None:
            parser.error("--worker requires --worker-result")
        return worker(args)
    profile = json.loads(PROFILE_PATH.read_text())
    report = {"schema": 1, "profile": profile, "profile_sha256": digest(PROFILE_PATH),
              "created_utc": datetime.now(timezone.utc).isoformat(), "results": {}}
    host_sources = [SCRIPT, *sorted(PROFILE_PATH.parent.rglob("*.py")),
                    *sorted(PROFILE_PATH.parent.rglob("*.c")),
                    *sorted(PROFILE_PATH.parent.rglob("*.h")),
                    *sorted(PROFILE_PATH.parent.rglob("*.S")),
                    *sorted(PROFILE_PATH.parent.rglob("*.ld"))]
    report["host_sources_sha256"] = {str(path.relative_to(ROOT)): digest(path) for path in host_sources}
    prerequisite_error = None
    try:
        report["toolchain"] = toolchain(args.compiler, profile)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        prerequisite_error = str(error)
        report["prerequisite_error"] = prerequisite_error
    if prerequisite_error is None:
        for stage in dict.fromkeys(args.stage or STAGES):
            print(f"Probing {stage}…", flush=True)
            result_path = args.build_dir / f"{stage}-result.json"
            command = [sys.executable, str(SCRIPT), "--worker", stage, "--worker-result", str(result_path),
                       "--build-dir", str(args.build_dir), "--compiler", args.compiler]
            if args.sdk_path:
                command += ["--sdk-path", str(args.sdk_path)]
            if args.backend_source_archive:
                command += ["--backend-source-archive", str(args.backend_source_archive)]
            environment = dict(os.environ)
            environment.pop("LIBUNICORN_PATH", None)
            result = execute_worker(command, result_path, timeout=args.timeout, env=environment)
            report["results"][stage] = result
            counts = {status: sum(check["status"] == status for check in result["checks"])
                      for status in ("pass", "gap", "fail")}
            print(f"  {counts}", flush=True)
            write_json(args.output, report)
    report["summary"] = summarize(report["results"], prerequisites_passed=prerequisite_error is None)
    write_json(args.output, report)
    print(json.dumps(report["summary"], indent=2))
    print(f"Evidence: {args.output}")
    return 0 if report["summary"]["phase0_complete"] else 1
