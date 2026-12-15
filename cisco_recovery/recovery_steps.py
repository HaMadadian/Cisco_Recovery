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
from dataclasses import dataclass
from typing import Optional, Tuple

import serial

from . import patterns
from .exceptions import (
    BootPromptTimeout,
    ConfigRestoreFailed,
    PasswordRecoveryDisabled,
)
from .serial_io import SerialConnection, SerialTimeoutError


@dataclass(frozen=True)
class CredentialVerification:
    user_password_verified: bool
    enable_secret_verified: bool
    console_login_restored: bool = True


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
        pager_count = len(
            re.findall(patterns.ROMMON_MORE, response, re.IGNORECASE)
        )
        if pager_count:
            for _ in range(pager_count):
                log.info(
                    "ROMMON output paused at -- MORE --; sending Enter to continue."
                )
                conn.send_raw("\r")
            deadline = time.monotonic() + timeout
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
    _read_rommon_response(conn, log, timeout=90.0)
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


def boot_ios(conn, log: logging.Logger, timeout: float = 300.0) -> str:
    log.info("Booting IOS (boot)...")
    conn.send_line("boot")
    return _wait_for_ios_user_exec(conn, log, timeout=timeout)


def confirm_user_exec_prompt(conn, log: logging.Logger, timeout: float = 15.0) -> str:
    """Refresh and confirm the IOS prompt before sending an EXEC command."""
    log.info("Confirming the IOS user EXEC prompt before sending 'enable'.")
    return _wait_for_ios_user_exec(
        conn,
        log,
        timeout=timeout,
        press_enter=True,
    )


def _wait_for_ios_user_exec(
    conn,
    log: logging.Logger,
    timeout: float,
    press_enter: bool = False,
) -> str:
    log.info("Waiting for the IOS user EXEC prompt or initial setup dialog.")
    if press_enter:
        conn.send_raw("\r")

    output = []
    setup_dialog_attempts = 0
    return_prompt_attempts = 0
    target_pattern = (
        f"({patterns.SETUP_DIALOG})|({patterns.USER_EXEC_PROMPT})"
        f"|({patterns.RETURN_TO_START_PROMPT})"
    )
    while True:
        response = _read_boot_output(
            conn,
            target_pattern,
            log,
            timeout=timeout,
        )
        output.append(response)
        if re.search(patterns.SETUP_DIALOG, response, re.IGNORECASE):
            setup_dialog_attempts += 1
            if setup_dialog_attempts > 3:
                raise SerialTimeoutError(
                    "The IOS initial configuration dialog continued after three 'no' responses"
                )
            log.info(
                "Initial configuration dialog detected; sending 'no' "
                "(attempt %d of 3).",
                setup_dialog_attempts,
            )
            conn.send_line("no")
            log.info("Waiting for the IOS user EXEC prompt after declining setup.")
            continue
        if re.search(patterns.RETURN_TO_START_PROMPT, response, re.IGNORECASE):
            return_prompt_attempts += 1
            if return_prompt_attempts > 3:
                raise SerialTimeoutError(
                    "IOS continued to request Enter instead of showing the user EXEC prompt"
                )
            log.info("IOS requested Enter to continue; sending Enter.")
            conn.send_raw("\r")
            continue
        log.info("IOS user EXEC prompt detected.")
        return "".join(output)


def _read_boot_output(
    conn, target_pattern: str, log: logging.Logger, timeout: float
) -> str:
    pattern = f"({target_pattern})|({patterns.BOOT_CONTINUE_PROMPT})"
    output = []
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise SerialTimeoutError(
                f"Timed out after {timeout}s waiting for the IOS boot prompt"
            )
        try:
            response = conn.read_until(pattern, timeout=remaining)
        except serial.SerialException as exc:
            _reconnect_serial_connection(conn, log, deadline, "IOS boot", exc)
            continue
        output.append(response)
        if re.search(target_pattern, response, re.IGNORECASE):
            return "".join(output)
        if re.search(patterns.BOOT_CONTINUE_PROMPT, response, re.IGNORECASE):
            log.info("Boot output paused; sending Enter to continue.")
            while True:
                try:
                    conn.send_raw("\r")
                    break
                except serial.SerialException as exc:
                    _reconnect_serial_connection(conn, log, deadline, "IOS boot", exc)
            continue
        return "".join(output)


