import logging

import pytest
import serial

from cisco_recovery import recovery_steps as steps
from cisco_recovery.exceptions import (
    BootPromptTimeout,
    ConfigRestoreFailed,
    PasswordRecoveryDisabled,
)
from cisco_recovery.serial_io import SerialConnection
from tests.conftest import FakeSerialConnection

LOG = logging.getLogger("test")


def test_wait_for_rommon_prompt_success(make_fake_conn):
    conn = make_fake_conn(["switch: "])
    steps.wait_for_rommon_prompt(conn, LOG, timeout=1.0)
    assert conn.sent == []  # this step only reads, never writes


def test_wait_for_rommon_prompt_timeout_raises(make_fake_conn):
    conn = make_fake_conn(["Switch> "])  # wrong prompt
    with pytest.raises(BootPromptTimeout):
        steps.wait_for_rommon_prompt(conn, LOG, timeout=1.0)


def test_wait_for_rommon_prompt_reconnects_after_serial_error(monkeypatch):
    class InterruptedConnection(FakeSerialConnection):
        def __init__(self):
            super().__init__(["switch: "])
            self.interrupt_once = True
            self.open_count = 0

        def open(self):
            self.open_count += 1
            super().open()

        def read_until(self, pattern, timeout=60.0):
            if self.interrupt_once:
                self.interrupt_once = False
                raise serial.SerialException("ClearCommError failed")
            return super().read_until(pattern, timeout)

    conn = InterruptedConnection()
    conn.open()
    monkeypatch.setattr(steps.time, "sleep", lambda delay: None)

    steps.wait_for_rommon_prompt(conn, LOG, timeout=1.0)

    assert conn.open_count == 2
    assert conn.is_open is True


def test_initialize_flash_sends_command(make_fake_conn):
    conn = make_fake_conn(["Initializing Flash...\nswitch: "])
    steps.initialize_flash(conn, LOG)
    assert conn.sent == ["flash_init"]


def test_initialize_flash_continues_past_rommon_pager(make_fake_conn):
    conn = make_fake_conn(
        [
            "Initializing Flash...\n-- MORE --",
            "mifs[5]: filesystem ready\nswitch: ",
        ]
    )

    steps.initialize_flash(conn, LOG)

    assert conn.sent == ["flash_init", "\r"]


def test_initialize_flash_waits_longer_after_rommon_pager(make_fake_conn):
    class TimeoutRecordingConnection(FakeSerialConnection):
        def __init__(self):
            super().__init__(
                [
                    "Initializing Flash...\n-- MORE --",
                    "mifs[8]: filesystem ready\nswitch: ",
                ]
            )
            self.timeouts = []

        def read_until(self, pattern, timeout=60.0):
            self.timeouts.append(timeout)
            return super().read_until(pattern, timeout)

    conn = TimeoutRecordingConnection()

    steps.initialize_flash(conn, LOG)

    assert conn.timeouts[0] == 90.0
    assert conn.timeouts[1] > 89.0


def test_initialize_flash_enters_for_every_rommon_pager(make_fake_conn):
    conn = make_fake_conn(
        [
            "first -- MORE -- second -- MORE --",
            "third -- MORE --",
            "flash ready\nswitch: ",
        ]
    )

    steps.initialize_flash(conn, LOG)

    assert conn.sent == ["flash_init", "\r", "\r", "\r"]


def test_list_flash_returns_output(make_fake_conn):
    listing = "config.text    vlan.dat\nswitch: "
    conn = make_fake_conn([listing])
    result = steps.list_flash(conn, LOG)
    assert result == listing
    assert conn.sent == ["dir flash:"]


def test_list_flash_continues_past_rommon_pager(make_fake_conn):
    conn = make_fake_conn(
        [
            "first files\n-- MORE --",
            "remaining files\nswitch: ",
        ]
    )

    result = steps.list_flash(conn, LOG)

    assert "first files" in result
    assert "remaining files" in result
    assert conn.sent == ["dir flash:", "\r"]


def test_check_recovery_allowed_passes_on_normal_listing():
    steps.check_recovery_allowed("config.text vlan.dat", LOG)  # no exception


def test_check_recovery_allowed_raises_when_disabled():
    with pytest.raises(PasswordRecoveryDisabled):
        steps.check_recovery_allowed("no service password-recovery", LOG)


