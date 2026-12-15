from types import SimpleNamespace

import cisco_recovery.gui as gui
from cisco_recovery.gui import RecoveryApp


class TextSink:
    value = ""

    def update(self):
        pass


def test_console_transcript_shows_serial_data_and_redacts_secrets():
    app = RecoveryApp.__new__(RecoveryApp)
    app.console_text = TextSink()
    app._console_buffer = ""
    app._console_secrets = ["enable-secret", "user-password"]

    app._append_console(">>> enable secret enable-secret\r\n")
    app._append_console("SW1#")
    app._append_console(">>> username admin secret user-password\r\n")

    assert ">>> enable secret [redacted]" in app.console_text.value
    assert "SW1#" in app.console_text.value
    assert ">>> username admin secret [redacted]" in app.console_text.value
    assert "enable-secret" not in app.console_text.value
    assert "user-password" not in app.console_text.value


def test_release_mode_prompt_clears_after_short_delay(monkeypatch):
    class FakeTimer:
        instances = []

        def __init__(self, interval, function):
            self.interval = interval
            self.function = function
            self.daemon = False
            self.cancelled = False
            self.instances.append(self)

        def start(self):
            pass

        def cancel(self):
            self.cancelled = True

    app = RecoveryApp.__new__(RecoveryApp)
    app.prompt_text = TextSink()
    app.page = SimpleNamespace(run_thread=lambda function, *args: function(*args))
    app._prompt_generation = 0
    app._prompt_clear_timer = None
    monkeypatch.setattr(gui.threading, "Timer", FakeTimer)

    app._set_prompt("Boot loader detected. RELEASE the Mode button now.")

    timer = FakeTimer.instances[-1]
    assert app.prompt_text.value == "Boot loader detected. RELEASE the Mode button now."
    assert timer.interval == gui.MODE_RELEASE_PROMPT_CLEAR_DELAY
    timer.function()
    assert app.prompt_text.value == ""


def test_success_prompt_is_explicit_and_not_cleared_by_old_timer(monkeypatch):
    class FakeTimer:
        instances = []

        def __init__(self, interval, function):
            self.interval = interval
            self.function = function
            self.daemon = False
            self.cancelled = False
            self.instances.append(self)

        def start(self):
            pass

        def cancel(self):
            self.cancelled = True

    app = RecoveryApp.__new__(RecoveryApp)
    app.prompt_text = TextSink()
    app.status_text = TextSink()
    app.start_button = SimpleNamespace(disabled=True, content="Working...")
    app.page = SimpleNamespace(run_thread=lambda function, *args: function(*args), update=lambda: None)
    app._prompt_generation = 0
    app._prompt_clear_timer = None
    monkeypatch.setattr(gui.threading, "Timer", FakeTimer)

    app._set_prompt("Boot loader detected. RELEASE the Mode button now.")
    timer = FakeTimer.instances[-1]
    app._finish_workflow(SimpleNamespace(success=True))
    timer.function()

    assert timer.cancelled is True
    assert app.status_text.value == (
        "Password reset successful and verified; switch reloading"
    )
    assert app.prompt_text.color == gui.ft.Colors.GREEN_700
    assert "switch is reloading" in app.prompt_text.value
    assert "serial connection has been closed" in app.prompt_text.value
    assert app.start_button.disabled is False


def test_start_builds_request_before_setting_console_secrets(monkeypatch):
    class FakeThread:
        def __init__(self, target, args, daemon):
            self.args = args
            self.started = False

        def start(self):
            self.started = True

    app = RecoveryApp.__new__(RecoveryApp)
    app._validate_fields = lambda: True
    app.start_button = SimpleNamespace(disabled=False)
    app.log_view = SimpleNamespace(controls=[])
    app.console_text = TextSink()
    app._console_buffer = ""
    app._console_secrets = []
    app.page = SimpleNamespace(update=lambda: None)
    app._set_status = lambda text: None
    app._set_prompt = lambda text: None
    app.port_field = SimpleNamespace(value="COM3")
    app.model_dropdown = SimpleNamespace(value="WS-C2960X-48LPS-L")
    app.serial_field = SimpleNamespace(value="SERIAL")
    app.hostname_field = SimpleNamespace(value="SW1")
    app.enable_field = SimpleNamespace(value="enable-secret")
    app.username_field = SimpleNamespace(value="admin")
    app.password_field = SimpleNamespace(value="user-password")

    monkeypatch.setattr(gui.threading, "Thread", FakeThread)

    app._on_start(None)

    assert app._console_secrets == ["enable-secret", "user-password"]


def test_start_allows_no_selected_port_for_automatic_detection(monkeypatch):
    class FakeThread:
        instances = []

        def __init__(self, target, args, daemon):
            self.args = args
            self.instances.append(self)

        def start(self):
            pass

    app = RecoveryApp.__new__(RecoveryApp)
    app._validate_fields = lambda: True
    app.start_button = SimpleNamespace(disabled=False)
    app.log_view = SimpleNamespace(controls=[])
    app.console_text = TextSink()
    app._console_buffer = ""
    app._console_secrets = []
    app.page = SimpleNamespace(update=lambda: None)
    app._set_status = lambda text: None
    app._set_prompt = lambda text: None
    app.port_field = SimpleNamespace(value="")
    app.port_dropdown = SimpleNamespace(value=None)
    app.model_dropdown = SimpleNamespace(value="WS-C2960X-48LPS-L")
    app.serial_field = SimpleNamespace(value="")
    app.hostname_field = SimpleNamespace(value="SW1")
    app.enable_field = SimpleNamespace(value="enable-secret")
    app.username_field = SimpleNamespace(value="admin")
    app.password_field = SimpleNamespace(value="user-password")

    monkeypatch.setattr(gui.threading, "Thread", FakeThread)

    app._on_start(None)

    assert FakeThread.instances[-1].args[0].port == ""


def test_validate_fields_allows_automatic_port_detection():
    app = RecoveryApp.__new__(RecoveryApp)
    app.port_field = SimpleNamespace(value="")
    app.hostname_field = SimpleNamespace(value="SW1")
    app.username_field = SimpleNamespace(value="admin")
    app.enable_field = SimpleNamespace(value="enable-secret")
    app.password_field = SimpleNamespace(value="user-password")

    assert app._validate_fields() is True


def test_refresh_manual_ports_keeps_blank_selection(monkeypatch):
    app = RecoveryApp.__new__(RecoveryApp)
    app.port_dropdown = SimpleNamespace(value=None, options=[])
    app.port_field = SimpleNamespace(value="")
    monkeypatch.setattr(gui, "get_available_serial_ports", lambda: ["COM3", "COM7"])

    app._refresh_manual_ports()

    assert [option.key for option in app.port_dropdown.options] == ["COM3", "COM7"]
    assert app.port_dropdown.value is None
    assert app.port_field.value == ""


def test_set_detected_port_updates_port_fields():
    app = RecoveryApp.__new__(RecoveryApp)
    app.port_field = TextSink()
    app.port_dropdown = SimpleNamespace(
        value=None,
        options=[gui.ft.DropdownOption(key="COM1", text="COM1")],
    )
    app.page = SimpleNamespace(update=lambda: None)

    app._set_detected_port("COM3")

    assert app.port_field.value == "COM3"
    assert app.port_dropdown.value == "COM3"
    assert [option.key for option in app.port_dropdown.options] == ["COM1", "COM3"]
