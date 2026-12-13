"""Canonical group keys; syntax alone never proves enrollment."""

import re
from dataclasses import dataclass
from unicodedata import category, normalize

from studgroup_api.domain.registration import RegistrationCode, RegistrationError

INSTITUTION_PATTERN = r"[a-z0-9][a-z0-9_-]{0,31}"
ALPHANUMERIC = r"A-ZА-ЯЁ0-9"
GROUP_PATTERN = rf"[{ALPHANUMERIC}]+(?:[ .\-/][{ALPHANUMERIC}]+)*"
RAW_ALLOWED = re.compile(r"[A-Za-zА-Яа-яЁё0-9.\-/]")


def valid_institution_id(value: str) -> bool:
    return re.fullmatch(INSTITUTION_PATTERN, value) is not None


def normalize_group_code(value: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 128:
        raise RegistrationError(RegistrationCode.GROUP_CODE_INVALID)
    nfc = normalize("NFC", value)
    if any(category(c) != "Zs" and RAW_ALLOWED.fullmatch(c) is None for c in nfc):
        raise RegistrationError(RegistrationCode.GROUP_CODE_INVALID)
    spaced = "".join(" " if category(c) == "Zs" else c for c in nfc)
    key = " ".join(part for part in spaced.split(" ") if part).upper()
    if not 1 <= len(key) <= 64 or re.fullmatch(GROUP_PATTERN, key) is None:
        raise RegistrationError(RegistrationCode.GROUP_CODE_INVALID)
    return key


@dataclass(frozen=True)
class Institution:
    id: str
    name: str