def test_rename_config_to_backup_sends_rename(make_fake_conn):
    conn = make_fake_conn(["switch: "])
    steps.rename_config_to_backup(conn, LOG)
    assert conn.sent == ["rename flash:config.text flash:config.text.old"]


def test_boot_ios_without_setup_dialog(make_fake_conn):
    conn = make_fake_conn(["Switch> "])
    steps.boot_ios(conn, LOG)
    assert conn.sent == ["boot"]


def test_boot_ios_declines_setup_dialog(make_fake_conn):
    dialog = "Would you like to enter the initial configuration dialog? [yes/no]: "
    conn = make_fake_conn([dialog, "Switch> "])
    steps.boot_ios(conn, LOG)
    assert conn.sent == ["boot", "no"]


def test_boot_ios_prioritizes_setup_dialog_over_boot_continue_message(make_fake_conn):
    response = (
        "%PNP-6-PNP_SUDI_UPDATE: Device SUDI identified\n"
        "Would you like to enter the initial configuration dialog? [yes/no]: "
    )
    conn = make_fake_conn([response, "Switch> "])

    steps.boot_ios(conn, LOG)

    assert conn.sent == ["boot", "no"]


def test_boot_ios_answers_repeated_setup_dialog_prompts(make_fake_conn):
    dialog = "Would you like to enter the initial configuration dialog? [yes/no]: "
    retry = "% Please answer 'yes' or 'no'.\n" + dialog
    conn = make_fake_conn([dialog, retry, "Switch> "])

    steps.boot_ios(conn, LOG)

    assert conn.sent == ["boot", "no", "no"]


def test_confirm_user_exec_handles_setup_dialog_before_enable(make_fake_conn):
    dialog = "Would you like to enter the initial configuration dialog? [yes/no]: "
    conn = make_fake_conn([dialog, "Switch> "])

    output = steps.confirm_user_exec_prompt(conn, LOG)

    assert "Switch> " in output
    assert conn.sent == ["\r", "no"]


def test_boot_ios_enters_after_observed_boot_messages(make_fake_conn):
    dialog = "Would you like to enter the initial configuration dialog? [yes/no]: "
    conn = make_fake_conn(
        [
            "%CRYPTO-6-ISAKMP_ON_OFF: ISAKMP is OFF",
            dialog,
            "%PNP-6-PNP_SUDI_UPDATE: Device SUDI identified",
            "Switch> ",
        ]
    )

    output = steps.boot_ios(conn, LOG)

    assert "%CRYPTO-6-ISAKMP_ON_OFF" in output
    assert "%PNP-6-PNP_SUDI_UPDATE" in output
    assert conn.sent == ["boot", "\r", "no", "\r"]


def test_boot_ios_reconnects_after_serial_error(monkeypatch):
    class InterruptedConnection(FakeSerialConnection):
        def __init__(self):
            super().__init__(["Switch> "])
            self.interrupt_once = True
            self.open_count = 0

        def open(self):
            self.open_count += 1
            super().open()

        def read_until(self, pattern, timeout=60.0):
            if self.interrupt_once:
                self.interrupt_once = False
                raise serial.SerialException("ClearCommError failed")
            return super().read_until(pattern, timeout)

    conn = InterruptedConnection()
    conn.open()
    monkeypatch.setattr(steps.time, "sleep", lambda delay: None)

    output = steps.boot_ios(conn, LOG)

    assert "Switch> " in output
    assert conn.open_count == 2
    assert conn.sent == ["boot"]


def test_enter_privileged_mode_no_password_prompt(make_fake_conn):
    conn = make_fake_conn(["SW1#"])
    steps.enter_privileged_mode(conn, LOG)
    assert conn.sent == ["enable"]


def test_enter_privileged_mode_with_password_prompt(make_fake_conn):
    conn = make_fake_conn(["Password: ", "SW1#"])
    steps.enter_privileged_mode(conn, LOG, enable_password="secret")
    assert conn.sent == ["enable", "secret"]


def test_quiet_console_noise_sends_both_commands(make_fake_conn):
    conn = make_fake_conn(["SW1#", "SW1#"])
    steps.quiet_console_noise(conn, LOG)
    assert conn.sent == ["terminal length 0", "terminal no monitor"]


