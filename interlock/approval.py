"""Approvals: a signed, single-use permission for one exact action.

An approval names the tool, every argument (a number may be a range), the person who
may use it, who approved it, and when it is valid. Change any of these and it no
longer applies.

Signing is HMAC-SHA256 from the standard library. The same key signs and verifies, so
whoever holds the key can create approvals: keep it in the approval service and the
guard, and never where the model or its tools can read it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Mapping, Optional, Tuple

from interlock import strictjson
from interlock.schema import finite_number

_CONTEXT = b"interlock-approval-v1\0"  # keeps these signatures from meaning anything elsewhere
_FIELDS = {"id", "tool", "arguments", "ranges", "person", "approver",
           "not_before", "expires", "covers_untrusted"}
MAX_VALIDITY = timedelta(hours=24)
ALREADY_USED = "approval has already been used"


def _check_key(key: bytes) -> bytes:
    if not isinstance(key, bytes) or len(key) < 32:
        raise ValueError("the approval key must be at least 32 bytes")
    return key


def _sign(key: bytes, payload: bytes) -> bytes:
    return hmac.new(key, _CONTEXT + payload, hashlib.sha256).digest()


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _is_aware(t: Any) -> bool:
    return isinstance(t, datetime) and t.utcoffset() is not None


def issue_approval(key: bytes, *, tool: str, arguments: Mapping[str, Any], person: str, approver: str,
                   ranges: Optional[Mapping[str, Tuple[float, float]]] = None,
                   valid_for: timedelta = timedelta(hours=1), not_before: Optional[datetime] = None,
                   covers_untrusted: bool = False) -> str:
    """Create an approval token. Call this from the approval service, after a person says yes.

    covers_untrusted=True records that the approver knew untrusted text had entered the
    run. Without it, the approval does not work in such a run.
    """
    _check_key(key)
    if not tool or not person or not approver:
        raise ValueError("an approval needs a tool, a person and an approver")
    if person == approver:
        raise ValueError("a person cannot approve their own action")
    if not timedelta(0) < valid_for <= MAX_VALIDITY:
        raise ValueError(f"an approval may be valid for at most {MAX_VALIDITY}")
    start = not_before or datetime.now(timezone.utc)
    if not _is_aware(start):
        raise ValueError("not_before needs a time zone")
    exact: Dict[str, Any] = {}
    for name, value in arguments.items():
        clean = value if type(value) is str else finite_number(value)
        if clean is None:
            raise ValueError(f"argument {name!r} must be a string or a finite number")
        exact[name] = clean
    bounds = {}
    for name, (low, high) in (ranges or {}).items():
        lo, hi = finite_number(low), finite_number(high)
        if name in exact or lo is None or hi is None or lo > hi:
            raise ValueError(f"bad range for {name!r}")
        bounds[name] = [lo, hi]
    payload = json.dumps({
        "id": secrets.token_hex(16), "tool": tool, "arguments": exact, "ranges": bounds,
        "person": person, "approver": approver, "not_before": start.timestamp(),
        "expires": (start + valid_for).timestamp(), "covers_untrusted": bool(covers_untrusted),
    }, sort_keys=True, allow_nan=False).encode()
    return f"{_b64(payload)}.{_b64(_sign(key, payload))}"


def approve_request(key: bytes, request: Mapping[str, Any], approver: str, **window: Any) -> str:
    """Approve exactly what a person was shown (the request from `GuardedRun.review`).

    The request lists the untrusted text in the run, so approving it acknowledges that text.
    """
    return issue_approval(key, tool=request["tool"], arguments=request["arguments"], person=request["person"],
                          approver=approver, covers_untrusted=bool(request["untrusted_sources"]), **window)


class SpentApprovals:
    """Remembers used approvals. Give it a file path so a restart does not forget."""

    def __init__(self, path: str):
        if not path:
            raise ValueError("give a file for used approvals: an empty name would forget them")
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.execute("CREATE TABLE IF NOT EXISTS spent (id TEXT PRIMARY KEY NOT NULL)")

    def is_spent(self, approval_id: str) -> bool:
        with self._lock:
            return self._db.execute("SELECT 1 FROM spent WHERE id = ?", (approval_id,)).fetchone() is not None

    def spend(self, approval_id: str) -> bool:
        """True for exactly one caller, even across threads and processes."""
        if type(approval_id) is not str or not approval_id:
            return False
        with self._lock:
            try:
                self._db.execute("INSERT INTO spent VALUES (?)", (approval_id,))
                return True
            except sqlite3.IntegrityError:
                return False


@dataclass(frozen=True)
class ApprovalCheck:
    ok: bool
    reason: str
    approval_id: Optional[str] = None
    covers_untrusted: bool = False


class ApprovalVerifier:
    def __init__(self, key: bytes, spent: SpentApprovals):
        self._key = _check_key(key)
        self._spent = spent

    def _open(self, token: Any) -> Optional[dict]:
        """The signed content, or None. Nothing is parsed before the signature checks out."""
        try:
            body, signature = token.split(".")
            payload = _unb64(body)
            if not hmac.compare_digest(_unb64(signature), _sign(self._key, payload)):
                return None
            data = strictjson.loads(payload)
        except (AttributeError, ValueError, TypeError):
            return None
        return data if isinstance(data, dict) and set(data) == _FIELDS else None

    def verify(self, token: Any, tool: str, arguments: Mapping[str, Any], person: Optional[str],
               now: Optional[datetime] = None) -> ApprovalCheck:
        """Does this approval cover exactly this call? Does not use it up."""
        data = self._open(token)
        if data is None:
            return ApprovalCheck(False, "approval is not valid (bad format or signature)")
        now = now or datetime.now(timezone.utc)
        if not _is_aware(now):
            return ApprovalCheck(False, "cannot check the approval window: the clock has no time zone")
        if data["tool"] != tool:
            return ApprovalCheck(False, f"approval is for tool {data['tool']}, not {tool}")
        if not person or data["person"] != person:
            return ApprovalCheck(False, "approval was issued to a different person")
        if set(arguments) != set(data["arguments"]) | set(data["ranges"]):
            return ApprovalCheck(False, "approval does not cover these arguments")
        for name, value in arguments.items():
            if name in data["ranges"]:
                low, high = data["ranges"][name]
                number = finite_number(value)
                if number is None or not low <= number <= high:
                    return ApprovalCheck(False, f"'{name}' is outside the approved range {low} to {high}")
            elif (value if type(value) is str else finite_number(value)) != data["arguments"][name]:
                return ApprovalCheck(False, f"'{name}' is not the approved value")
        if self._spent.is_spent(data["id"]):  # before the time window: "it may have run" matters more than "too late"
            return ApprovalCheck(False, ALREADY_USED)
        if not data["not_before"] <= now.timestamp() < data["expires"]:
            return ApprovalCheck(False, "approval is outside its time window")
        return ApprovalCheck(True, f"approved by {data['approver']} (approval {data['id'][:8]})",
                             data["id"], data["covers_untrusted"])

    def spend(self, approval_id: str) -> bool:
        return self._spent.spend(approval_id)
