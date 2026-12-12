"""Thin wrapper around pyserial for line-oriented, pattern-matching I/O
with the switch's console port.

This module does exactly one thing: move bytes in and out of the
serial port and recognize when an expected pattern has arrived. It
knows nothing about Cisco commands -- that belongs in
`recovery_steps.py`.
"""
from __future__ import annotations

import re
import time
from typing import Callable, Optional
from typing import List

import serial
from serial.tools import list_ports


class SerialTimeoutError(Exception):
    """Raised when an expected pattern is not seen within the timeout."""


def get_available_serial_ports() -> List[str]:
    """Return the device names of all currently available serial ports."""
    return sorted(port.device for port in list_ports.comports())


def find_new_serial_port(
    existing_ports: List[str],
    timeout: float = 60.0,
    poll_interval: float = 0.25,
) -> Optional[str]:
    """Wait for a serial port not present in existing_ports to appear."""
    existing = set(existing_ports)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        available = set(get_available_serial_ports())
        new_ports = sorted(available - existing)
        if new_ports:
            return new_ports[-1]
        time.sleep(poll_interval)
    return None


class SerialConnection:
    """A single open console connection to a switch."""

    def __init__(
        self,
        port: str,
        baudrate: int = 9600,
        read_chunk_timeout: float = 1.0,
        on_data: Optional[Callable[[str], None]] = None,
    ):
        self.port = port
        self.baudrate = baudrate
        self.read_chunk_timeout = read_chunk_timeout
        self.on_data = on_data
        self._ser: Optional[serial.Serial] = None

    def open(self) -> None:
        """Open the serial port with the settings Cisco console ports use:
        8 data bits, no parity, 1 stop bit, no flow control."""
        self._ser = serial.Serial(
            port=self.port,
            baudrate=self.baudrate,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            xonxoff=False,
            rtscts=False,
            dsrdtr=False,
            timeout=self.read_chunk_timeout,
        )

    def close(self) -> None:
        if self._ser and self._ser.is_open:
            self._ser.close()

    def send_line(self, text: str) -> None:
        """Send `text` followed by CRLF, as a command."""
        self._write(text + "\r\n")

    def send_raw(self, text: str) -> None:
        """Send exactly `text`, with no line ending added."""
        self._write(text)

    def _write(self, text: str) -> None:
        if not self._ser:
            raise RuntimeError("Serial port is not open")
        self._ser.write(text.encode("utf-8"))
        if self.on_data:
            self.on_data(f">>> {text!r}")

    def read_until(self, pattern: str, timeout: float = 60.0) -> str:
        """Read from the serial port until `pattern` (a regex) matches
        the accumulated text, or raise SerialTimeoutError after
        `timeout` seconds. Returns everything read during the wait."""
        if not self._ser:
            raise RuntimeError("Serial port is not open")
        compiled = re.compile(pattern)
        deadline = time.monotonic() + timeout
        collected = ""
        while time.monotonic() < deadline:
            waiting = self._ser.in_waiting or 1
            chunk = self._ser.read(waiting)
            if chunk:
                text = chunk.decode("utf-8", errors="replace")
                collected += text
                if self.on_data:
                    self.on_data(text)
                if compiled.search(collected):
                    return collected
            else:
                time.sleep(0.05)
        raise SerialTimeoutError(
            f"Timed out after {timeout}s waiting for pattern: {pattern!r}"
        )