def _reconnect_serial_connection(
    conn,
    log: logging.Logger,
    deadline: float,
    stage: str,
    cause: serial.SerialException,
) -> None:
    log.warning("Serial connection interrupted during %s; reconnecting: %s", stage, cause)
    try:
        conn.close()
    except serial.SerialException as exc:
        log.warning("Error closing the interrupted serial connection: %s", exc)

    last_error = cause
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise serial.SerialException(
                f"Could not restore the serial connection during {stage} "
                f"before the {stage} timeout: {last_error}"
            ) from last_error

        time.sleep(min(1.0, remaining))
        try:
            conn.open()
            log.info("Serial connection restored during %s.", stage)
            return
        except serial.SerialException as exc:
            last_error = exc
            log.warning("Could not reopen the serial port; retrying: %s", exc)


def enter_privileged_mode(conn, log: logging.Logger, enable_password: str = "") -> None:
    log.info("Entering privileged EXEC mode (enable)...")
    conn.send_line("enable")
    output = conn.read_until(
        f"({patterns.PASSWORD_PROMPT})|({patterns.PRIV_EXEC_PROMPT})", timeout=10.0
    )
    if re.search(patterns.PASSWORD_PROMPT, output):
        log.info("Enable password prompt detected; sending the supplied response.")
        conn.send_line(enable_password)
        conn.read_until(patterns.PRIV_EXEC_PROMPT, timeout=10.0)
    else:
        log.info("Enable command did not require a password.")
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
    output = _read_privileged_prompt_with_filename_confirmation(conn, timeout=15.0)
    if re.search(patterns.FILE_NOT_FOUND, output):
        raise ConfigRestoreFailed(
            "flash:config.text.old was not found; nothing to restore."
        )
    log.info("Original startup-config filename restored.")


def load_saved_config(conn, log: logging.Logger) -> None:
    log.info("Loading flash:config.text into the running configuration...")
    conn.send_line("copy flash:config.text system:running-config")
    _read_privileged_prompt_with_filename_confirmation(conn, timeout=20.0)
    log.info("Running configuration restored from flash.")


def _read_privileged_prompt_with_filename_confirmation(conn, timeout: float) -> str:
    prompt_pattern = (
        f"({patterns.DESTINATION_FILENAME_PROMPT})|({patterns.PRIV_EXEC_PROMPT})"
    )
    output = conn.read_until(prompt_pattern, timeout=timeout)
    if re.search(patterns.DESTINATION_FILENAME_PROMPT, output, re.IGNORECASE):
        conn.send_raw("\r")
        output += conn.read_until(patterns.PRIV_EXEC_PROMPT, timeout=timeout)
    return output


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
    conn.read_until(patterns.CONFIG_PROMPT, timeout=30.0)
    conn.send_line(f"hostname {hostname}")
    conn.read_until(patterns.CONFIG_PROMPT, timeout=30.0)
    conn.send_line(f"enable secret {enable_secret}")
    conn.read_until(patterns.CONFIG_PROMPT, timeout=30.0)
    conn.send_line(f"username {username} privilege 15 secret {user_password}")
    conn.read_until(patterns.CONFIG_PROMPT, timeout=30.0)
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


def reload_switch(conn, log: logging.Logger) -> None:
    """Reload IOS after the saved configuration and credentials are verified."""
    log.info("Requesting a switch reload...")
    conn.send_line("reload")
    output = conn.read_until(
        f"({patterns.RELOAD_SAVE_PROMPT})|({patterns.RELOAD_CONFIRMATION})",
        timeout=30.0,
    )
    if re.search(patterns.RELOAD_SAVE_PROMPT, output, re.IGNORECASE):
        log.info("Keeping the verified startup configuration; declining the save prompt.")
        conn.send_line("no")
        conn.read_until(patterns.RELOAD_CONFIRMATION, timeout=30.0)
    conn.send_raw("\r")
    log.info("Switch reload confirmed.")


