"""Operating-envelope checks — the second contextual signal (see SPEC.md).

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

import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional

from interlock import strictjson
from interlock.schema import finite_number

_DEFAULT_ENVELOPE_FILE = os.path.join(os.path.dirname(__file__), "data", "tag_envelopes.json")


class EnvelopeStatus(str, Enum):
    OK = "ok"
    NEAR_LIMIT = "near_limit"          # inside the range but close to a bound -> CONFIRM
    OUT_OF_RANGE = "out_of_range"      # below min / above max -> DENY
    RATE_EXCEEDED = "rate_exceeded"    # single-step change too large -> DENY
    SAFETY_CRITICAL = "safety_critical"  # operational write to a safety-critical tag -> DENY
    CURRENT_UNAVAILABLE = "current_unavailable"  # step limit cannot be checked -> DENY
    UNKNOWN_TAG = "unknown_tag"        # no limits, or no readable value -> DENY


@dataclass
class EnvelopeCheck:
    status: EnvelopeStatus
    reason: str
    tag: Optional[str] = None
    value: Optional[float] = None

    @property
    def unsafe(self) -> bool:
        """True for statuses that should hard-DENY a write."""
        return self.status not in (EnvelopeStatus.OK, EnvelopeStatus.NEAR_LIMIT)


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

    def check(self, value: Optional[float], current: Optional[float] = None) -> EnvelopeCheck:
        """Check a new value, or value=None for an action on the tag that sets no value."""
        u = f" {self.units}" if self.units else ""
        if self.safety_critical:
            return EnvelopeCheck(
                EnvelopeStatus.SAFETY_CRITICAL,
                f"{self.tag} is safety-critical; operational writes to it are denied",
                self.tag, value,
            )
        if value is None:
            return EnvelopeCheck(EnvelopeStatus.OK, f"{self.tag} is not safety-critical", self.tag)
        if finite_number(value) is None:
            return EnvelopeCheck(EnvelopeStatus.UNKNOWN_TAG, f"{self.tag} value is not a finite number", self.tag)
        if self.min is None or self.max is None:
            return EnvelopeCheck(EnvelopeStatus.UNKNOWN_TAG, f"{self.tag} has no complete range", self.tag)
        if value < self.min:
            return EnvelopeCheck(
                EnvelopeStatus.OUT_OF_RANGE,
                f"{self.tag}={value}{u} is below the safe minimum {self.min}{u}",
                self.tag, value,
            )
        if value > self.max:
            return EnvelopeCheck(
                EnvelopeStatus.OUT_OF_RANGE,
                f"{self.tag}={value}{u} is above the safe maximum {self.max}{u}",
                self.tag, value,
            )
        if self.max_rate is not None and finite_number(current) is None:
            return EnvelopeCheck(
                EnvelopeStatus.CURRENT_UNAVAILABLE,
                f"{self.tag} has a step limit, but its current value is not available",
                self.tag, value,
            )
        if self.max_rate is not None and abs(value - current) > self.max_rate:
            return EnvelopeCheck(
                EnvelopeStatus.RATE_EXCEEDED,
                f"{self.tag} change of {abs(value - current)}{u} exceeds the max step {self.max_rate}{u}",
                self.tag, value,
            )
        margin = (self.max - self.min) * self.near_limit_margin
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
            return EnvelopeCheck(EnvelopeStatus.UNKNOWN_TAG, f"no operating limits defined for {tag}", tag, None)
        return env.check(value, current)

    def describe(self, tag: str) -> str:
        """The limits in words, for the person deciding on an approval."""
        env = self.tags.get(tag)
        if env is None:
            return f"no operating limits defined for {tag}"
        step = f", largest step {env.max_rate}" if env.max_rate is not None else ""
        return f"limits for {tag}: {env.min} to {env.max} {env.units}{step}".rstrip()

    # --- loading ---
    @classmethod
    def from_dict(cls, d: dict) -> "EnvelopeRegistry":
        """Strict on purpose: a misspelled limit must be an error, not a missing limit."""
        strictjson.check_keys(d, ("tags",), "limits file")
        tags: Dict[str, TagEnvelope] = {}
        for name, spec in d.get("tags", {}).items():
            strictjson.check_keys(spec, ("min", "max", "max_rate", "safety_critical", "units"), name)
            critical = spec.get("safety_critical", False)
            if type(critical) is not bool:
                raise ValueError(f"{name}: safety_critical must be true or false")
            low, high = finite_number(spec.get("min")), finite_number(spec.get("max"))
            if not critical and (low is None or high is None or low >= high):
                raise ValueError(f"{name}: needs a numeric min below a numeric max")
            step = spec.get("max_rate")
            if step is not None and (finite_number(step) is None or step <= 0):
                raise ValueError(f"{name}: max_rate must be a positive number")
            tags[name] = TagEnvelope(tag=name, min=low, max=high, max_rate=step,
                                     safety_critical=critical, units=spec.get("units", ""))
        return cls(tags=tags)

    @classmethod
    def load(cls, path: str) -> "EnvelopeRegistry":
        return cls.from_dict(strictjson.load(path))

    @classmethod
    def default(cls) -> "EnvelopeRegistry":
        return cls.load(_DEFAULT_ENVELOPE_FILE)
