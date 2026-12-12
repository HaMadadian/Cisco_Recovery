"""Shared pytest fixtures.

`FakeSerialConnection` implements the same interface as
`cisco_recovery.serial_io.SerialConnection` (open/close/send_line/
send_raw/read_until) but is driven by a scripted list of canned
responses instead of a real port. This lets every module that talks to
"the switch" be tested without any hardware or pyserial mocking.
"""
from __future__ import annotations

import re
from typing import List, Optional

import pytest

from cisco_recovery.serial_io import SerialTimeoutError


class FakeSerialConnection:
    """A scripted stand-in for SerialConnection.

    `responses` is a list of strings. Each call to `read_until` pops
    the next response off the front of the list and returns it if it
    matches the given pattern; if it doesn't match, SerialTimeoutError
    is raised (mimicking a real timeout). Every command sent and every
    response consumed is recorded in `sent` / `received` for assertions.
    """

    def __init__(self, responses: Optional[List[str]] = None):
        self.responses: List[str] = list(responses or [])
        self.sent: List[str] = []
        self.received: List[str] = []
        self.is_open = False

    def open(self) -> None:
        self.is_open = True

    def close(self) -> None:
        self.is_open = False

    def send_line(self, text: str) -> None:
        self.sent.append(text)

    def send_raw(self, text: str) -> None:
        self.sent.append(text)

    def read_until(self, pattern: str, timeout: float = 60.0) -> str:
        if not self.responses:
            raise SerialTimeoutError(f"No more scripted responses for pattern {pattern!r}")
        response = self.responses.pop(0)
        self.received.append(response)
        if not re.search(pattern, response):
            raise SerialTimeoutError(
                f"Scripted response {response!r} does not match pattern {pattern!r}"
            )
        return response


@pytest.fixture
def fake_conn():
    return FakeSerialConnection()


@pytest.fixture
def make_fake_conn():
    def _make(responses):
        return FakeSerialConnection(responses)

    return _make
