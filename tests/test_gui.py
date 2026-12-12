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
