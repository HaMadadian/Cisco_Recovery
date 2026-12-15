"""Coordinates the full password-recovery workflow: calls each step
from ``recovery_steps`` in order, drives the mode-button prompts shown
to the user, and reports progress through callbacks the GUI (or a
future CLI) can subscribe to.

This is the only module that knows the *order* of steps; each step
itself stays single-purpose and testable in isolation.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional
from uuid import uuid4

import serial

from . import recovery_steps as steps
from .exceptions import RecoveryError
from .logger_setup import default_log_dir, rename_log_file, setup_logger
from .serial_io import (
    SerialConnection,
    SerialTimeoutError,
    find_new_serial_port,
    get_available_serial_ports,
)

ProgressCallback = Callable[[str], None]
ConnectionFactory = Callable[[str], SerialConnection]
SerialDataCallback = Callable[[str], None]
ModelMatchCallback = Callable[[str], None]
ModelMismatchCallback = Callable[[str, str], bool]
PortDetectedCallback = Callable[[str], None]
PORT_DETECTION_TIMEOUT = 120.0


@dataclass
class RecoveryRequest:
    port: str
    model: str
    enable_secret: str
    username: str
    user_password: str
    hostname: str = "SW1"
    serial_number: str = ""
    log_dir: Path = field(default_factory=default_log_dir)


@dataclass
class RecoveryResult:
    success: bool
    detected_model: str = ""
    detected_serial: str = ""
    login_verified: bool = False
    configuration_verified: bool = False
    user_password_verified: bool = False
    enable_secret_verified: bool = False
    console_login_restored: bool = True
    error: Optional[str] = None


def _default_connection_factory(port: str) -> SerialConnection:
    return SerialConnection(port=port)


class RecoveryWorkflow:
    """One run of the password-recovery procedure against a single switch."""

    def __init__(
        self,
        request: RecoveryRequest,
        connection_factory: Optional[ConnectionFactory] = None,
        on_prompt: Optional[ProgressCallback] = None,
        gui_log_callback: Optional[Callable[[str], None]] = None,
        on_model_match: Optional[ModelMatchCallback] = None,
        on_model_mismatch: Optional[ModelMismatchCallback] = None,
        serial_data_callback: Optional[SerialDataCallback] = None,
        on_port_detected: Optional[PortDetectedCallback] = None,
    ):
        self.request = request
        self._connection_factory = connection_factory or _default_connection_factory
        self._on_prompt = on_prompt or (lambda msg: None)
        self._on_model_match = on_model_match or (lambda model: None)
        self._on_model_mismatch = on_model_mismatch
        self._serial_data_callback = serial_data_callback
        self._on_port_detected = on_port_detected
        self._log_dir = request.log_dir
        self.log: logging.Logger = setup_logger(
            model="temp",
            serial_number=uuid4().hex,
            log_dir=request.log_dir,
            gui_callback=gui_log_callback,
        )

    def run(self) -> RecoveryResult:
        auto_detect_port = not self.request.port
        conn: Optional[SerialConnection] = None
        detected_model = detected_serial = ""
        try:
            if auto_detect_port:
                existing_ports = get_available_serial_ports()
                self._on_prompt(
                    "Press and HOLD the Mode button, then power on the switch. "
                    "Waiting for its console port to appear..."
                )
                port = find_new_serial_port(
                    existing_ports,
                    timeout=PORT_DETECTION_TIMEOUT,
                )
                if port is None:
                    raise RecoveryError(
                        f"No new console port detected within "
                        f"{PORT_DETECTION_TIMEOUT:g} seconds. Ensure the port was "
                        "not already present when recovery started, or select an "
                        "available port manually."
                    )
                self.request.port = port
                if self._on_port_detected is not None:
                    self._on_port_detected(port)
                self._on_prompt(
                    f"Console port {port} found. RELEASE the Mode button now."
                )

            conn = self._connection_factory(self.request.port)
            if self._serial_data_callback is not None and isinstance(conn, SerialConnection):
                conn.on_data = self._serial_data_callback
            conn.open()
            self.log.info("Serial port %s opened.", self.request.port)

            if not auto_detect_port:
                self._on_prompt(
                    "Turn off the switch, then press and HOLD the Mode button, "
                    "then power on the switch."
                )
            steps.wait_for_rommon_prompt(conn, self.log)
            if not auto_detect_port:
                self._on_prompt("Boot loader detected. RELEASE the Mode button now.")

            steps.initialize_flash(conn, self.log)
            listing = steps.list_flash(conn, self.log)
            steps.check_recovery_allowed(listing, self.log)

            steps.rename_config_to_backup(conn, self.log)
            boot_output = steps.boot_ios(conn, self.log)
            detected_model, detected_serial = steps.identify_switch(boot_output, self.log)
            final_model = detected_model or self.request.model
            final_serial = detected_serial or self.request.serial_number or "UNKNOWN"
            try:
                rename_log_file(self.log, final_model, final_serial, self._log_dir)
            except OSError as exc:
                self.log.error("Could not rename temporary log file: %s", exc)

            if detected_model:
                if detected_model == self.request.model:
                    self.log.info("Selected model matches the detected model: %s", detected_model)
                    self._on_model_match(detected_model)
                elif self._on_model_mismatch is not None:
                    if not self._on_model_mismatch(self.request.model, detected_model):
                        self.log.info("Recovery stopped because the user declined the detected model.")
                        return RecoveryResult(
                            success=False,
                            detected_model=detected_model,
                            detected_serial=detected_serial,
                            error="Recovery stopped: the selected and detected switch models do not match.",
                        )
                    selected_model = self.request.model
                    self.request.model = detected_model
                    self.log.warning(
                        "Continuing with detected model '%s' instead of selected model '%s'.",
                        detected_model,
                        selected_model,
                    )
                else:
                    self._warn_on_model_mismatch(detected_model)

            steps.confirm_user_exec_prompt(conn, self.log)
            steps.enter_privileged_mode(conn, self.log)
            steps.quiet_console_noise(conn, self.log)
            steps.restore_config_filename(conn, self.log)
            steps.load_saved_config(conn, self.log)
            steps.set_new_passwords(
                conn,
                self.log,
                self.request.enable_secret,
                self.request.username,
                self.request.user_password,
                self.request.hostname,
            )
            steps.save_config(conn, self.log)

            configuration_verified = steps.verify_saved_configuration(
                conn,
                self.log,
                self.request.hostname,
                self.request.username,
            )
            credential_verification = steps.verify_new_login(
                conn,
                self.log,
                self.request.username,
                self.request.user_password,
                self.request.enable_secret,
            )
            user_password_verified = credential_verification.user_password_verified
            enable_secret_verified = credential_verification.enable_secret_verified
            console_login_restored = credential_verification.console_login_restored
            login_ok = user_password_verified
            success = (
                configuration_verified
                and user_password_verified
                and enable_secret_verified
                and console_login_restored
            )
            verification_failures = []
            if not configuration_verified:
                verification_failures.append("saved hostname/user/secret configuration")
            if not user_password_verified:
                verification_failures.append("local username/password authentication")
            if not enable_secret_verified:
                verification_failures.append("enable-secret authentication")
            if not console_login_restored:
                verification_failures.append("restoration of the original console login setting")
            error = None
            if verification_failures:
                error = (
                    "Configuration was saved, but verification could not confirm: "
                    + ", ".join(verification_failures)
                    + "."
                )
                if not console_login_restored:
                    error += (
                        " The temporary console login setting was not saved to startup "
                        "configuration; power-cycle the switch to restore its saved "
                        "console-line setting."
                    )

            if success:
                try:
                    steps.reload_switch(conn, self.log)
                except (SerialTimeoutError, serial.SerialException) as exc:
                    message = (
                        "Password reset and verification succeeded, but the switch "
                        f"reload could not be confirmed: {exc}"
                    )
                    self.log.error(message)
                    return RecoveryResult(
                        success=False,
                        detected_model=detected_model,
                        detected_serial=detected_serial,
                        login_verified=login_ok,
                        configuration_verified=configuration_verified,
                        user_password_verified=user_password_verified,
                        enable_secret_verified=enable_secret_verified,
                        console_login_restored=console_login_restored,
                        error=message,
                    )

            self.log.info("Recovery workflow finished. Success=%s", success)
            return RecoveryResult(
                success=success,
                detected_model=detected_model,
                detected_serial=detected_serial,
                login_verified=login_ok,
                configuration_verified=configuration_verified,
                user_password_verified=user_password_verified,
                enable_secret_verified=enable_secret_verified,
                console_login_restored=console_login_restored,
                error=error,
            )

        except RecoveryError as exc:
            self.log.error("Recovery failed: %s", exc)
            return RecoveryResult(
                success=False,
                detected_model=detected_model,
                detected_serial=detected_serial,
                error=str(exc),
            )
        except SerialTimeoutError as exc:
            message = (
                f"Timed out waiting for a response from the switch on "
                f"{self.request.port}: {exc}. Check the console connection and "
                "confirm the switch is powered on."
            )
            self.log.error("Recovery failed: %s", message)
            return RecoveryResult(
                success=False,
                detected_model=detected_model,
                detected_serial=detected_serial,
                error=message,
            )
        except serial.SerialException as exc:
            message = (
                f"Serial communication failed on {self.request.port}: {exc}. "
                "Check that this is the console cable's port, the switch is powered, "
                "and no other application is using the port."
            )
            self.log.error("Recovery failed: %s", message)
            return RecoveryResult(
                success=False,
                detected_model=detected_model,
                detected_serial=detected_serial,
                error=message,
            )
        finally:
            if conn is not None:
                try:
                    conn.close()
                    self.log.info("Serial port closed.")
                except serial.SerialException as exc:
                    self.log.error("Failed to close serial port %s: %s", self.request.port, exc)

    def _warn_on_model_mismatch(self, detected_model: str) -> None:
        if detected_model and self.request.model and detected_model != self.request.model:
            self.log.warning(
                "Selected model '%s' does not match detected model '%s'.",
                self.request.model,
                detected_model,
            )