def _read_config_summary(conn, command: str) -> str:
    serial_conn = conn if isinstance(conn, SerialConnection) else None
    callback = serial_conn.on_data if serial_conn is not None else None
    if serial_conn is not None:
        serial_conn.on_data = None
    try:
        conn.send_line(command)
        return conn.read_until(patterns.PRIV_EXEC_PROMPT, timeout=15.0)
    finally:
        if serial_conn is not None:
            serial_conn.on_data = callback


def verify_saved_configuration(
    conn,
    log: logging.Logger,
    hostname: str,
    username: str,
) -> bool:
    """Verify the requested settings are present in running and startup config."""
    command = " | include ^hostname|^username|^enable secret"
    configs = (
        ("running", "show running-config" + command),
        ("startup", "show startup-config" + command),
    )
    expected = (
        (
            "hostname",
            re.compile(rf"^hostname\s+{re.escape(hostname)}\s*$", re.MULTILINE),
        ),
        (
            "local user",
            re.compile(
                rf"^username\s+{re.escape(username)}\s+privilege\s+15"
                r"\s+secret(?:\s+\d+)?\s+\S+\s*$",
                re.MULTILINE,
            ),
        ),
        (
            "enable secret",
            re.compile(r"^enable secret(?:\s+\d+)?\s+\S+\s*$", re.MULTILINE),
        ),
    )
    all_verified = True

    log.info("Checking requested settings in running and startup configuration...")
    for config_name, command in configs:
        output = _read_config_summary(conn, command)
        missing_settings = [
            setting for setting, pattern in expected if not pattern.search(output)
        ]
        if missing_settings:
            log.warning(
                "The %s configuration response did not include %s; retrying the read.",
                config_name,
                ", ".join(missing_settings),
            )
            output = _read_config_summary(conn, command)

        for setting, pattern in expected:
            present = bool(pattern.search(output))
            if (
                not present
                and config_name == "running"
                and setting == "hostname"
            ):
                prompt = re.compile(
                    rf"(?m)^\s*{re.escape(hostname)}#(?=[ \t]|\r?$)"
                )
                present = bool(prompt.search(output))
                if present:
                    log.info(
                        "Active hostname '%s' is confirmed by the running EXEC prompt.",
                        hostname,
                    )

            if present:
                log.info("%s is present in %s configuration.", setting, config_name)
            else:
                log.error("%s was not found in %s configuration.", setting, config_name)
                all_verified = False

    return all_verified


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


def _read_console_login_command(conn, log: logging.Logger) -> Optional[str]:
    log.info("Reading console-line settings from the running configuration...")
    output = _read_config_summary(conn, "show running-config")
    in_console_section = False
    section_found = False
    for line in output.splitlines():
        stripped = line.strip()
        if re.fullmatch(r"line\s+(?:con|console)\s+0", stripped, re.IGNORECASE):
            in_console_section = True
            section_found = True
            continue
        if not in_console_section:
            continue
        if stripped == "!" or re.match(r"line\s+", stripped, re.IGNORECASE):
            break
        if re.fullmatch(r"(?:no\s+)?login(?:\s+.*)?", stripped, re.IGNORECASE):
            log.info("Console-line login directive found.")
            return stripped
    if section_found:
        log.info("Console line has no explicit login directive; treating it as no login.")
        return "no login"
    log.warning("Could not read the console-line configuration; not changing it.")
    return None


def _set_console_login_command(conn, login_command: str) -> None:
    conn.send_line("configure terminal")
    conn.read_until(patterns.CONFIG_PROMPT, timeout=30.0)
    conn.send_line("line console 0")
    conn.read_until(patterns.CONFIG_LINE_PROMPT, timeout=30.0)
    conn.send_line("no login")
    conn.read_until(patterns.CONFIG_LINE_PROMPT, timeout=30.0)
    if login_command.lower() != "no login":
        conn.send_line(login_command)
        conn.read_until(patterns.CONFIG_LINE_PROMPT, timeout=30.0)
    conn.send_line("end")
    conn.read_until(patterns.PRIV_EXEC_PROMPT, timeout=10.0)


