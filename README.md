# Cisco Catalyst 2960 / 2960-X / 2960-XR Password Recovery Tool

A GUI tool that automates the console-based password-recovery
procedure for Cisco Catalyst 2960-family switches, leaving only the
one step that cannot be automated — physically holding the Mode
button — to the user, who is told exactly when to press and release it.

**Author:** Hamed Madadian  
**Email:** [eng.madadian@gmail.com](mailto:eng.madadian@gmail.com)

## What it does

1. Launch the Flet GUI. You can choose a currently available console port from
   the dropdown, or leave it blank to let the tool detect a newly appearing
   port during startup. Automatic detection requires the port to appear after
   you start recovery; if it is already listed, select it manually.
2. Pick the switch model, set the hostname, and enter the new credentials
   (editable defaults are provided).
3. Press **Start recovery**. If no port was selected, the GUI records the
   currently available ports and asks you to press and hold the Mode button,
   then power on the switch. It watches for a newly appearing port and tells
   you to release the Mode button as soon as the port is found. If you selected
   a port manually, the existing hold-and-power-on flow is used instead.
4. The tool waits for the `switch:` boot-loader prompt on the console. If
   serial communication is interrupted during power cycling, it attempts to
   reconnect while continuing to wait for the prompt.
5. After IOS boots, the tool compares the selected model with the PID reported
   by the switch. A match is shown in the GUI and recovery continues; a mismatch
   asks whether to continue with the detected model or stop.
6. The tool runs the whole sequence itself: `flash_init`, checks
   whether password recovery is disabled on the switch, hides the
   startup-config, boots IOS (continuing through boot messages, answering
   `no` to the setup dialog, and confirming the user EXEC prompt before
   sending `enable`), restores the config (accepting the default
   destination filename when prompted), sets the new
   hostname, `enable secret`, and local user, saves, and finally logs out and
   back in on the **same console session** to verify the local user password
   and enable secret. It also checks the requested hostname, user, and secret
   entries in running and startup configuration; if the running-config output
   omits the hostname, the active IOS prompt is used to confirm it. If the
   console does not request a username, the tool temporarily enables
   `login local` on the console line to test the user password, then restores
   the original console login setting. Incomplete configuration reads are
   retried once. A console `Press RETURN` prompt is answered up to three times while waiting for the
   login prompt. This temporary setting is not saved to startup configuration; if
   restoration fails, the log advises power-cycling to restore the saved line
   settings. It advances through ROMMON `-- MORE --` pagination by sending Enter.
   Once all configuration and credential checks pass, the tool confirms an IOS
   `reload` (declining any save prompt because the verified configuration is
   already saved), closes the serial connection, and reports success in the GUI.
7. Workflow events with local-time timestamps are shown live and written
   to the user's `Documents/Cisco Recovery` folder in a log file named
   `yyyymmdd-MODEL-SERIAL.log`. The GUI also shows the live serial-console
   transcript beside the workflow log; newly entered passwords are masked
   in the transcript.

## Why there's no "reload" button option

This hardware family has no physical reset/reload button — only the
power connector and the Mode button. `reload` is an IOS **command**,
which requires an already-authenticated session; that's exactly what
you don't have when locked out. The initial power cycle (unplug/replug,
or a relay-controlled smart plug) is still required to enter recovery
mode. After a successful password reset, the tool issues `reload`
automatically and closes the serial connection.

## Installation

```bash
uv sync
uv run cisco-recovery
```

Python 3.9+ is required. Dependencies and the `.venv` environment are managed
by uv.

## Model support

The model dropdown lists 11 Catalyst 2960/2960-X/2960-XR/2960-CX
models (`cisco_recovery/switch_models.py`). The recovery procedure
itself (ROMMON prompts, file names) is identical across the whole
family, so no per-model branching is needed for the steps — the
dropdown exists for logging/labeling and so the tool can warn you if
the switch's own boot output (which includes its real PID and serial
number) doesn't match what you selected. Add a new model by adding one
line to `SUPPORTED_MODELS`.

## Project layout

```
cisco_recovery/
    serial_io.py       # raw serial I/O: open/close/send/read_until — no Cisco knowledge
    patterns.py         # every regex the tool matches against console output
    switch_models.py    # the supported-model catalog for the GUI dropdown
    exceptions.py        # one exception class per failure mode
    logger_setup.py      # console + file + GUI-callback logger factory
    recovery_steps.py    # one function per procedure step (single responsibility)
    orchestrator.py      # RecoveryWorkflow: calls the steps in the right order
    gui.py                # Flet front end; thin, no recovery logic
tests/
    conftest.py          # FakeSerialConnection: scripted, hardware-free stand-in
    test_*.py            # one test file per module above
```

Each `recovery_steps.py` function does exactly one thing (one Cisco
command, one expected response) and raises a specific
`RecoveryError` subclass on failure. `orchestrator.py` is the only
place that knows the *order* of steps, so the sequence (and the
critical "restore before save" rule) lives in one readable place.

## Running the tests

```bash
uv sync --dev
uv run pytest
```

All of `serial_io.py`, `recovery_steps.py`, `orchestrator.py`,
`logger_setup.py`, `patterns.py`, and `switch_models.py` are covered
by tests that run without any real hardware — `serial_io` is tested
against a fake `serial.Serial`, and everything above it is tested
against `FakeSerialConnection`, a scripted stand-in defined in
`tests/conftest.py`. `gui.py` is intentionally excluded from the
coverage target (see `.coveragerc`): it's a thin Flet shell with no
logic of its own, and testing it meaningfully would need a virtual
display.

## Known limitations

- **`no service password-recovery`**: if the switch has this set, the
  boot loader will not let the config be hidden and restored. The tool
  detects this (`check_recovery_allowed`) and stops with a clear error
  rather than silently wiping the configuration — that's a destructive
  decision you should make deliberately, not something this tool does
  for you.
- **One port, one session at a time**: a USB/serial console port can
  only be opened by one program at a time, which is also why
  verification happens on the *same* console session (logout/login)
  rather than via a second SSH connection.
- **The clock**: these switches have no battery-backed clock, so if
  your workflow also needs SSH key generation afterwards, set the
  clock first (`clock set ...`) — this tool's scope is password
  recovery, not full post-recovery configuration.
