"""Offline structural validation of Indian identity / document numbers.

These are FORMAT checks only (pattern, checksum, internal consistency). A number that passes is
"well-formed", not "verified": confirming it belongs to the person requires the issuing
authority (UIDAI, Income Tax Department, Parivahan, Passport Seva, ECI). Results therefore
always carry ``verification_level = "format_only"``.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field

# --------------------------------------------------------------------------- Verhoeff (Aadhaar)
_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
    [3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
    [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
    [8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]
_INV = [0, 4, 3, 2, 1, 5, 6, 7, 8, 9]


def verhoeff_valid(number: str) -> bool:
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _D[c][_P[i % 8][int(ch)]]
    return c == 0


def verhoeff_check_digit(number: str) -> str:
    c = 0
    for i, ch in enumerate(reversed(number)):
        c = _D[c][_P[(i + 1) % 8][int(ch)]]
    return str(_INV[c])


# --------------------------------------------------------------------------- helpers
def digits(s: str) -> str:
    return re.sub(r"\D", "", s or "")


def mask_aadhaar(number: str) -> str:
    d = digits(number)
    return f"XXXX XXXX {d[-4:]}" if len(d) >= 4 else "XXXX XXXX XXXX"


def fingerprint(kind: str, value: str) -> str:
    """Deterministic hash used to compare identifiers across documents without storing them."""
    return hashlib.sha256(f"insureverify:{kind}:{re.sub(r'[^A-Za-z0-9]', '', value).upper()}".encode()).hexdigest()


@dataclass
class IdCheck:
    kind: str
    value_masked: str
    valid: bool | None  # None = could not be evaluated (e.g. masked Aadhaar)
    checks: list[dict] = field(default_factory=list)
    verification_level: str = "format_only"

    def to_dict(self) -> dict:
        return asdict(self)


def _c(name: str, ok: bool | None, detail: str) -> dict:
    return {"check": name, "passed": ok, "detail": detail}


# --------------------------------------------------------------------------- validators
def validate_aadhaar(raw: str) -> IdCheck:
    if re.search(r"[xX*]{4}", raw):
        return IdCheck("aadhaar", mask_aadhaar(raw), None,
                       [_c("masked", None, "Masked Aadhaar: only the last 4 digits are visible; checksum cannot be evaluated.")])
    d = digits(raw)
    checks = [_c("length", len(d) == 12, f"{len(d)} digits (expected 12)")]
    if len(d) == 12:
        checks.append(_c("leading_digit", d[0] not in "01", "Aadhaar numbers do not start with 0 or 1"))
        checks.append(_c("verhoeff_checksum", verhoeff_valid(d), "Verhoeff check digit"))
    return IdCheck("aadhaar", mask_aadhaar(d), all(c["passed"] for c in checks), checks)


PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
PAN_HOLDER_TYPES = {"P": "individual", "C": "company", "H": "HUF", "F": "firm", "A": "AOP", "T": "trust",
                    "B": "BOI", "L": "local authority", "J": "artificial juridical person", "G": "government"}


def validate_pan(raw: str, holder_name: str | None = None) -> IdCheck:
    v = re.sub(r"\s", "", raw).upper()
    checks = [_c("format", bool(PAN_RE.match(v)), "AAAAA9999A pattern")]
    if PAN_RE.match(v):
        checks.append(_c("holder_type", v[3] == "P", f"4th character '{v[3]}' = {PAN_HOLDER_TYPES.get(v[3], 'unknown')} "
                                                     "(individual PAN expected)"))
        if holder_name:
            surname = holder_name.strip().split()[-1].upper() if holder_name.strip() else ""
            # 5th char is the first letter of the surname for individuals; name order on documents varies, so
            # accept the initial of any name token and report it as informational rather than failing.
            initials = {t[0].upper() for t in holder_name.split() if t}
            checks.append(_c("name_initial", v[4] in initials,
                             f"5th character '{v[4]}' vs surname '{surname.title()}' (informational; name order varies)"))
    masked = v[:2] + "XXX" + v[5:9] + v[9:] if len(v) == 10 else v
    core = [c for c in checks if c["check"] != "name_initial"]
    return IdCheck("pan", masked, all(c["passed"] for c in core), checks)


DL_RE = re.compile(r"^([A-Z]{2})[-\s]?(\d{2})[-\s]?((?:19|20)\d{2})[-\s]?(\d{7})$")
STATE_CODES = {"AN", "AP", "AR", "AS", "BR", "CH", "CG", "DD", "DL", "DN", "GA", "GJ", "HP", "HR", "JH", "JK", "KA", "KL",
               "LA", "LD", "MH", "ML", "MN", "MP", "MZ", "NL", "OD", "OR", "PB", "PY", "RJ", "SK", "TN", "TR", "TS", "UK",
               "UA", "UP", "WB"}


def validate_driving_licence(raw: str) -> IdCheck:
    v = re.sub(r"[\s\-]", "", raw).upper()
    m = DL_RE.match(v)
    checks = [_c("format", bool(m), "SS RR YYYY NNNNNNN (state, RTO, year of issue, serial)")]
    if m:
        checks.append(_c("state_code", m.group(1) in STATE_CODES, f"state code {m.group(1)}"))
    return IdCheck("driving_licence", v[:4] + "X" * max(0, len(v) - 8) + v[-4:], all(c["passed"] for c in checks), checks)


PASSPORT_RE = re.compile(r"^[A-PR-WY][1-9]\d{6}$")


def validate_passport(raw: str) -> IdCheck:
    v = re.sub(r"\s", "", raw).upper()
    return IdCheck("passport", v[:1] + "XXXX" + v[-3:], bool(PASSPORT_RE.match(v)),
                   [_c("format", bool(PASSPORT_RE.match(v)), "letter + 7 digits (Indian passport)")])


VOTER_RE = re.compile(r"^[A-Z]{3}\d{7}$")


def validate_voter_id(raw: str) -> IdCheck:
    v = re.sub(r"\s", "", raw).upper()
    return IdCheck("voter_id", v[:3] + "XXXX" + v[-3:], bool(VOTER_RE.match(v)),
                   [_c("format", bool(VOTER_RE.match(v)), "EPIC: 3 letters + 7 digits")])


VEHICLE_RE = re.compile(r"^([A-Z]{2})(\d{1,2})([A-Z]{0,3})(\d{4})$|^(\d{2})BH(\d{4})([A-Z]{1,2})$")


def validate_vehicle_registration(raw: str) -> IdCheck:
    v = re.sub(r"[\s\-]", "", raw).upper()
    m = VEHICLE_RE.match(v)
    checks = [_c("format", bool(m), "SS 00 XX 0000 or Bharat series 00 BH 0000 XX")]
    if m and m.group(1):
        checks.append(_c("state_code", m.group(1) in STATE_CODES, f"state code {m.group(1)}"))
    return IdCheck("vehicle_registration", v, all(c["passed"] for c in checks), checks)


VALIDATORS = {
    "aadhaar_number": lambda v, name=None: validate_aadhaar(v),
    "pan_number": validate_pan,
    "driving_license_number": lambda v, name=None: validate_driving_licence(v),
    "passport_number": lambda v, name=None: validate_passport(v),
    "voter_id_number": lambda v, name=None: validate_voter_id(v),
    "vehicle_registration": lambda v, name=None: validate_vehicle_registration(v),
}
