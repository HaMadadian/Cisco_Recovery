"""Exception hierarchy for the password-recovery workflow.

Each subclass represents exactly one way the procedure can fail, so the
orchestrator and the GUI can react to (and log) specific causes instead
of a single generic failure.
"""


class RecoveryError(Exception):
    """Base class for all password-recovery workflow errors."""


class BootPromptTimeout(RecoveryError):
    """The expected ROMMON/IOS prompt never appeared within the timeout."""


class PasswordRecoveryDisabled(RecoveryError):
    """The switch has 'no service password-recovery' set.

    In this state the boot loader will not let the startup-config be
    hidden and restored; the only way in is to let the switch wipe its
    own configuration, which is a destructive action this tool will not
    take automatically.
    """


class ConfigRestoreFailed(RecoveryError):
    """Restoring or saving the original configuration did not succeed."""


class VerificationFailed(RecoveryError):
    """The new credentials could not be confirmed to work."""
