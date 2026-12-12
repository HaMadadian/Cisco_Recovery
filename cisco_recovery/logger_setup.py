"""Builds a logger that writes timestamped (local time) lines to the
console, to a log file named ``yyyymmdd-MODEL-SERIAL.log``, and
optionally forwards each formatted line to a GUI callback so it can be
shown live.
"""
from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

LOG_FORMAT = "%(asctime)s [%(levelname)s] %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def default_log_dir() -> Path:
    """Return the user's Documents folder for Cisco Recovery logs."""
    return Path.home() / "Documents" / "Cisco Recovery"


class GuiLogHandler(logging.Handler):
    """Forwards each formatted log line to a GUI callback."""

    def __init__(self, callback: Callable[[str], None]):
        super().__init__()
        self._callback = callback

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._callback(self.format(record))
        except Exception:  # pragma: no cover - GUI must never crash logging
            self.handleError(record)


def _sanitize(value: str) -> str:
    return (value or "").strip().replace("/", "-").replace(" ", "_")


def build_log_filename(model: str, serial_number: str, when: Optional[datetime] = None) -> str:
    when = when or datetime.now()
    safe_model = _sanitize(model) or "UNKNOWN_MODEL"
    safe_serial = _sanitize(serial_number) or "UNKNOWN_SERIAL"
    return f"{when.strftime('%Y%m%d')}-{safe_model}-{safe_serial}.log"


def rename_log_file(
    logger: logging.Logger,
    model: str,
    serial_number: str,
    log_dir: Path,
) -> Path:
    """Move the active log to its final model/serial-based filename."""
    destination = Path(log_dir) / build_log_filename(model, serial_number)
    file_handler = next(
        (handler for handler in logger.handlers if isinstance(handler, logging.FileHandler)),
        None,
    )
    if file_handler is None:
        raise RuntimeError("Logger has no file handler to rename")

    source = Path(file_handler.baseFilename)
    if source.resolve() == destination.resolve():
        return destination

    file_handler.flush()
    contents = source.read_text(encoding="utf-8") if source.exists() else ""
    new_handler = logging.FileHandler(destination, encoding="utf-8")
    new_handler.setFormatter(file_handler.formatter)
    try:
        new_handler.stream.write(contents)
        new_handler.flush()
    except (OSError, UnicodeError):
        new_handler.close()
        raise

    logger.addHandler(new_handler)
    logger.removeHandler(file_handler)
    file_handler.close()

    if source.exists():
        try:
            source.unlink()
        except OSError as exc:
            logger.warning("Could not remove temporary log file %s: %s", source, exc)

    logger.info("Log file: %s", destination)
    return destination


def setup_logger(
    model: str,
    serial_number: str,
    log_dir: Path,
    gui_callback: Optional[Callable[[str], None]] = None,
    logger_name: str = "cisco_recovery",
) -> logging.Logger:
    """Create (or reconfigure) the named logger with file, console, and
    optional GUI handlers. Safe to call more than once per process --
    old handlers are removed first so lines are never duplicated."""
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    filepath = log_dir / build_log_filename(model, serial_number)

    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.DEBUG)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)

    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)

    file_handler = logging.FileHandler(filepath, encoding="utf-8")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    if gui_callback is not None:
        gui_handler = GuiLogHandler(gui_callback)
        gui_handler.setFormatter(formatter)
        logger.addHandler(gui_handler)

    logger.propagate = False
    logger.info("Log file: %s", filepath)
    return logger
