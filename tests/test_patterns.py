import re

from cisco_recovery import patterns


def test_rommon_prompt_matches():
    assert re.search(patterns.ROMMON_PROMPT, "switch:")
    assert re.search(patterns.ROMMON_PROMPT, "switch :  ")


def test_rommon_prompt_does_not_match_unrelated_text():
    assert not re.search(patterns.ROMMON_PROMPT, "Switch> ")


def test_setup_dialog_matches():
    text = "Would you like to enter the initial configuration dialog? [yes/no]: "
    assert re.search(patterns.SETUP_DIALOG, text)


def test_user_and_priv_exec_prompts():
    assert re.search(patterns.USER_EXEC_PROMPT, "SW1>")
    assert re.search(patterns.PRIV_EXEC_PROMPT, "SW1#")
    assert not re.search(patterns.PRIV_EXEC_PROMPT, "SW1>")


def test_config_prompt_matches():
    assert re.search(patterns.CONFIG_PROMPT, "SW1(config)#")
    assert re.search(
        patterns.CONFIG_PROMPT,
        "SW1(config)#\r\n%PNP-6-PNP_DISCOVERY_STOPPED: discovery stopped",
    )
    assert re.search(
        patterns.PRIV_EXEC_PROMPT,
        "SW1#\r\n%SYS-5-CONFIG_I: Configured from console",
    )
    assert not re.search(patterns.CONFIG_PROMPT, "prefixSW1(config)#trailing")


def test_username_and_password_prompts():
    assert re.search(patterns.USERNAME_PROMPT, "Username: ")
    assert re.search(patterns.PASSWORD_PROMPT, "Password: ")


def test_ok_result_matches():
    assert re.search(patterns.OK_RESULT, "Building configuration...\n[OK]")


def test_pid_and_serial_extraction():
    line = "Best UDI [PID:WS-C2960X-48LPS-L,VID:V02,SN:FCW1928A7W2] identified"
    pid = re.search(patterns.PID_LINE, line)
    serial = re.search(patterns.SERIAL_LINE, line)
    assert pid.group(1) == "WS-C2960X-48LPS-L"
    assert serial.group(1) == "FCW1928A7W2"


def test_recovery_disabled_variants():
    assert re.search(patterns.RECOVERY_DISABLED, "no service password-recovery", re.IGNORECASE)
    assert re.search(
        patterns.RECOVERY_DISABLED,
        "PASSWORD RECOVERY FUNCTIONALITY IS DISABLED",
        re.IGNORECASE,
    )


def test_file_not_found_matches():
    assert re.search(patterns.FILE_NOT_FOUND, "%Error renaming flash:config.text.old")
    assert re.search(patterns.FILE_NOT_FOUND, "No such file or directory")
