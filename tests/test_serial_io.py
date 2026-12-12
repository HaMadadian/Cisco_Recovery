import pytest

import cisco_recovery.serial_io as serial_io
from cisco_recovery.serial_io import (
    SerialConnection,
    SerialTimeoutError,
    find_new_serial_port,
    get_available_serial_ports,
)


class FakePySerial:
    """Stands in for serial.Serial: returns scripted byte chunks from
    `read()`, records everything passed to `write()`."""

    def __init__(self, *args, **kwargs):
        self.is_open = True
        self.written = []
        self._chunks = kwargs.get("_chunks", [])
        self.in_waiting = 1

    def write(self, data: bytes) -> None:
        self.written.append(data)

    def read(self, size: int) -> bytes:
        if self._chunks:
            return self._chunks.pop(0)
        return b""

    def close(self) -> None:
        self.is_open = False


@pytest.fixture
def patch_serial(monkeypatch):
    """Patches serial.Serial used inside cisco_recovery.serial_io with a
    FakePySerial that yields the given byte chunks on read()."""

    def _patch(chunks):
        fake = FakePySerial(_chunks=list(chunks))

        def _factory(*args, **kwargs):
            return fake

        monkeypatch.setattr(serial_io.serial, "Serial", _factory)
        return fake

    return _patch


def test_open_sets_up_connection(patch_serial):
    patch_serial([])
    conn = SerialConnection(port="COM3")
    conn.open()
    assert conn._ser is not None


def test_send_line_appends_crlf(patch_serial):
    fake = patch_serial([])
    conn = SerialConnection(port="COM3")
    conn.open()
    conn.send_line("enable")
    assert fake.written[-1] == b"enable\r\n"


def test_send_raw_sends_exact_text(patch_serial):
    fake = patch_serial([])
    conn = SerialConnection(port="COM3")
    conn.open()
    conn.send_raw("y")
    assert fake.written[-1] == b"y"


def test_read_until_returns_when_pattern_matches(patch_serial):
    patch_serial([b"Switch", b">"])
    conn = SerialConnection(port="COM3", read_chunk_timeout=0.01)
    conn.open()
    result = conn.read_until(r"Switch>", timeout=2.0)
    assert "Switch>" in result


def test_read_until_times_out_without_match(patch_serial):
    patch_serial([b"nope "])
    conn = SerialConnection(port="COM3", read_chunk_timeout=0.01)
    conn.open()
    with pytest.raises(SerialTimeoutError):
        conn.read_until(r"NEVER_SEEN", timeout=0.2)


def test_on_data_callback_receives_both_directions(patch_serial):
    patch_serial([b"Switch>"])
    seen = []
    conn = SerialConnection(port="COM3", read_chunk_timeout=0.01, on_data=seen.append)
    conn.open()
    conn.send_line("enable")
    conn.read_until(r"Switch>", timeout=1.0)
    assert any("enable" in item for item in seen)
    assert any("Switch>" in item for item in seen)


def test_send_line_without_open_raises():
    conn = SerialConnection(port="COM3")
    with pytest.raises(RuntimeError):
        conn.send_line("enable")


def test_read_until_without_open_raises():
    conn = SerialConnection(port="COM3")
    with pytest.raises(RuntimeError):
        conn.read_until(r"x")


def test_close_closes_open_port(patch_serial):
    fake = patch_serial([])
    conn = SerialConnection(port="COM3")
    conn.open()
    conn.close()
    assert fake.is_open is False


def test_get_available_serial_ports(monkeypatch):
    class Port:
        def __init__(self, device):
            self.device = device

    monkeypatch.setattr(
        serial_io.list_ports,
        "comports",
        lambda: [Port("COM7"), Port("COM3")],
    )
    assert get_available_serial_ports() == ["COM3", "COM7"]


def test_find_new_serial_port(monkeypatch):
    monkeypatch.setattr(serial_io, "get_available_serial_ports", lambda: ["COM3", "COM7"])
    assert find_new_serial_port(["COM3"], timeout=0.1) == "COM7"
