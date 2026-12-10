"""Independent compiled handlers exercise a synthetic M33 ownership boundary."""
import shutil
import struct

import pytest
from unicorn import arm_const as arm

from tools.rp2350_probe.exceptions import SyntheticController, run


pytestmark = pytest.mark.skipif(not shutil.which("arm-none-eabi-gcc"),
                                reason="Arm bare-metal compiler required for M33 fixtures")


@pytest.fixture(scope="module")
def evidence(tmp_path_factory):
    output = tmp_path_factory.mktemp("m33-exceptions")
    return run(output), output / "exceptions.elf"


def test_compiled_return_forms_and_stack_banks(evidence):
    report, _ = evidence
    checks = {check["id"]: check for check in report["checks"]}
    assert not [check for check in checks.values() if check["status"] == "fail"]
    for form in ("bx16", "pop16", "pop32", "ldr32"):
        for stack, token in (("msp", "0xfffffff9"), ("psp", "0xfffffffd")):
            check = checks[f"synthetic_{form}_{stack}"]
            assert check["status"] == "pass"
            assert check["observed"]["form"] == [form]
            assert check["observed"]["token"] == token
    assert checks["synthetic_nested"]["observed"]["return_forms"] == ["pop32", "pop16"]
    assert checks["synthetic_alignment"]["observed"]["alignment_padding"] == 4
    assert checks["synthetic_masks"]["status"] == "pass"


def test_eager_fp_proof_is_distinct_from_native_exception_claim(evidence):
    report, _ = evidence
    checks = {check["id"]: check for check in report["checks"]}
    assert checks["synthetic_eager_fp"]["status"] == "pass"
    assert checks["synthetic_eager_fp"]["observed"]["frame_bytes"] == 104
    assert checks["synthetic_eager_fp"]["observed"]["token"] == "0xffffffed"
    assert checks["native_exception_ownership"]["status"] == "gap"
    assert checks["hidden_system_state_api"]["status"] == "gap"


def test_corrupt_frame_does_not_report_success(evidence):
    _, elf = evidence
    controller = SyntheticController(elf)
    assert controller.enter("irq_bx")
    frame = controller.active[-1]["frame_sp"]
    controller.cpu.mem_write(frame + 28, struct.pack("<I", 0))
    with pytest.raises(ValueError, match="without Thumb"):
        controller.finish_handler()


def test_cross_security_return_rejected_before_backend_execution(evidence):
    _, elf = evidence
    controller = SyntheticController(elf)
    assert controller.enter("irq_bx")
    controller.cpu.reg_write(arm.UC_ARM_REG_LR, 0xFFFFFFB9)
    with pytest.raises(ValueError, match="Unsupported Secure/Non-secure"):
        controller.finish_handler()


def test_wrong_supported_token_rejected_before_unstack(evidence):
    _, elf = evidence
    controller = SyntheticController(elf)
    assert controller.enter("irq_bx")
    controller.cpu.reg_write(arm.UC_ARM_REG_LR, 0xFFFFFFFD)
    with pytest.raises(ValueError, match="Unexpected return token"):
        controller.finish_handler()
