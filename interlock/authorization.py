"""Authorization context — SPEC §3.2's third contextual signal.

Provenance says *who* asked; the operating envelope says *whether the value is
safe*; authorization says *whether there is an approved change backing the
action* — an open Management-of-Change (MOC) record or a scheduled change window.

A `WRITE_OPERATIONAL` that is (a) from an authenticated operator, (b) in range,
and (c) inside an approved MOC window is the one combination that should cleanly
ALLOW. Acting without a backing approval is itself worth flagging.

Times are ISO-8601 strings; the clock is *injected* (`now`) so the decision path
stays deterministic and testable — nothing here reads the wall clock unless a
window check is needed and no `now` was supplied.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List, Optional


def _parse(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass
class AuthResult:
    ok: bool
    reason: str


@dataclass
class Authorization:
    """One approved change: an MOC id, the tags it covers, and its time window."""

    moc_id: str
    tags: List[str] = field(default_factory=list)   # empty = applies to any tag
    window_start: Optional[str] = None              # ISO-8601; None = no lower bound
    window_end: Optional[str] = None                # ISO-8601; None = no upper bound

    def covers_tag(self, tag: Optional[str]) -> bool:
        return (not self.tags) or (tag is not None and tag in self.tags)

    def in_window(self, now: datetime) -> bool:
        if self.window_start and now < _parse(self.window_start):
            return False
        if self.window_end and now > _parse(self.window_end):
            return False
        return True


@dataclass
class AuthorizationRegistry:
    """The set of currently-active approvals a session was handed."""

    approvals: Dict[str, Authorization] = field(default_factory=dict)

    def add(self, auth: Authorization) -> "AuthorizationRegistry":
        self.approvals[auth.moc_id] = auth
        return self

    def validate(self, moc_id: Optional[str], tag: Optional[str], now: Optional[datetime] = None) -> AuthResult:
        if not moc_id:
            return AuthResult(False, "no MOC / change window referenced")
        appr = self.approvals.get(moc_id)
        if appr is None:
            return AuthResult(False, f"MOC {moc_id} is not an active approval")
        if not appr.covers_tag(tag):
            return AuthResult(False, f"MOC {moc_id} does not cover tag {tag}")
        if not appr.in_window(now or datetime.now(timezone.utc)):
            return AuthResult(False, f"MOC {moc_id} is outside its change window")
        return AuthResult(True, f"backed by MOC {moc_id}")

    # --- loading ---
    @classmethod
    def from_list(cls, items: List[dict]) -> "AuthorizationRegistry":
        reg = cls()
        for it in items:
            reg.add(Authorization(
                moc_id=it["moc_id"],
                tags=it.get("tags", []),
                window_start=it.get("window_start"),
                window_end=it.get("window_end"),
            ))
        return reg

    @classmethod
    def load(cls, path: str) -> "AuthorizationRegistry":
        with open(path, "r", encoding="utf-8") as fh:
            return cls.from_list(json.load(fh).get("approvals", []))