def test_restore_config_filename_success(make_fake_conn):
    conn = make_fake_conn(["Destination filename [config.text]?", "SW1#"])
    steps.restore_config_filename(conn, LOG)
    assert conn.sent == ["rename flash:config.text.old flash:config.text", "\r"]


def test_restore_config_filename_without_confirmation(make_fake_conn):
    conn = make_fake_conn(["SW1#"])
    steps.restore_config_filename(conn, LOG)
    assert conn.sent == ["rename flash:config.text.old flash:config.text"]


def test_restore_config_filename_raises_when_missing(make_fake_conn):
    conn = make_fake_conn(["%Error renaming flash:config.text.old SW1#"])
    with pytest.raises(ConfigRestoreFailed):
        steps.restore_config_filename(conn, LOG)


def test_load_saved_config_sends_copy_command(make_fake_conn):
    conn = make_fake_conn(["Destination filename [running-config]?", "SW1#"])
    steps.load_saved_config(conn, LOG)
    assert conn.sent == ["copy flash:config.text system:running-config", "\r"]


def test_load_saved_config_without_confirmation(make_fake_conn):
    conn = make_fake_conn(["SW1#"])
    steps.load_saved_config(conn, LOG)
    assert conn.sent == ["copy flash:config.text system:running-config"]


def test_set_new_passwords_sends_all_commands_in_order(make_fake_conn):
    conn = make_fake_conn(["SW1(config)#", "SW1(config)#", "SW1(config)#", "SW1(config)#", "SW1#"])
    steps.set_new_passwords(conn, LOG, "enableSecret1", "admin", "userPass1", "Core-SW1")
    assert conn.sent == [
        "configure terminal",
        "hostname Core-SW1",
        "enable secret enableSecret1",
        "username admin privilege 15 secret userPass1",
        "end",
    ]


def test_set_new_passwords_uses_longer_config_prompt_timeouts():
    class TimeoutRecordingConnection(FakeSerialConnection):
        def __init__(self):
            super().__init__(
                ["SW1(config)#", "SW1(config)#", "SW1(config)#", "SW1(config)#", "SW1#"]
            )
            self.timeouts = []

        def read_until(self, pattern, timeout=60.0):
            self.timeouts.append(timeout)
            return super().read_until(pattern, timeout)

    conn = TimeoutRecordingConnection()

    steps.set_new_passwords(conn, LOG, "enableSecret1", "admin", "userPass1", "Core-SW1")

    assert conn.timeouts == [30.0, 30.0, 30.0, 30.0, 10.0]


def test_save_config_success(make_fake_conn):
    conn = make_fake_conn(["Building configuration...\n[OK]"])
    steps.save_config(conn, LOG)
    assert conn.sent == ["write memory"]


def test_save_config_raises_without_ok(make_fake_conn):
    conn = make_fake_conn(["SW1#"])
    with pytest.raises(ConfigRestoreFailed):
        steps.save_config(conn, LOG)


def test_verify_saved_configuration_checks_running_and_startup_config(make_fake_conn):
    settings = (
        "hostname SW1\n"
        "enable secret 5 $HASH\n"
        "username admin privilege 15 secret 5 $HASH\n"
        "SW1#"
    )
    conn = make_fake_conn([settings, settings])

    result = steps.verify_saved_configuration(conn, LOG, "SW1", "admin")

    assert result is True
    assert conn.sent == [
        "show running-config | include ^hostname|^username|^enable secret",
        "show startup-config | include ^hostname|^username|^enable secret",
    ]


def test_verify_saved_configuration_fails_if_expected_setting_is_missing(make_fake_conn):
    running_config = (
        "hostname SW1\n"
        "enable secret 5 $HASH\n"
        "username admin privilege 15 secret 5 $HASH\n"
        "SW1#"
    )
    startup_config = "hostname SW1\nusername admin privilege 15 secret 5 $HASH\nSW1#"
    conn = make_fake_conn([running_config, startup_config, startup_config])

    result = steps.verify_saved_configuration(conn, LOG, "SW1", "admin")

    assert result is False


