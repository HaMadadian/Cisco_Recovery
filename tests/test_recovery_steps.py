import logging

import pytest
import serial

from cisco_recovery import recovery_steps as steps
from cisco_recovery.exceptions import (
    BootPromptTimeout,
    ConfigRestoreFailed,
    PasswordRecoveryDisabled,
)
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

    assert conn.sent == ["flash_init", " "]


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
    assert conn.sent == ["dir flash:", " "]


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
    conn = make_fake_conn(["SW1#"])
    steps.restore_config_filename(conn, LOG)
    assert conn.sent == ["rename flash:config.text.old flash:config.text"]


def test_restore_config_filename_raises_when_missing(make_fake_conn):
    conn = make_fake_conn(["%Error renaming flash:config.text.old SW1#"])
    with pytest.raises(ConfigRestoreFailed):
        steps.restore_config_filename(conn, LOG)


def test_load_saved_config_sends_copy_command(make_fake_conn):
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


def test_save_config_success(make_fake_conn):
    conn = make_fake_conn(["Building configuration...\n[OK]"])
    steps.save_config(conn, LOG)
    assert conn.sent == ["write memory"]


def test_save_config_raises_without_ok(make_fake_conn):
    conn = make_fake_conn(["SW1#"])
    with pytest.raises(ConfigRestoreFailed):
        steps.save_config(conn, LOG)


def test_identify_switch_parses_pid_and_serial():
    boot_output = "Best UDI [PID:WS-C2960X-48LPS-L,VID:V02,SN:FCW1928A7W2] identified"
    model, serial_number = steps.identify_switch(boot_output, LOG)
    assert model == "WS-C2960X-48LPS-L"
    assert serial_number == "FCW1928A7W2"


def test_identify_switch_returns_empty_strings_when_not_found():
    model, serial_number = steps.identify_switch("nothing useful here", LOG)
    assert model == ""
    assert serial_number == ""


def test_verify_new_login_success_no_username_prompt(make_fake_conn):
    # Some IOS configs reuse the same EXEC session without re-prompting
    # for a username; here the switch goes straight back to '>' then '#'.
    conn = make_fake_conn(["SW1>", "SW1>", "SW1#"])
    result = steps.verify_new_login(conn, LOG, "admin", "userPass1")
    assert result is True


def test_verify_new_login_success_with_username_prompt(make_fake_conn):
    conn = make_fake_conn(["SW1>", "Username: ", "Password: ", "SW1#"])
    result = steps.verify_new_login(conn, LOG, "admin", "userPass1")
    assert result is True
    assert conn.sent == ["disable", "exit", "admin", "userPass1"]


def test_verify_new_login_failure(make_fake_conn):
    conn = make_fake_conn(["SW1>", "SW1>", "SW1>"])
    result = steps.verify_new_login(conn, LOG, "admin", "userPass1")
    assert result is False
