"""Flet GUI for the Cisco 2960-family password-recovery tool."""
from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Optional

import flet as ft

from .orchestrator import RecoveryRequest, RecoveryWorkflow
from .logger_setup import default_log_dir
from .serial_io import find_new_serial_port, get_available_serial_ports
from .switch_models import model_names

DEFAULT_ENABLE_SECRET = "1111"
DEFAULT_USERNAME = "admin"
DEFAULT_USER_PASSWORD = "1234"
DEFAULT_HOSTNAME = "SW1"
MODE_RELEASE_PROMPT_CLEAR_DELAY = 4.0


class RecoveryApp:
    def __init__(self, page: ft.Page) -> None:
        self.page = page
        self.initial_ports = get_available_serial_ports()
        self.start_button: Optional[ft.Button] = None
        self.detect_button: Optional[ft.Button] = None
        self.port_field: Optional[ft.TextField] = None
        self.port_dropdown: Optional[ft.Dropdown] = None
        self.model_dropdown: Optional[ft.Dropdown] = None
        self.serial_field: Optional[ft.TextField] = None
        self.hostname_field: Optional[ft.TextField] = None
        self.enable_field: Optional[ft.TextField] = None
        self.username_field: Optional[ft.TextField] = None
        self.password_field: Optional[ft.TextField] = None
        self.status_text: Optional[ft.Text] = None
        self.prompt_text: Optional[ft.Text] = None
        self.log_view: Optional[ft.ListView] = None
        self.console_view: Optional[ft.ListView] = None
        self.console_text: Optional[ft.Text] = None
        self._console_buffer = ""
        self._console_secrets: list[str] = []
        self._prompt_generation = 0
        self._prompt_clear_timer: Optional[threading.Timer] = None
        self.model_dialog: Optional[ft.AlertDialog] = None
        self._model_decision = threading.Event()
        self._model_continue = False

    def build(self) -> None:
        self.page.title = "Cisco Recovery"
        self.page.padding = 0
        self.page.theme_mode = ft.ThemeMode.LIGHT
        self.page.window.title = "Cisco Recovery"
        self.page.window.icon = str(
            Path(__file__).resolve().parent / "assets" / "cisco_recovery.ico"
        )
        self.page.window.width = 980
        self.page.window.height = 760
        self.page.window.resizable = True

        self.status_text = ft.Text(
            "Ready",
            color=ft.Colors.BLUE_GREY_700,
            size=13,
            weight=ft.FontWeight.W_600,
        )
        self.prompt_text = ft.Text(
            "",
            color=ft.Colors.RED_700,
            size=16,
            weight=ft.FontWeight.BOLD,
            text_align=ft.TextAlign.CENTER,
        )
        self.log_view = ft.ListView(
            expand=True,
            auto_scroll=True,
            spacing=4,
            padding=16,
        )
        self.console_text = ft.Text(
            "",
            size=12,
            font_family="Consolas",
            color=ft.Colors.GREEN_300,
            selectable=True,
        )
        self.console_view = ft.ListView(
            controls=[self.console_text],
            expand=True,
            auto_scroll=True,
            padding=12,
        )

        available_ports = get_available_serial_ports()
        self.port_dropdown = ft.Dropdown(
            label="Available console ports",
            value=None,
            options=[ft.DropdownOption(key=port, text=port) for port in available_ports],
            editable=True,
            expand=True,
            on_select=self._on_manual_port,
        )
        self.port_field = ft.TextField(
            label="Console port",
            value="",
            read_only=True,
            expand=True,
        )
        self.detect_button = ft.Button(
            content="Detect connected cable",
            icon=ft.Icons.USB,
            on_click=self._detect_port,
        )

        names = model_names()
        self.model_dropdown = ft.Dropdown(
            label="Switch model",
            value=names[0],
            options=[ft.DropdownOption(key=name, text=name) for name in names],
            expand=True,
        )
        self.serial_field = ft.TextField(
            label="Serial number (optional)",
            value="",
            expand=True,
        )
        self.hostname_field = ft.TextField(
            label="Switch hostname",
            value=DEFAULT_HOSTNAME,
            expand=True,
        )
        self.enable_field = ft.TextField(
            label="New enable secret",
            value=DEFAULT_ENABLE_SECRET,
            password=True,
            can_reveal_password=True,
            expand=True,
        )
        self.username_field = ft.TextField(
            label="New username",
            value=DEFAULT_USERNAME,
            expand=True,
        )
        self.password_field = ft.TextField(
            label="New user password",
            value=DEFAULT_USER_PASSWORD,
            password=True,
            can_reveal_password=True,
            expand=True,
        )

        self.start_button = ft.Button(
            content="Start recovery",
            icon=ft.Icons.PLAY_ARROW_ROUNDED,
            on_click=self._on_start,
            expand=True,
            bgcolor=ft.Colors.BLUE_600,
            color=ft.Colors.WHITE,
        )

        header = ft.Container(
            padding=ft.Padding.only(left=24, right=24, top=20, bottom=16),
            content=ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                controls=[
                    ft.Column(
                        spacing=2,
                        controls=[
                            ft.Text(
                                "Cisco Recovery",
                                size=28,
                                weight=ft.FontWeight.W_700,
                                color=ft.Colors.BLUE_GREY_900,
                            ),
                            ft.Text(
                                "2960 / 2960-X / 2960-XR",
                                size=13,
                                color=ft.Colors.BLUE_GREY_500,
                            ),
                        ],
                    ),
                    ft.Container(
                        bgcolor=ft.Colors.BLUE_50,
                        border_radius=20,
                        padding=ft.Padding.symmetric(horizontal=14, vertical=8),
                        content=self.status_text,
                    ),
                ],
            ),
        )

        connection_card = ft.Container(
            bgcolor=ft.Colors.WHITE,
            border_radius=18,
            border=ft.Border.all(1, ft.Colors.BLUE_GREY_50),
            padding=20,
            content=ft.Column(
                spacing=12,
                controls=[
                    ft.Text("Console connection", size=17, weight=ft.FontWeight.W_700),
                    ft.Text(
                        "Launch this app before plugging in the console cable. "
                        "The tool will detect the newly added serial port.",
                        size=12,
                        color=ft.Colors.BLUE_GREY_600,
                    ),
                    ft.Row(
                        controls=[self.port_field, self.detect_button],
                        vertical_alignment=ft.CrossAxisAlignment.END,
                    ),
                    ft.Row(
                        controls=[self.port_dropdown],
                        vertical_alignment=ft.CrossAxisAlignment.END,
                    ),
                ],
            ),
        )

        settings_card = ft.Container(
            bgcolor=ft.Colors.WHITE,
            border_radius=18,
            border=ft.Border.all(1, ft.Colors.BLUE_GREY_50),
            padding=20,
            content=ft.Column(
                spacing=12,
                controls=[
                    ft.Text("Recovery settings", size=17, weight=ft.FontWeight.W_700),
                    ft.Row(controls=[self.model_dropdown, self.serial_field]),
                    ft.Row(controls=[self.hostname_field, self.username_field]),
                    ft.Row(controls=[self.enable_field, self.password_field]),
                    self.start_button,
                ],
            ),
        )

        main = ft.Column(
            spacing=12,
            expand=True,
            controls=[
                ft.Row(
                    controls=[
                        ft.Container(connection_card, expand=True),
                        ft.Container(settings_card, expand=True),
                    ],
                ),
                ft.Column(
                    expand=True,
                    spacing=8,
                    controls=[
                        ft.Container(
                            bgcolor=ft.Colors.WHITE,
                            border_radius=14,
                            padding=12,
                            content=self.prompt_text,
                        ),
                        ft.Row(
                            expand=True,
                            spacing=12,
                            controls=[
                                ft.Container(
                                    bgcolor=ft.Colors.WHITE,
                                    border_radius=18,
                                    border=ft.Border.all(1, ft.Colors.BLUE_GREY_50),
                                    expand=True,
                                    content=ft.Column(
                                        expand=True,
                                        spacing=0,
                                        controls=[
                                            ft.Container(
                                                padding=ft.Padding.symmetric(
                                                    horizontal=16, vertical=12
                                                ),
                                                content=ft.Text(
                                                    "Workflow log",
                                                    size=15,
                                                    weight=ft.FontWeight.W_700,
                                                ),
                                            ),
                                            ft.Divider(
                                                height=1,
                                                color=ft.Colors.BLUE_GREY_50,
                                            ),
                                            self.log_view,
                                        ],
                                    ),
                                ),
                                ft.Container(
                                    bgcolor=ft.Colors.BLUE_GREY_900,
                                    border_radius=18,
                                    expand=True,
                                    content=ft.Column(
                                        expand=True,
                                        spacing=0,
                                        controls=[
                                            ft.Container(
                                                padding=ft.Padding.symmetric(
                                                    horizontal=16, vertical=12
                                                ),
                                                content=ft.Text(
                                                    "Live serial console",
                                                    size=15,
                                                    weight=ft.FontWeight.W_700,
                                                    color=ft.Colors.WHITE,
                                                ),
                                            ),
                                            ft.Divider(
                                                height=1,
                                                color=ft.Colors.BLUE_GREY_700,
                                            ),
                                            self.console_view,
                                        ],
                                    ),
                                ),
                            ],
                        ),
                    ],
                ),
            ],
        )

        self.page.add(
            ft.Container(
                expand=True,
                bgcolor=ft.Colors.BLUE_GREY_50,
                content=ft.Column(
                    expand=True,
                    spacing=0,
                    controls=[
                        header,
                        ft.Container(
                            expand=True,
                            padding=ft.Padding.only(left=24, right=24, bottom=24),
                            content=main,
                        ),
                    ],
                ),
            )
        )
        self.page.update()

    def _on_manual_port(self, event) -> None:
        if self.port_field is not None:
            self.port_field.value = event.control.value or ""
            self.page.update()

    def _detect_port(self, event) -> None:
        if self.detect_button is not None:
            self.detect_button.disabled = True
            self.detect_button.content = "Waiting for cable..."
        self._set_status("Connect the console cable now")
        self.page.update()

        thread = threading.Thread(target=self._detect_port_thread, daemon=True)
        thread.start()

    def _detect_port_thread(self) -> None:
        port = find_new_serial_port(self.initial_ports, timeout=60.0)
        self.page.run_thread(self._finish_port_detection, port)

    def _finish_port_detection(self, port: Optional[str]) -> None:
        if self.detect_button is not None:
            self.detect_button.disabled = False
            self.detect_button.content = "Detect connected cable"
        if port:
            if self.port_field is not None:
                self.port_field.value = port
            if self.port_dropdown is not None:
                ports = get_available_serial_ports()
                self.port_dropdown.options = [
                    ft.DropdownOption(key=item, text=item) for item in ports
                ]
                self.port_dropdown.value = port
            self._append_log(f"Detected new console port: {port}")
            self._set_status(f"Console cable detected: {port}")
        else:
            self._append_log("No new port detected within 60 seconds.")
            self._set_status("No new port detected")
            self._refresh_manual_ports()
        self.page.update()

    def _refresh_manual_ports(self) -> None:
        if self.port_dropdown is None:
            return
        ports = get_available_serial_ports()
        self.port_dropdown.options = [
            ft.DropdownOption(key=port, text=port) for port in ports
        ]
        if ports and not self.port_dropdown.value:
            self.port_dropdown.value = ports[0]
            if self.port_field is not None:
                self.port_field.value = ports[0]

    def _set_status(self, text: str) -> None:
        if self.status_text is not None:
            self.status_text.value = text
            self.status_text.update()

    def _append_log(self, line: str) -> None:
        if self.log_view is not None:
            self.log_view.controls.append(
                ft.Text(line, size=12, selectable=True, color=ft.Colors.BLUE_GREY_800)
            )
            if len(self.log_view.controls) > 1000:
                self.log_view.controls.pop(0)
            self.log_view.update()

    def _append_console(self, data: str) -> None:
        if self.console_text is None:
            return

        data = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", data)
        data = data.replace("\r\n", "\n").replace("\r", "\n")
        if data.startswith(">>> "):
            command = data[4:]
            if self._console_buffer and not self._console_buffer.endswith("\n"):
                self._console_buffer += "\n"
            self._console_buffer += f">>> {command}"
            if not self._console_buffer.endswith("\n"):
                self._console_buffer += "\n"
        else:
            self._console_buffer += data

        visible_text = self._console_buffer
        for secret in sorted(self._console_secrets, key=len, reverse=True):
            if secret:
                visible_text = visible_text.replace(secret, "[redacted]")
        self.console_text.value = visible_text
        self.console_text.update()

    def _set_prompt(self, text: str) -> None:
        self._prompt_generation += 1
        generation = self._prompt_generation
        if self._prompt_clear_timer is not None:
            self._prompt_clear_timer.cancel()
            self._prompt_clear_timer = None

        if self.prompt_text is not None:
            self.prompt_text.value = text
            self.prompt_text.color = (
                ft.Colors.GREEN_700
                if text.startswith("Password reset successful")
                else ft.Colors.RED_700
            )
            self.prompt_text.update()
        if "RELEASE the Mode button" in text:
            self._prompt_clear_timer = threading.Timer(
                MODE_RELEASE_PROMPT_CLEAR_DELAY,
                lambda: self.page.run_thread(
                    self._clear_prompt_if_current,
                    generation,
                ),
            )
            self._prompt_clear_timer.daemon = True
            self._prompt_clear_timer.start()

    def _clear_prompt_if_current(self, generation: int) -> None:
        if generation != self._prompt_generation:
            return
        self._prompt_clear_timer = None
        if self.prompt_text is not None:
            self.prompt_text.value = ""
            self.prompt_text.update()

    def _on_start(self, event) -> None:
        if not self._validate_fields():
            return
        if self.start_button is not None:
            self.start_button.disabled = True
        if self.log_view is not None:
            self.log_view.controls.clear()
        self._console_buffer = ""
        if self.console_text is not None:
            self.console_text.value = ""
        self._set_status("Running...")
        self._set_prompt("")
        self.page.update()

        request = RecoveryRequest(
            port=(self.port_field.value if self.port_field else "").strip(),
            model=(self.model_dropdown.value if self.model_dropdown else "").strip(),
            serial_number=(self.serial_field.value if self.serial_field else "").strip(),
            hostname=(self.hostname_field.value if self.hostname_field else "SW1").strip(),
            enable_secret=(self.enable_field.value if self.enable_field else "").strip(),
            username=(self.username_field.value if self.username_field else "").strip(),
            user_password=(self.password_field.value if self.password_field else ""),
            log_dir=default_log_dir(),
        )
        self._console_secrets = [request.enable_secret, request.user_password]

        thread = threading.Thread(
            target=self._run_workflow,
            args=(request,),
            daemon=True,
        )
        thread.start()

    def _validate_fields(self) -> bool:
        port = (self.port_field.value if self.port_field else "").strip()
        hostname = (self.hostname_field.value if self.hostname_field else "").strip()
        username = (self.username_field.value if self.username_field else "").strip()
        enable_secret = (self.enable_field.value if self.enable_field else "")
        user_password = (self.password_field.value if self.password_field else "")

        if not port:
            self._show_error("Console port required", "Connect the cable or choose a serial port.")
            return False
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", hostname):
            self._show_error(
                "Invalid hostname",
                "Use letters, numbers, dots, and hyphens; do not include spaces.",
            )
            return False
        if not username or not enable_secret or not user_password:
            self._show_error(
                "Missing credentials",
                "Hostname, enable secret, username, and user password are required.",
            )
            return False
        return True

    def _show_error(self, title: str, message: str) -> None:
        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text(title),
            content=ft.Text(message),
            actions=[ft.TextButton(content="OK", on_click=lambda event: self._close_dialog(dialog))],
        )
        self.page.show_dialog(dialog)

    def _close_dialog(self, dialog: ft.AlertDialog) -> None:
        dialog.open = False
        self.page.update()

    def _run_workflow(self, request: RecoveryRequest) -> None:
        workflow = RecoveryWorkflow(
            request,
            on_prompt=lambda message: self.page.run_thread(self._set_prompt, message),
            gui_log_callback=lambda line: self.page.run_thread(self._append_log, line),
            on_model_match=lambda model: self.page.run_thread(
                self._confirm_model_match,
                model,
            ),
            on_model_mismatch=self._confirm_model_mismatch,
            serial_data_callback=lambda data: self.page.run_thread(
                self._append_console,
                data,
            ),
        )
        result = workflow.run()
        self.page.run_thread(self._finish_workflow, result)

    def _confirm_model_match(self, model: str) -> None:
        self._append_log(f"Model check passed: selected model matches detected model '{model}'.")
        self._set_status("Model verified - recovery continuing")
        self.page.update()

    def _confirm_model_mismatch(self, selected_model: str, detected_model: str) -> bool:
        self._model_continue = False
        self._model_decision.clear()
        self.page.run_thread(
            self._show_model_mismatch_dialog,
            selected_model,
            detected_model,
        )
        self._model_decision.wait()
        return self._model_continue

    def _show_model_mismatch_dialog(
        self,
        selected_model: str,
        detected_model: str,
    ) -> None:
        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Switch model mismatch"),
            content=ft.Text(
                f"The selected model is {selected_model}, but the switch reported "
                f"{detected_model}. Continue using the detected model?"
            ),
            actions=[
                ft.TextButton(
                    content="Stop",
                    on_click=lambda event: self._answer_model_mismatch(dialog, False),
                ),
                ft.TextButton(
                    content="Use detected model",
                    on_click=lambda event: self._answer_model_mismatch(dialog, True),
                ),
            ],
        )
        self.model_dialog = dialog
        self.page.show_dialog(dialog)

    def _answer_model_mismatch(self, dialog: ft.AlertDialog, continue_recovery: bool) -> None:
        dialog.open = False
        self._model_continue = continue_recovery
        self._model_decision.set()
        if continue_recovery:
            self._append_log("Continuing with the switch model reported by the device.")
            self._set_status("Using detected model")
        else:
            self._append_log("Recovery stopped because the model mismatch was declined.")
            self._set_status("Stopped - model mismatch")
        self.page.update()

    def _finish_workflow(self, result) -> None:
        if self.start_button is not None:
            self.start_button.disabled = False
            self.start_button.content = "Start recovery"
        if result.success:
            self._set_status("Password reset successful and verified")
            self._set_prompt(
                "Password reset successful and verified: the saved configuration, "
                "local username/password, and enable secret were all checked."
            )
        else:
            status = (
                "Recovery stopped"
                if (result.error or "").startswith("Recovery stopped:")
                else "Recovery failed"
            )
            self._set_status(status)
            self._set_prompt("")
            self._append_log(f"FAILED: {result.error or 'login verification did not succeed.'}")
        self.page.update()


def main(page: ft.Page) -> None:
    app = RecoveryApp(page)
    app.build()


if __name__ == "__main__":
    ft.run(main)
