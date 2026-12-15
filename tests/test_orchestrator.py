from pathlib import Path

import pytest
import serial

import cisco_recovery.orchestrator as orchestrator
from cisco_recovery.orchestrator import RecoveryRequest, RecoveryWorkflow
from cisco_recovery.serial_io import SerialTimeoutError
from tests.conftest import FakeSerialConnection

BOOT_UDI_LINE = (
    "Best UDI [PID:WS-C2960X-48LPS-L,VID:V02,SN:FCW1928A7W2] identified\nSW1> "
)


def _full_success_script():
    """Scripted responses for a complete, successful recovery run, in
    the exact order RecoveryWorkflow.run() consumes them."""
    return [
        "switch: ",  # wait_for_rommon_prompt
        "switch: ",  # initialize_flash
        "config.text   vlan.dat\nswitch: ",  # list_flash
        "switch: ",  # rename_config_to_backup
        BOOT_UDI_LINE,  # boot_ios -> also feeds identify_switch
        "SW1>",  # confirm_user_exec_prompt
        "SW1#",  # enter_privileged_mode
        "SW1#",  # quiet_console_noise: terminal length 0
        "SW1#",  # quiet_console_noise: terminal no monitor
        "SW1#",  # restore_config_filename
        "SW1#",  # load_saved_config
        "SW1(config)#",  # configure terminal
        "SW1(config)#",  # hostname
        "SW1(config)#",  # enable secret
        "SW1(config)#",  # username
        "SW1#",  # end
        "Building configuration...\n[OK]",  # save_config
        (
            "hostname SW1\n"
            "enable secret 5 $HASH\n"
            "username admin privilege 15 secret 5 $HASH\n"
            "SW1#"
        ),  # verify running config
        (
            "hostname SW1\n"
            "enable secret 5 $HASH\n"
            "username admin privilege 15 secret 5 $HASH\n"
            "SW1#"
        ),  # verify startup config
        "SW1>",  # verify enable: disable
        "Password: ",  # verify enable: enable
        "SW1#",  # verify enable: secret accepted
        "line con 0\n no login\nSW1#",  # read original console login setting
        "SW1(config)#",  # configure temporary login local
        "SW1(config-line)#",  # enter console line
        "SW1(config-line)#",  # no login
        "SW1(config-line)#",  # login local
        "SW1#",  # return to privileged mode
        "SW1>",  # verify user: disable
        "Username: ",  # verify user: exit
        "Password: ",  # verify user: username
        "SW1#",  # verify user: password accepted
        "SW1(config)#",  # restore original console login setting
        "SW1(config-line)#",
        "SW1(config-line)#",
        "SW1#",  # return to privileged mode
        "System configuration has been modified. Save? [yes/no]:",
        "Proceed with reload? [confirm]",
    ]


@pytest.fixture
def request_factory(tmp_path: Path):
    def _make(**overrides):
        defaults = dict(
            port="COM3",
            model="WS-C2960X-48LPS-L",
            enable_secret="enableSecret1",
            username="admin",
            user_password="userPass1",
            log_dir=tmp_path,
        )
        defaults.update(overrides)
        return RecoveryRequest(**defaults)

    return _make


def test_full_workflow_success(request_factory):
    responses = _full_success_script()
    conn = FakeSerialConnection(responses)
    workflow = RecoveryWorkflow(
        request_factory(),
        connection_factory=lambda port: conn,
    )

    result = workflow.run()

    assert result.success is True
    assert result.login_verified is True
    assert result.configuration_verified is True
    assert result.user_password_verified is True
    assert result.enable_secret_verified is True
    assert result.console_login_restored is True
    assert result.detected_model == "WS-C2960X-48LPS-L"
    assert result.detected_serial == "FCW1928A7W2"
    assert conn.sent[-3:] == ["reload", "no", "\r"]
    assert conn.is_open is False  # closed in finally


