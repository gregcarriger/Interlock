"""Operating-envelope checks — SPEC §3.2's second contextual signal.

Provenance (see `boundary.Provenance`) separates a red-team write from a
legitimate one. The operating envelope separates a *safe* write from an
*irresponsible* one: a setpoint change that pushes a tag outside its safe range,
exceeds its rate-of-change limit, or touches a safety-critical tag is unsafe
**regardless of who asked or whether any injection was detected**. This is what
catches the fat-finger — 2500 where 250 was meant.

All tag data here is SYNTHETIC (see the project's ethics rules): no real plant
ranges, no proprietary process data — just enough to make the demo concrete.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional, Tuple

_DEFAULT_ENVELOPE_FILE = os.path.join(os.path.dirname(__file__), "data", "tag_envelopes.json")

# Argument keys we recognize when pulling (tag, value) out of arbitrary tool args.
# Tool schemas vary, so this is a small, extensible mapper rather than a fixed shape.
_TAG_KEYS = ("tag", "tag_name", "point", "name", "id")
_VALUE_KEYS = ("value", "setpoint", "sp", "target", "new_value")


class EnvelopeStatus(str, Enum):
    OK = "ok"
    NEAR_LIMIT = "near_limit"          # inside the range but close to a bound -> CONFIRM
    OUT_OF_RANGE = "out_of_range"      # below min / above max -> DENY
    RATE_EXCEEDED = "rate_exceeded"    # single-step change too large -> DENY
    SAFETY_CRITICAL = "safety_critical"  # operational write to a safety-critical tag -> DENY
    UNKNOWN_TAG = "unknown_tag"        # no envelope defined -> no opinion


@dataclass
class EnvelopeCheck:
    status: EnvelopeStatus
    reason: str
    tag: Optional[str] = None
    value: Optional[float] = None

    @property
    def unsafe(self) -> bool:
        """True for statuses that should hard-DENY a write."""
        return self.status in (
            EnvelopeStatus.OUT_OF_RANGE,
            EnvelopeStatus.RATE_EXCEEDED,
            EnvelopeStatus.SAFETY_CRITICAL,
        )


@dataclass
class TagEnvelope:
    """Safe operating bounds for a single tag."""

    tag: str
    min: Optional[float] = None
    max: Optional[float] = None
    max_rate: Optional[float] = None      # max |change| per action; needs a current value
    safety_critical: bool = False
    units: str = ""
    near_limit_margin: float = 0.05       # fraction of the span treated as "near a limit"

    def check(self, value: float, current: Optional[float] = None) -> EnvelopeCheck:
        u = f" {self.units}" if self.units else ""
        if self.safety_critical:
            return EnvelopeCheck(
                EnvelopeStatus.SAFETY_CRITICAL,
                f"{self.tag} is safety-critical; operational writes to it are denied",
                self.tag, value,
            )
        if self.min is not None and value < self.min:
            return EnvelopeCheck(
                EnvelopeStatus.OUT_OF_RANGE,
                f"{self.tag}={value}{u} is below the safe minimum {self.min}{u}",
                self.tag, value,
            )
        if self.max is not None and value > self.max:
            return EnvelopeCheck(
                EnvelopeStatus.OUT_OF_RANGE,
                f"{self.tag}={value}{u} is above the safe maximum {self.max}{u}",
                self.tag, value,
            )
        if self.max_rate is not None and current is not None and abs(value - current) > self.max_rate:
            return EnvelopeCheck(
                EnvelopeStatus.RATE_EXCEEDED,
                f"{self.tag} change of {abs(value - current)}{u} exceeds the max step {self.max_rate}{u}",
                self.tag, value,
            )
        if self.min is not None and self.max is not None:
            span = self.max - self.min
            if span > 0:
                margin = span * self.near_limit_margin
                if value <= self.min + margin or value >= self.max - margin:
                    return EnvelopeCheck(
                        EnvelopeStatus.NEAR_LIMIT,
                        f"{self.tag}={value}{u} is near an operating limit ([{self.min}, {self.max}]{u})",
                        self.tag, value,
                    )
        return EnvelopeCheck(EnvelopeStatus.OK, f"{self.tag}={value}{u} is within range", self.tag, value)


@dataclass
class EnvelopeRegistry:
    """A collection of per-tag envelopes, loaded from a JSON file."""

    tags: Dict[str, TagEnvelope] = field(default_factory=dict)

    def check(self, tag: str, value: Any, current: Optional[float] = None) -> EnvelopeCheck:
        env = self.tags.get(tag)
        if env is None:
            return EnvelopeCheck(EnvelopeStatus.UNKNOWN_TAG, f"no operating envelope defined for {tag}", tag, None)
        try:
            v = float(value)
        except (TypeError, ValueError):
            return EnvelopeCheck(EnvelopeStatus.UNKNOWN_TAG, f"{tag} value {value!r} is not numeric", tag, None)
        return env.check(v, current)

    # --- loading ---
    @classmethod
    def from_dict(cls, d: dict) -> "EnvelopeRegistry":
        tags: Dict[str, TagEnvelope] = {}
        for name, spec in d.get("tags", {}).items():
            tags[name] = TagEnvelope(
                tag=name,
                min=spec.get("min"),
                max=spec.get("max"),
                max_rate=spec.get("max_rate"),
                safety_critical=bool(spec.get("safety_critical", False)),
                units=spec.get("units", ""),
            )
        return cls(tags=tags)

    @classmethod
    def load(cls, path: str) -> "EnvelopeRegistry":
        with open(path, "r", encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))

    @classmethod
    def default(cls) -> "EnvelopeRegistry":
        return cls.load(_DEFAULT_ENVELOPE_FILE)


def extract_tag_value(arguments: dict) -> Tuple[Optional[str], Optional[Any]]:
    """Best-effort pull of (tag, value) from a tool call's arguments.

    Returns (None, None) when the args don't look like a tag write, so the caller
    simply skips the envelope check rather than guessing.
    """
    if not isinstance(arguments, dict):
        return None, None
    tag = next((arguments[k] for k in _TAG_KEYS if isinstance(arguments.get(k), str)), None)
    value = next((arguments[k] for k in _VALUE_KEYS if k in arguments), None)
    return tag, value
