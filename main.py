"""Entry point: launches the Cisco 2960/2960-X password-recovery GUI."""
from cisco_recovery.gui import main as run_gui

import flet as ft


def main() -> None:
    ft.run(run_gui)


if __name__ == "__main__":
    main()
