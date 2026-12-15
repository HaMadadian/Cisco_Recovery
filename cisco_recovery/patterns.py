"""Regular expressions for the prompts and messages produced by the
Cisco Catalyst 2960 / 2960-X / 2960-XR boot loader (ROMMON) and IOS
during the password-recovery procedure.

Kept in one module so that if a given switch's firmware phrases a
message slightly differently, only this file needs to change.
"""

ROMMON_PROMPT = r"switch\s*:\s*$"
ROMMON_MORE = r"--\s*MORE\s*--"
BOOT_CONTINUE_PROMPT = (
    r"%CRYPTO-6-ISAKMP_ON_OFF:\s*ISAKMP is OFF"
    r"|%PNP-6-PNP_SUDI_UPDATE:.*identified"
)
SETUP_DIALOG = r"initial configuration dialog\?\s*\[yes/no\]:"
AUTOINSTALL_TERMINATE = r"terminate autoinstall\?\s*\[yes\]"
USER_EXEC_PROMPT = r"(?m:(?:^|\s)\S+>(?=[ \t]|\r?$))"
PRIV_EXEC_PROMPT = r"(?m:(?:^|\s)\S+#(?=[ \t]|\r?$))"
CONFIG_PROMPT = r"(?m:(?:^|\s)\S+\(config\)#(?=[ \t]|\r?$))"
CONFIG_LINE_PROMPT = r"(?m:(?:^|\s)\S+\(config-line\)#(?=[ \t]|\r?$))"
USERNAME_PROMPT = r"(?m:(?:^|\s)Username:(?=[ \t]|\r?$))"
PASSWORD_PROMPT = r"(?m:(?:^|\s)Password:(?=[ \t]|\r?$))"
RETURN_TO_START_PROMPT = r"Press RETURN to get started\.?"
OK_RESULT = r"\[OK\]"
RELOAD_SAVE_PROMPT = r"System configuration has been modified\.\s*Save\?\s*\[yes/no\]:"
RELOAD_CONFIRMATION = r"Proceed with reload\?\s*\[confirm\]"
DESTINATION_FILENAME_PROMPT = r"Destination filename \[[^\]]+\]\?"
PID_LINE = r"PID:([\w-]+)"
SERIAL_LINE = r"SN:(\w+)"
CONFIG_NOT_PRESENT = r"startup-config is not present"
RECOVERY_DISABLED = (
    r"password[- ]recovery.*disabled"
    r"|PASSWORD RECOVERY FUNCTIONALITY IS DISABLED"
    r"|no service password-recovery"
)
FILE_NOT_FOUND = r"No such file|%Error"
