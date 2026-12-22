from __future__ import annotations

import re
from difflib import SequenceMatcher


def _norm(s: str) -> str:
    s = re.sub(r"[^a-z0-9 ]", " ", str(s).lower())
    return re.sub(r"\s+", " ", s).strip()


def similarity(a: str, b: str) -> float:
    """Order-insensitive fuzzy similarity (0..1), tolerant to OCR noise and name ordering."""
    na, nb = _norm(a), _norm(b)
    if not na or not nb:
        return 0.0
    direct = SequenceMatcher(None, na, nb).ratio()
    sa, sb = " ".join(sorted(na.split())), " ".join(sorted(nb.split()))
    return max(direct, SequenceMatcher(None, sa, sb).ratio())


def same_identifier(a: object, b: object) -> bool:
    """Compare policy numbers, registrations, etc. ignoring spaces, dashes, slashes and case."""
    na, nb = re.sub(r"[^A-Za-z0-9]", "", str(a)).upper(), re.sub(r"[^A-Za-z0-9]", "", str(b)).upper()
    return bool(na) and na == nb
