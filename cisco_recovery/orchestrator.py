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

from . import recovery_steps as steps
from .exceptions import RecoveryError
from .logger_setup import setup_logger
from .serial_io import SerialConnection

ProgressCallback = Callable[[str], None]
ConnectionFactory = Callable[[str], SerialConnection]
ModelMatchCallback = Callable[[str], None]
ModelMismatchCallback = Callable[[str, str], bool]


@dataclass
class RecoveryRequest:
    port: str
    model: str
    enable_secret: str
    username: str
    user_password: str
    hostname: str = "SW1"
    serial_number: str = ""
    log_dir: Path = field(default_factory=lambda: Path("logs"))


@dataclass
class RecoveryResult:
    success: bool
    detected_model: str = ""
    detected_serial: str = ""
    login_verified: bool = False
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
    ):
        self.request = request
        self._connection_factory = connection_factory or _default_connection_factory
        self._on_prompt = on_prompt or (lambda msg: None)
        self._on_model_match = on_model_match or (lambda model: None)
        self._on_model_mismatch = on_model_mismatch
        self.log: logging.Logger = setup_logger(
            model=request.model,
            serial_number=request.serial_number or "UNKNOWN",
            log_dir=request.log_dir,
            gui_callback=gui_log_callback,
        )

    def run(self) -> RecoveryResult:
        conn = self._connection_factory(self.request.port)
        detected_model = detected_serial = ""
        try:
            conn.open()
            self.log.info("Serial port %s opened.", self.request.port)

            self._on_prompt("Press and HOLD the Mode button, then power on the switch.")
            steps.wait_for_rommon_prompt(conn, self.log)
            self._on_prompt("Boot loader detected. RELEASE the Mode button now.")

            steps.initialize_flash(conn, self.log)
            listing = steps.list_flash(conn, self.log)
            steps.check_recovery_allowed(listing, self.log)

            steps.rename_config_to_backup(conn, self.log)
            boot_output = steps.boot_ios(conn, self.log)
            detected_model, detected_serial = steps.identify_switch(boot_output, self.log)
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

            login_ok = steps.verify_new_login(
                conn, self.log, self.request.username, self.request.user_password
            )

            self.log.info("Recovery workflow finished. Success=%s", login_ok)
            return RecoveryResult(
                success=login_ok,
                detected_model=detected_model,
                detected_serial=detected_serial,
                login_verified=login_ok,
            )

        except RecoveryError as exc:
            self.log.error("Recovery failed: %s", exc)
            return RecoveryResult(
                success=False,
                detected_model=detected_model,
                detected_serial=detected_serial,
                error=str(exc),
            )
        finally:
            conn.close()
            self.log.info("Serial port closed.")

    def _warn_on_model_mismatch(self, detected_model: str) -> None:
        if detected_model and self.request.model and detected_model != self.request.model:
            self.log.warning(
                "Selected model '%s' does not match detected model '%s'.",
                self.request.model,
                detected_model,
            )