def _verify_enable_secret(
    conn,
    log: logging.Logger,
    enable_secret: str,
) -> bool:
    log.info("Verifying the enable secret from user EXEC mode...")
    try:
        conn.send_line("disable")
        conn.read_until(patterns.USER_EXEC_PROMPT, timeout=10.0)
        conn.send_line("enable")
        output = conn.read_until(
            f"({patterns.PASSWORD_PROMPT})|({patterns.PRIV_EXEC_PROMPT})",
            timeout=10.0,
        )
    except SerialTimeoutError as exc:
        log.warning("Could not reach the enable-secret prompt: %s", exc)
        return False

    if not re.search(patterns.PASSWORD_PROMPT, output):
        log.warning("The switch did not request the enable secret.")
        return False

    conn.send_line(enable_secret)
    try:
        output = conn.read_until(
            f"({patterns.PRIV_EXEC_PROMPT})|({patterns.USER_EXEC_PROMPT})",
            timeout=15.0,
        )
    except SerialTimeoutError as exc:
        log.warning("The switch did not accept the enable secret: %s", exc)
        return False

    success = bool(re.search(patterns.PRIV_EXEC_PROMPT, output))
    if success:
        log.info("Enable-secret authentication succeeded.")
    else:
        log.warning("The switch rejected the enable secret.")
    return success


def _enter_privileged_with_secret(
    conn,
    log: logging.Logger,
    enable_secret: str,
) -> bool:
    conn.send_line("enable")
    try:
        output = conn.read_until(
            f"({patterns.PASSWORD_PROMPT})|({patterns.PRIV_EXEC_PROMPT})"
            f"|({patterns.USER_EXEC_PROMPT})",
            timeout=10.0,
        )
    except SerialTimeoutError as exc:
        log.warning("Could not return to privileged EXEC mode: %s", exc)
        return False

    if re.search(patterns.PRIV_EXEC_PROMPT, output):
        return True
    if not re.search(patterns.PASSWORD_PROMPT, output):
        return False

    conn.send_line(enable_secret)
    try:
        output = conn.read_until(
            f"({patterns.PRIV_EXEC_PROMPT})|({patterns.USER_EXEC_PROMPT})",
            timeout=15.0,
        )
    except SerialTimeoutError as exc:
        log.warning("Could not return to privileged EXEC mode: %s", exc)
        return False
    return bool(re.search(patterns.PRIV_EXEC_PROMPT, output))


def _verify_user_password(
    conn,
    log: logging.Logger,
    username: str,
    user_password: str,
    enable_secret: str,
) -> Tuple[bool, bool]:
    try:
        conn.send_line("disable")
        conn.read_until(patterns.USER_EXEC_PROMPT, timeout=10.0)
        conn.send_line("exit")
        output = conn.read_until(
            f"({patterns.USERNAME_PROMPT})|({patterns.USER_EXEC_PROMPT})"
            f"|({patterns.PRIV_EXEC_PROMPT})|({patterns.RETURN_TO_START_PROMPT})",
            timeout=15.0,
        )
    except SerialTimeoutError as exc:
        log.warning("Could not reach a fresh console login prompt: %s", exc)
        return False, False

    if re.search(patterns.RETURN_TO_START_PROMPT, output, re.IGNORECASE):
        prompt_pattern = (
            f"({patterns.USERNAME_PROMPT})|({patterns.USER_EXEC_PROMPT})"
            f"|({patterns.PRIV_EXEC_PROMPT})"
        )
        for attempt in range(1, 4):
            log.info(
                "Console requested Return; sending Enter (attempt %d of 3)...",
                attempt,
            )
            conn.send_raw("\r")
            try:
                output = conn.read_until(prompt_pattern, timeout=5.0)
                break
            except SerialTimeoutError as exc:
                if attempt == 3:
                    log.warning(
                        "No console login prompt appeared after three Enter attempts: %s",
                        exc,
                    )
                    return False, False

    if re.search(patterns.USERNAME_PROMPT, output):
        conn.send_line(username)
        try:
            output = conn.read_until(
                f"({patterns.PASSWORD_PROMPT})|({patterns.USERNAME_PROMPT})",
                timeout=10.0,
            )
        except SerialTimeoutError as exc:
            log.warning("No password prompt appeared for the new username: %s", exc)
            return False, False

        if re.search(patterns.USERNAME_PROMPT, output):
            log.warning("The switch did not accept the new username.")
            return False, False

        conn.send_line(user_password)
        try:
            output = conn.read_until(
                f"({patterns.PRIV_EXEC_PROMPT})|({patterns.USER_EXEC_PROMPT})"
                f"|({patterns.USERNAME_PROMPT})",
                timeout=15.0,
            )
        except SerialTimeoutError as exc:
            log.warning("Could not verify the new user password: %s", exc)
            return False, False

        if re.search(patterns.USERNAME_PROMPT, output):
            log.warning("The switch rejected the new user password.")
            return False, False
        if re.search(patterns.PRIV_EXEC_PROMPT, output):
            log.info("Local username/password authentication succeeded.")
            return True, True
        if re.search(patterns.USER_EXEC_PROMPT, output):
            log.info("Local username/password authentication succeeded.")
            return True, _enter_privileged_with_secret(conn, log, enable_secret)
        return False, False
    elif re.search(patterns.USER_EXEC_PROMPT, output):
        log.warning(
            "The console did not request a username; the local user password was not verified."
        )
        return False, _enter_privileged_with_secret(conn, log, enable_secret)
    elif re.search(patterns.PRIV_EXEC_PROMPT, output):
        log.warning(
            "The console did not request a username; the local user password was not verified."
        )
        return False, True
    log.warning("No recognized prompt appeared for local-user verification.")
    return False, False