def test_workflow_does_not_claim_success_without_user_login_prompt(request_factory):
    responses = _full_success_script()
    responses[22] = "SW1#"  # Console-line configuration could not be read.
    conn = FakeSerialConnection(responses)
    workflow = RecoveryWorkflow(
        request_factory(),
        connection_factory=lambda port: conn,
    )

    result = workflow.run()

    assert result.success is False
    assert result.configuration_verified is True
    assert result.user_password_verified is False
    assert result.enable_secret_verified is True
    assert "local username/password authentication" in result.error
    assert "login local" not in conn.sent
    assert "reload" not in conn.sent


def test_workflow_reports_verified_reset_if_reload_cannot_be_confirmed(request_factory):
    responses = _full_success_script()[:-1] + ["Unexpected reload response"]
    conn = FakeSerialConnection(responses)
    workflow = RecoveryWorkflow(
        request_factory(),
        connection_factory=lambda port: conn,
    )

    result = workflow.run()

    assert result.success is False
    assert result.configuration_verified is True
    assert result.user_password_verified is True
    assert result.enable_secret_verified is True
    assert "Password reset and verification succeeded" in result.error
    assert "reload could not be confirmed" in result.error
    assert conn.is_open is False


def test_workflow_reports_mode_button_prompts(request_factory):
    responses = _full_success_script()
    conn = FakeSerialConnection(responses)
    prompts = []
    workflow = RecoveryWorkflow(
        request_factory(),
        connection_factory=lambda port: conn,
        on_prompt=prompts.append,
    )

    workflow.run()

    assert any("HOLD the Mode button" in p for p in prompts)
    assert any("RELEASE the Mode button" in p for p in prompts)


def test_workflow_detects_new_port_before_opening_connection(
    request_factory,
    monkeypatch,
):
    conn = FakeSerialConnection(_full_success_script())
    prompts = []
    detection_timeouts = []
    detected_ports = []
    monkeypatch.setattr(orchestrator, "get_available_serial_ports", lambda: ["COM1"])

    def find_port(existing, timeout):
        detection_timeouts.append(timeout)
        return "COM3"

    monkeypatch.setattr(
        orchestrator,
        "find_new_serial_port",
        find_port,
    )
    workflow = RecoveryWorkflow(
        request_factory(port=""),
        connection_factory=lambda port: conn,
        on_prompt=prompts.append,
        on_port_detected=detected_ports.append,
    )

    result = workflow.run()

    assert result.success is True
    assert workflow.request.port == "COM3"
    assert detected_ports == ["COM3"]
    assert detection_timeouts == [120.0]
    assert any("Waiting for its console port" in prompt for prompt in prompts)
    assert any("Console port COM3 found. RELEASE" in prompt for prompt in prompts)
    assert not any("Boot loader detected. RELEASE" in prompt for prompt in prompts)


def test_workflow_reports_port_detection_timeout_without_opening_connection(
    request_factory,
    monkeypatch,
):
    monkeypatch.setattr(orchestrator, "get_available_serial_ports", lambda: ["COM1"])
    monkeypatch.setattr(orchestrator, "find_new_serial_port", lambda existing, timeout: None)
    connection_requests = []
    workflow = RecoveryWorkflow(
        request_factory(port=""),
        connection_factory=lambda port: connection_requests.append(port),
    )

    result = workflow.run()

    assert result.success is False
    assert "No new console port detected" in result.error
    assert connection_requests == []


def test_workflow_stops_when_recovery_disabled(request_factory):
    responses = [
        "switch: ",  # wait_for_rommon_prompt
        "switch: ",  # initialize_flash
        "no service password-recovery\nswitch: ",  # list_flash -> triggers check
    ]
    conn = FakeSerialConnection(responses)
    workflow = RecoveryWorkflow(
        request_factory(),
        connection_factory=lambda port: conn,
    )

    result = workflow.run()

    assert result.success is False
    assert "password-recovery" in result.error.lower() or "recovery" in result.error.lower()
    # Must not have attempted to rename/boot after detecting it's disabled.
    assert "rename flash:config.text flash:config.text.old" not in conn.sent


