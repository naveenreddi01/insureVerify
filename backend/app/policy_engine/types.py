from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any

from app.models.enums import FindingKind, Severity


class CheckStatus(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    WARN = "warn"
    NOT_EVALUABLE = "not_evaluable"


@dataclass
class PolicyCheck:
    code: str
    title: str
    status: CheckStatus
    detail: str
    clause: str | None = None
    # True only for checks whose failure is a documented contractual ground for rejection.
    rejection_ground: bool = False

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        return d


@dataclass
class FindingDraft:
    kind: FindingKind
    severity: Severity
    code: str
    title: str
    detail: str
    evidence: dict[str, Any] = field(default_factory=dict)
    source: str = "rules"
    weight: float = 0.0  # contribution to risk score (fraud indicators / inconsistencies only)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["kind"], d["severity"] = self.kind.value, self.severity.value
        return d
