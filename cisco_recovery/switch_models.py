"""Catalog of supported Cisco Catalyst 2960 / 2960-X / 2960-XR / 2960-CX
switch models.

The password-recovery procedure (ROMMON prompts, `flash_init`, file
names) is the same across this whole family, so `family` and `notes`
are informational only -- they are not currently branched on by the
recovery steps, but are kept here as the single place to extend if a
future model needs different handling (e.g. a different boot loader
prompt).
"""
from dataclasses import dataclass
from typing import Dict, List


@dataclass(frozen=True)
class SwitchModel:
    name: str
    family: str  # "2960", "2960-X", "2960-XR", "2960-CX"
    notes: str = ""


SUPPORTED_MODELS: Dict[str, SwitchModel] = {
    "WS-C2960-24TT-L": SwitchModel("WS-C2960-24TT-L", "2960"),
    "WS-C2960-48TT-L": SwitchModel("WS-C2960-48TT-L", "2960"),
    "WS-C2960-24PC-L": SwitchModel("WS-C2960-24PC-L", "2960", "PoE"),
    "WS-C2960X-24TS-L": SwitchModel("WS-C2960X-24TS-L", "2960-X"),
    "WS-C2960X-48TS-L": SwitchModel("WS-C2960X-48TS-L", "2960-X"),
    "WS-C2960X-24PS-L": SwitchModel("WS-C2960X-24PS-L", "2960-X", "PoE+"),
    "WS-C2960X-48LPS-L": SwitchModel("WS-C2960X-48LPS-L", "2960-X", "PoE+"),
    "WS-C2960X-48FPS-L": SwitchModel("WS-C2960X-48FPS-L", "2960-X", "PoE+ full power"),
    "WS-C2960XR-24TS-I": SwitchModel("WS-C2960XR-24TS-I", "2960-XR"),
    "WS-C2960XR-48FPS-I": SwitchModel("WS-C2960XR-48FPS-I", "2960-XR", "PoE+ full power"),
    "WS-C2960CX-8TC-L": SwitchModel("WS-C2960CX-8TC-L", "2960-CX", "compact"),
}


def model_names() -> List[str]:
    """Sorted model names, for populating the GUI dropdown."""
    return sorted(SUPPORTED_MODELS)


def is_supported(model_name: str) -> bool:
    return model_name in SUPPORTED_MODELS