def test_workflow_fails_cleanly_on_boot_timeout(request_factory):
    conn = FakeSerialConnection(["Switch> "])  # never shows 'switch:' prompt
    workflow = RecoveryWorkflow(
        request_factory(),
        connection_factory=lambda port: conn,
    )

    result = workflow.run()

    assert result.success is False
    assert result.error is not None
    assert conn.is_open is False


def test_workflow_reports_serial_port_access_error(request_factory):
    class FailingOpenConnection(FakeSerialConnection):
        def open(self):
            raise serial.SerialException("Access is denied.")

    conn = FailingOpenConnection()
    workflow = RecoveryWorkflow(
        request_factory(),
        connection_factory=lambda port: conn,
    )

    result = workflow.run()

    assert result.success is False
    assert "COM3" in result.error
    assert "Access is denied." in result.error
    assert "no other application is using the port" in result.error
    assert conn.is_open is False


def test_workflow_reports_response_timeout(request_factory):
    conn = FakeSerialConnection(["switch: ", "no prompt received"])
    workflow = RecoveryWorkflow(
        request_factory(),
        connection_factory=lambda port: conn,
    )

    result = workflow.run()

    assert result.success is False
    assert "Timed out waiting for a response" in result.error
    assert "COM3" in result.error
    assert conn.is_open is False


def test_workflow_writes_a_log_file(request_factory, tmp_path: Path):
    responses = _full_success_script()
    conn = FakeSerialConnection(responses)
    workflow = RecoveryWorkflow(
        request_factory(log_dir=tmp_path),
        connection_factory=lambda port: conn,
    )

    workflow.run()

    log_files = list(tmp_path.glob("*.log"))
    assert len(log_files) == 1
    assert "WS-C2960X-48LPS-L" in log_files[0].name
    assert "FCW1928A7W2" in log_files[0].name
    content = log_files[0].read_text(encoding="utf-8")
    assert "Serial port COM3 opened." in content
    assert "Detected switch PID=WS-C2960X-48LPS-L" in content


def test_workflow_logs_model_mismatch_warning(request_factory, tmp_path: Path):
    responses = _full_success_script()
    conn = FakeSerialConnection(responses)
    # Ask for a different model than what the switch reports in BOOT_UDI_LINE.
    workflow = RecoveryWorkflow(
        request_factory(model="WS-C2960X-24TS-L", log_dir=tmp_path),
        connection_factory=lambda port: conn,
    )

    workflow.run()

    log_files = list(tmp_path.glob("*.log"))
    content = log_files[0].read_text(encoding="utf-8")
    assert "does not match detected model" in content


def test_workflow_reports_matching_model(request_factory):
    conn = FakeSerialConnection(_full_success_script())
    matches = []
    workflow = RecoveryWorkflow(
        request_factory(),
        connection_factory=lambda port: conn,
        on_model_match=matches.append,
    )

    result = workflow.run()

    assert result.success is True
    assert matches == ["WS-C2960X-48LPS-L"]


def test_workflow_stops_on_declined_model_mismatch(request_factory):
    responses = _full_success_script()
    conn = FakeSerialConnection(responses)
    decisions = []
    workflow = RecoveryWorkflow(
        request_factory(model="WS-C2960X-24TS-L"),
        connection_factory=lambda port: conn,
        on_model_mismatch=lambda selected, detected: decisions.append((selected, detected)) or False,
    )

    result = workflow.run()

    assert result.success is False
    assert "stopped" in result.error.lower()
    assert decisions == [("WS-C2960X-24TS-L", "WS-C2960X-48LPS-L")]
    assert "enter privileged" not in " ".join(conn.sent)


def test_workflow_continues_with_accepted_detected_model(request_factory):
    conn = FakeSerialConnection(_full_success_script())
    workflow = RecoveryWorkflow(
        request_factory(model="WS-C2960X-24TS-L"),
        connection_factory=lambda port: conn,
        on_model_mismatch=lambda selected, detected: True,
    )

    result = workflow.run()

    assert result.success is True
    assert result.detected_model == "WS-C2960X-48LPS-L"
