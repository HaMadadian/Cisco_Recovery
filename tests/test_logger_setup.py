import logging
from datetime import datetime
from pathlib import Path

from cisco_recovery.logger_setup import (
    build_log_filename,
    default_log_dir,
    rename_log_file,
    setup_logger,
)


def test_build_log_filename_format():
    when = datetime(2026, 12, 16, 13, 30, 0)
    name = build_log_filename("WS-C2960X-48LPS-L", "FCW1928A7W2", when=when)
    assert name == "20261216-WS-C2960X-48LPS-L-FCW1928A7W2.log"


def test_build_log_filename_handles_missing_values():
    when = datetime(2026, 1, 1)
    name = build_log_filename("", "", when=when)
    assert name == "20260101-UNKNOWN_MODEL-UNKNOWN_SERIAL.log"


def test_build_log_filename_sanitizes_spaces_and_slashes():
    when = datetime(2026, 1, 1)
    name = build_log_filename("My Model", "SN/123", when=when)
    assert "My_Model" in name
    assert "SN-123" in name


def test_setup_logger_creates_file_and_logs_to_it(tmp_path: Path):
    logger = setup_logger(
        model="WS-C2960X-48LPS-L",
        serial_number="FCW1928A7W2",
        log_dir=tmp_path,
    )
    logger.info("hello from test")

    log_files = list(tmp_path.glob("*.log"))
    assert len(log_files) == 1
    content = log_files[0].read_text(encoding="utf-8")
    assert "hello from test" in content
    assert "[INFO]" in content


def test_setup_logger_forwards_lines_to_gui_callback(tmp_path: Path):
    captured = []
    logger = setup_logger(
        model="WS-C2960X-48LPS-L",
        serial_number="FCW1928A7W2",
        log_dir=tmp_path,
        gui_callback=captured.append,
    )
    logger.warning("a gui-visible line")

    assert any("a gui-visible line" in line for line in captured)


def test_setup_logger_does_not_duplicate_handlers_on_second_call(tmp_path: Path):
    logger1 = setup_logger(model="M", serial_number="S", log_dir=tmp_path)
    handler_count_1 = len(logger1.handlers)
    logger2 = setup_logger(model="M", serial_number="S", log_dir=tmp_path)
    assert logger1 is logger2
    assert len(logger2.handlers) == handler_count_1


def test_default_log_dir_uses_documents_and_is_created(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    log_dir = default_log_dir()

    setup_logger(model="M", serial_number="S", log_dir=log_dir)

    assert log_dir == tmp_path / "Documents" / "Cisco Recovery"
    assert log_dir.is_dir()


def test_rename_log_file_appends_without_overwriting_existing_log(tmp_path: Path):
    logger = setup_logger(model="temp", serial_number="run-1", log_dir=tmp_path)
    logger.info("early workflow entry")
    temporary_path = next(tmp_path.glob("*.log"))
    final_path = tmp_path / build_log_filename("MODEL", "SERIAL")
    final_path.write_text("previous run\n", encoding="utf-8")

    renamed_path = rename_log_file(logger, "MODEL", "SERIAL", tmp_path)
    logger.info("later workflow entry")

    content = final_path.read_text(encoding="utf-8")
    assert renamed_path == final_path
    assert "previous run" in content
    assert "early workflow entry" in content
    assert "later workflow entry" in content
    assert not temporary_path.exists()