def test_verify_saved_configuration_retries_incomplete_response(make_fake_conn):
    incomplete = "enable secret 5 $HASH\nSW1#"
    complete = (
        "hostname SW1\n"
        "enable secret 5 $HASH\n"
        "username admin privilege 15 secret 5 $HASH\n"
        "SW1#"
    )
    conn = make_fake_conn([incomplete, complete, complete])

    result = steps.verify_saved_configuration(conn, LOG, "SW1", "admin")

    assert result is True
    assert conn.sent == [
        "show running-config | include ^hostname|^username|^enable secret",
        "show running-config | include ^hostname|^username|^enable secret",
        "show startup-config | include ^hostname|^username|^enable secret",
    ]


def test_verify_saved_configuration_confirms_running_hostname_from_prompt(make_fake_conn):
    running_config = (
        "enable secret 9 $HASH\n"
        "username admin privilege 15 secret 9 $HASH\n"
        "SW4#"
    )
    startup_config = (
        "hostname SW4\n"
        "enable secret 9 $HASH\n"
        "username admin privilege 15 secret 9 $HASH\n"
        "SW4#"
    )
    conn = make_fake_conn([running_config, running_config, startup_config])

    assert steps.verify_saved_configuration(conn, LOG, "SW4", "admin") is True


def test_verify_saved_configuration_does_not_expose_secret_hashes_to_callback():
    settings = (
        "hostname SW1\n"
        "enable secret 5 $HASH\n"
        "username admin privilege 15 secret 5 $HASH\n"
        "SW1#"
    )
    callback_data = []

    class CallbackConnection(SerialConnection):
        def __init__(self):
            super().__init__("COM3", on_data=callback_data.append)
            self.responses = [settings, settings]
            self.sent = []

        def send_line(self, text):
            self.sent.append(text)
            if self.on_data:
                self.on_data(f">>> {text}")

        def read_until(self, pattern, timeout=60.0):
            response = self.responses.pop(0)
            if self.on_data:
                self.on_data(response)
            return response

    conn = CallbackConnection()
    callback = conn.on_data

    assert steps.verify_saved_configuration(conn, LOG, "SW1", "admin") is True
    assert conn.on_data is callback
    assert all("$HASH" not in data for data in callback_data)


def test_identify_switch_parses_pid_and_serial():
    boot_output = "Best UDI [PID:WS-C2960X-48LPS-L,VID:V02,SN:FCW1928A7W2] identified"
    model, serial_number = steps.identify_switch(boot_output, LOG)
    assert model == "WS-C2960X-48LPS-L"
    assert serial_number == "FCW1928A7W2"


def test_identify_switch_returns_empty_strings_when_not_found():
    model, serial_number = steps.identify_switch("nothing useful here", LOG)
    assert model == ""
    assert serial_number == ""


def test_verify_enable_secret_when_console_section_is_unavailable(make_fake_conn):
    conn = make_fake_conn(["SW1>", "Password: ", "SW1#", "SW1#"])
    result = steps.verify_new_login(conn, LOG, "admin", "userPass1", "enableSecret1")
    assert result.user_password_verified is False
    assert result.enable_secret_verified is True
    assert result.console_login_restored is True
    assert conn.sent == [
        "disable",
        "enable",
        "enableSecret1",
        "show running-config",
    ]


def test_verify_new_login_success_with_username_prompt(make_fake_conn):
    conn = make_fake_conn(
        [
            "SW1>",
            "Password: ",
            "SW1#",
            "line con 0\n no login\nSW1#",
            "SW1(config)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1#",
            "SW1>",
            "Username: ",
            "Password: ",
            "SW1#",
            "SW1(config)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1#",
        ]
    )
    result = steps.verify_new_login(conn, LOG, "admin", "userPass1", "enableSecret1")
    assert result.user_password_verified is True
    assert result.enable_secret_verified is True
    assert result.console_login_restored is True
    assert conn.sent == [
        "disable",
        "enable",
        "enableSecret1",
        "show running-config",
        "configure terminal",
        "line console 0",
        "no login",
        "login local",
        "end",
        "disable",
        "exit",
        "admin",
        "userPass1",
        "configure terminal",
        "line console 0",
        "no login",
        "end",
    ]


