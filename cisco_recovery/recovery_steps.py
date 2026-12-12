"""Each function below performs exactly one step of the Cisco Catalyst
2960/2960-X/2960-XR password-recovery procedure.

Every function's only side effect is talking to the switch over
``conn`` (an object exposing ``send_line``, ``send_raw`` and
``read_until`` -- see ``serial_io.SerialConnection``) and reporting
through ``log``. On failure, each raises the most specific
``RecoveryError`` subclass that applies, so the orchestrator can stop
the workflow safely and the GUI can show a precise reason.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Tuple

import serial

from . import patterns
from .exceptions import (
    BootPromptTimeout,
    ConfigRestoreFailed,
    PasswordRecoveryDisabled,
)
from .serial_io import SerialTimeoutError


def _read_rommon_response(conn, log: logging.Logger, timeout: float) -> str:
    deadline = time.monotonic() + timeout
    pattern = f"({patterns.ROMMON_MORE})|({patterns.ROMMON_PROMPT})"
    output = []

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SerialTimeoutError(
                f"Timed out after {timeout}s waiting for the ROMMON prompt"
            )

        response = conn.read_until(pattern, timeout=remaining)
        output.append(response)
        if re.search(patterns.ROMMON_MORE, response, re.IGNORECASE):
            log.info("ROMMON output paused at -- MORE --; sending space to continue.")
            conn.send_raw(" ")
            continue
        return "".join(output)


def wait_for_rommon_prompt(conn, log: logging.Logger, timeout: float = 120.0) -> None:
    """Wait for the ``switch:`` boot loader prompt that appears while
    the Mode button is held during power-on."""
    log.info("Waiting for the ROMMON 'switch:' prompt (hold Mode now)...")
    deadline = time.monotonic() + timeout
    reconnect_needed = False
    last_serial_error = None

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            message = (
                "Did not see the 'switch:' prompt. Was Mode held early enough, "
                "and is the console cable connected before power-on?"
            )
            if last_serial_error is not None:
                message += f" Last serial error: {last_serial_error}"
            raise BootPromptTimeout(message) from last_serial_error

        if reconnect_needed:
            try:
                conn.close()
            except serial.SerialException as exc:
                log.warning("Error closing the interrupted serial connection: %s", exc)

            time.sleep(min(1.0, remaining))
            try:
                conn.open()
                reconnect_needed = False
                log.info("Serial connection restored.")
            except serial.SerialException as exc:
                last_serial_error = exc
                log.warning("Could not reopen serial connection; retrying: %s", exc)
                continue

        try:
            conn.read_until(patterns.ROMMON_PROMPT, timeout=remaining)
            break
        except SerialTimeoutError as exc:
            raise BootPromptTimeout(
                "Did not see the 'switch:' prompt. Was Mode held early enough, "
                "and is the console cable connected before power-on?"
            ) from exc
        except serial.SerialException as exc:
            last_serial_error = exc
            reconnect_needed = True
            log.warning(
                "Serial connection interrupted while waiting for ROMMON; reconnecting: %s",
                exc,
            )

    log.info("ROMMON prompt detected.")


def initialize_flash(conn, log: logging.Logger) -> None:
    log.info("Initializing flash filesystem (flash_init)...")
    conn.send_line("flash_init")
    _read_rommon_response(conn, log, timeout=30.0)
    log.info("Flash initialized.")


def list_flash(conn, log: logging.Logger) -> str:
    log.info("Listing flash: contents (dir flash:)...")
    conn.send_line("dir flash:")
    output = _read_rommon_response(conn, log, timeout=20.0)
    log.debug("flash listing:\n%s", output)
    return output


def check_recovery_allowed(flash_listing: str, log: logging.Logger) -> None:
    """Raise PasswordRecoveryDisabled if the switch reports that
    `no service password-recovery` is set. Wiping the config in that
    case is a destructive, separate decision -- this tool will not do
    it automatically."""
    if re.search(patterns.RECOVERY_DISABLED, flash_listing, re.IGNORECASE):
        log.error("Password recovery appears to be disabled on this switch.")
        raise PasswordRecoveryDisabled(
            "no service password-recovery is set; the config must be wiped "
            "instead of restored. This tool does not do that automatically."
        )


def rename_config_to_backup(conn, log: logging.Logger) -> None:
    log.info("Renaming flash:config.text -> flash:config.text.old...")
    conn.send_line("rename flash:config.text flash:config.text.old")
    _read_rommon_response(conn, log, timeout=20.0)
    log.info("Startup-config hidden from the boot loader.")


def boot_ios(conn, log: logging.Logger, timeout: float = 150.0) -> None:
    log.info("Booting IOS (boot)...")
    conn.send_line("boot")
    output = conn.read_until(
        f"({patterns.SETUP_DIALOG})|({patterns.USER_EXEC_PROMPT})",
        timeout=timeout,
    )
    if re.search(patterns.SETUP_DIALOG, output):
        log.info("Setup dialog detected; declining it.")
        conn.send_line("no")
        output += conn.read_until(patterns.USER_EXEC_PROMPT, timeout=30.0)
    log.info("Switch booted to user EXEC mode.")
    return output


def enter_privileged_mode(conn, log: logging.Logger, enable_password: str = "") -> None:
    log.info("Entering privileged EXEC mode (enable)...")
    conn.send_line("enable")
    output = conn.read_until(
        f"({patterns.PASSWORD_PROMPT})|({patterns.PRIV_EXEC_PROMPT})", timeout=10.0
    )
    if re.search(patterns.PASSWORD_PROMPT, output):
        conn.send_line(enable_password)
        conn.read_until(patterns.PRIV_EXEC_PROMPT, timeout=10.0)
    log.info("Now in privileged EXEC mode.")


def quiet_console_noise(conn, log: logging.Logger) -> None:
    """Stop unsolicited log messages from interleaving with command
    output, so later pattern matching stays reliable."""
    log.info("Quieting console logging and pagination...")
    conn.send_line("terminal length 0")
    conn.read_until(patterns.PRIV_EXEC_PROMPT, timeout=10.0)
    conn.send_line("terminal no monitor")
    conn.read_until(patterns.PRIV_EXEC_PROMPT, timeout=10.0)
    log.info("Console noise quieted.")


def restore_config_filename(conn, log: logging.Logger) -> None:
    log.info("Restoring flash:config.text.old -> flash:config.text...")
    conn.send_line("rename flash:config.text.old flash:config.text")
    output = conn.read_until(patterns.PRIV_EXEC_PROMPT, timeout=15.0)
    if re.search(patterns.FILE_NOT_FOUND, output):
        raise ConfigRestoreFailed(
            "flash:config.text.old was not found; nothing to restore."
        )
    log.info("Original startup-config filename restored.")


def load_saved_config(conn, log: logging.Logger) -> None:
    log.info("Loading flash:config.text into the running configuration...")
    conn.send_line("copy flash:config.text system:running-config")
    conn.read_until(patterns.PRIV_EXEC_PROMPT, timeout=20.0)
    log.info("Running configuration restored from flash.")


def set_new_passwords(
    conn,
    log: logging.Logger,
    enable_secret: str,
    username: str,
    user_password: str,
    hostname: str = "SW1",
) -> None:
    log.info("Setting hostname '%s', enable secret, and local user '%s'...", hostname, username)
    conn.send_line("configure terminal")
    conn.read_until(patterns.CONFIG_PROMPT, timeout=10.0)
    conn.send_line(f"hostname {hostname}")
    conn.read_until(patterns.CONFIG_PROMPT, timeout=10.0)
    conn.send_line(f"enable secret {enable_secret}")
    conn.read_until(patterns.CONFIG_PROMPT, timeout=10.0)
    conn.send_line(f"username {username} privilege 15 secret {user_password}")
    conn.read_until(patterns.CONFIG_PROMPT, timeout=10.0)
    conn.send_line("end")
    conn.read_until(patterns.PRIV_EXEC_PROMPT, timeout=10.0)
    log.info("New credentials configured.")


def save_config(conn, log: logging.Logger) -> None:
    log.info("Saving configuration (write memory)...")
    conn.send_line("write memory")
    output = conn.read_until(
        f"({patterns.OK_RESULT})|({patterns.PRIV_EXEC_PROMPT})", timeout=30.0
    )
    if not re.search(patterns.OK_RESULT, output):
        raise ConfigRestoreFailed(
            "write memory did not report [OK]; config may not be saved."
        )
    log.info("Configuration saved to startup-config.")


def identify_switch(boot_output: str, log: logging.Logger) -> Tuple[str, str]:
    """Parse the PID and serial number Cisco prints during boot (the
    PnP 'Best UDI' line) so the detected model/serial can be logged and
    cross-checked against what the user selected in the GUI."""
    pid_match = re.search(patterns.PID_LINE, boot_output)
    serial_match = re.search(patterns.SERIAL_LINE, boot_output)
    model = pid_match.group(1) if pid_match else ""
    serial_number = serial_match.group(1) if serial_match else ""
    if model or serial_number:
        log.info(
            "Detected switch PID=%s SN=%s", model or "unknown", serial_number or "unknown"
        )
    return model, serial_number


def verify_new_login(
    conn,
    log: logging.Logger,
    username: str,
    user_password: str,
) -> bool:
    """Log out and back in on the same console session using the newly
    created credentials, to prove the recovery actually worked -- no
    SSH required."""
    log.info("Verifying new credentials on the console...")
    conn.send_line("disable")
    conn.read_until(patterns.USER_EXEC_PROMPT, timeout=10.0)
    conn.send_line("exit")
    output = conn.read_until(
        f"({patterns.USERNAME_PROMPT})|({patterns.USER_EXEC_PROMPT})", timeout=15.0
    )
    if re.search(patterns.USERNAME_PROMPT, output):
        conn.send_line(username)
        conn.read_until(patterns.PASSWORD_PROMPT, timeout=10.0)
        conn.send_line(user_password)
    output = conn.read_until(
        f"({patterns.PRIV_EXEC_PROMPT})|({patterns.USER_EXEC_PROMPT})", timeout=15.0
    )
    success = bool(re.search(patterns.PRIV_EXEC_PROMPT, output))
    if success:
        log.info("Login verification succeeded: new user reached privileged mode.")
    else:
        log.warning("Login verification failed: did not reach privileged mode.")
    return success