def verify_new_login(
    conn,
    log: logging.Logger,
    username: str,
    user_password: str,
    enable_secret: str,
) -> CredentialVerification:
    """Test the enable secret and user login, temporarily enabling console login if needed."""
    enable_secret_verified = _verify_enable_secret(conn, log, enable_secret)
    if not enable_secret_verified:
        return CredentialVerification(False, False)

    original_login_command = _read_console_login_command(conn, log)
    if original_login_command is None:
        return CredentialVerification(False, enable_secret_verified)

    temporary_login = original_login_command.lower() != "login local"
    if temporary_login:
        log.info("Temporarily enabling local login on the console for password verification.")
        try:
            _set_console_login_command(conn, "login local")
        except (SerialTimeoutError, serial.SerialException) as exc:
            log.error("Could not enable temporary console login: %s", exc)
            try:
                conn.send_line("end")
                conn.read_until(patterns.PRIV_EXEC_PROMPT, timeout=10.0)
                _set_console_login_command(conn, original_login_command)
            except (SerialTimeoutError, serial.SerialException) as restore_exc:
                log.error(
                    "Could not restore the original console login setting. The saved "
                    "startup configuration is unchanged; power-cycle the switch to restore "
                    "its saved console-line setting: %s",
                    restore_exc,
                )
                return CredentialVerification(False, enable_secret_verified, False)
            return CredentialVerification(False, enable_secret_verified)

    try:
        user_password_verified, privileged_mode = _verify_user_password(
            conn, log, username, user_password, enable_secret
        )
    except serial.SerialException as exc:
        log.error(
            "Serial communication failed during user authentication: %s", exc
        )
        if temporary_login:
            log.error(
                "The temporary console login setting was not saved to startup "
                "configuration; power-cycle the switch to restore its saved "
                "console-line setting."
            )
        return CredentialVerification(
            False,
            enable_secret_verified,
            not temporary_login,
        )

    if temporary_login and not privileged_mode:
        log.error(
            "The temporary console login setting could not be restored because the "
            "session did not return to privileged mode. It was not saved to startup "
            "configuration; power-cycle the switch to restore the saved console-line setting."
        )
        return CredentialVerification(
            user_password_verified,
            enable_secret_verified,
            False,
        )

    if temporary_login:
        log.info("Restoring the original console login setting...")
        try:
            _set_console_login_command(conn, original_login_command)
        except (SerialTimeoutError, serial.SerialException) as exc:
            log.error(
                "Could not restore the original console login setting. The temporary "
                "setting was not saved to startup configuration; power-cycle the switch "
                "to restore its saved console-line setting: %s",
                exc,
            )
            return CredentialVerification(
                user_password_verified,
                enable_secret_verified,
                False,
            )
        log.info("Original console login setting restored.")

    return CredentialVerification(user_password_verified, enable_secret_verified)