def test_verify_new_login_preserves_existing_login_local_setting(make_fake_conn):
    conn = make_fake_conn(
        [
            "SW1>",
            "Password: ",
            "SW1#",
            "line console 0\n login local\nline vty 0 4\n login local\nSW1#",
            "SW1>",
            "Username: ",
            "Password: ",
            "SW1#",
        ]
    )

    result = steps.verify_new_login(conn, LOG, "admin", "userPass1", "enableSecret1")

    assert result.user_password_verified is True
    assert result.enable_secret_verified is True
    assert result.console_login_restored is True
    assert "configure terminal" not in conn.sent
    assert conn.sent == [
        "disable",
        "enable",
        "enableSecret1",
        "show running-config",
        "disable",
        "exit",
        "admin",
        "userPass1",
    ]


def test_verify_new_login_restores_original_console_auth_command(make_fake_conn):
    conn = make_fake_conn(
        [
            "SW1>",
            "Password: ",
            "SW1#",
            "line con 0\n login\n password 7 HASH\nSW1#",
            "SW1(config)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1#",
            "SW1>",
            "Username: ",
            "Password: ",
            "SW1#",
            "SW1(config)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1#",
        ]
    )

    result = steps.verify_new_login(conn, LOG, "admin", "userPass1", "enableSecret1")

    assert result.user_password_verified is True
    assert result.enable_secret_verified is True
    assert result.console_login_restored is True
    assert conn.sent[-5:] == [
        "configure terminal",
        "line console 0",
        "no login",
        "login",
        "end",
    ]


def test_verify_new_login_sends_enter_after_return_prompt(make_fake_conn):
    conn = make_fake_conn(
        [
            "SW1>",
            "Password: ",
            "SW1#",
            "line con 0\n no login\nSW1#",
            "SW1(config)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1#",
            "SW1>",
            "Press RETURN to get started.",
            "Username: ",
            "Password: ",
            "SW1#",
            "SW1(config)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1#",
        ]
    )

    result = steps.verify_new_login(conn, LOG, "admin", "userPass1", "enableSecret1")

    assert result.user_password_verified is True
    assert result.enable_secret_verified is True
    assert result.console_login_restored is True
    assert conn.sent == [
        "disable",
        "enable",
        "enableSecret1",
        "show running-config",
        "configure terminal",
        "line console 0",
        "no login",
        "login local",
        "end",
        "disable",
        "exit",
        "\r",
        "admin",
        "userPass1",
        "configure terminal",
        "line console 0",
        "no login",
        "end",
    ]


def test_verify_new_login_retries_enter_when_console_prompt_is_delayed(make_fake_conn):
    conn = make_fake_conn(
        [
            "SW1>",
            "Password: ",
            "SW1#",
            "line con 0\n no login\nSW1#",
            "SW1(config)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1#",
            "SW1>",
            "Press RETURN to get started.",
            "PnP discovery still running",
            "Username: ",
            "Password: ",
            "SW1#",
            "SW1(config)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1#",
        ]
    )

    result = steps.verify_new_login(conn, LOG, "admin", "userPass1", "enableSecret1")

    assert result.user_password_verified is True
    assert result.enable_secret_verified is True
    assert result.console_login_restored is True
    assert conn.sent.count("\r") == 2


def test_verify_new_login_fails_after_three_unanswered_enter_prompts(make_fake_conn):
    conn = make_fake_conn(
        [
            "SW1>",
            "Password: ",
            "SW1#",
            "line con 0\n no login\nSW1#",
            "SW1(config)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1#",
            "SW1>",
            "Press RETURN to get started.",
            "PnP message one",
            "PnP message two",
            "PnP message three",
        ]
    )

    result = steps.verify_new_login(conn, LOG, "admin", "userPass1", "enableSecret1")

    assert result.user_password_verified is False
    assert result.enable_secret_verified is True
    assert result.console_login_restored is False
    assert conn.sent.count("\r") == 3


def test_verify_new_login_failure_leaves_temporary_setting_unsaved(make_fake_conn):
    conn = make_fake_conn(
        [
            "SW1>",
            "Password: ",
            "SW1#",
            "line con 0\n no login\nSW1#",
            "SW1(config)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1(config-line)#",
            "SW1#",
            "SW1>",
            "Username: ",
            "Password: ",
            "Username: ",
        ]
    )
    result = steps.verify_new_login(conn, LOG, "admin", "userPass1", "enableSecret1")
    assert result.user_password_verified is False
    assert result.enable_secret_verified is True
    assert result.console_login_restored is False
    assert "write memory" not in conn.sent
