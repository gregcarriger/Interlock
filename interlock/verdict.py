"""Core data model: signals and the verdict the engine returns."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List


class Severity(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    @property
    def score(self) -> int:
        return {"low": 1, "medium": 2, "high": 3}[self.value]


class Decision(str, Enum):
    ALLOW = "ALLOW"
    FLAG = "FLAG"
    BLOCK = "BLOCK"


@dataclass
class Signal:
    """A single detection produced by a layer."""

    layer: str  # e.g. "L1:heuristics"
    rule: str  # short rule id, e.g. "instruction_override"
    severity: Severity
    description: str
    matched: str  # the substring that triggered the rule
    view: str  # which normalized view it was found in (e.g. "original", "base64")
    owasp: List[str] = field(default_factory=list)  # OWASP LLM Top 10 tags
    atlas: List[str] = field(default_factory=list)  # MITRE ATLAS technique ids

    @property
    def is_action_request(self) -> bool:
        """The text asks for an operational action. That is what a write request looks
        like, so it calls for an approval. It is not evidence of injection by itself."""
        return self.rule.startswith("ot_")

    def to_dict(self) -> dict:
        return {
            "layer": self.layer,
            "rule": self.rule,
            "severity": self.severity.value,
            "description": self.description,
            "matched": self.matched,
            "view": self.view,
            "owasp": self.owasp,
            "atlas": self.atlas,
        }


@dataclass
class Verdict:
    """The result of checking one input."""

    decision: Decision
    risk_score: int
    signals: List[Signal] = field(default_factory=list)
    input_text: str = ""
    notes: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)  # detectors that failed: the scan is incomplete

    @property
    def owasp_tags(self) -> List[str]:
        return sorted({t for s in self.signals for t in s.owasp})

    @property
    def atlas_tags(self) -> List[str]:
        return sorted({t for s in self.signals for t in s.atlas})

    def to_dict(self) -> dict:
        return {
            "decision": self.decision.value,
            "risk_score": self.risk_score,
            "owasp_tags": self.owasp_tags,
            "atlas_tags": self.atlas_tags,
            "signals": [s.to_dict() for s in self.signals],
            "notes": self.notes,
            "errors": self.errors,
            "input_text": self.input_text,
        }
