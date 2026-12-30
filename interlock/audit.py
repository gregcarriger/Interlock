"""An audit log in which edited, removed or reordered entries can be detected.

One JSON object per line. Each entry carries a keyed hash (HMAC-SHA256) over itself and over
the hash of the entry before it. A second small file, signed as well, holds the number and hash of the
last entry, so cutting entries off the end is noticed too.

What this cannot show: someone who holds the key can rewrite everything, and someone who puts back
older copies of both files is not noticed. `head()` gives one line to keep somewhere else, which
settles both. One process writes to a log at a time.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Tuple

from interlock import strictjson
from interlock.schema import ToolSchema

_CONTEXT = b"interlock-audit-v1\0"
_START = "start"


class AuditError(RuntimeError):
    """The log is damaged, or an entry could not be stored. Nothing may run unrecorded."""


def redact(schema: Optional[ToolSchema], arguments: Any) -> Dict[str, Any]:
    """Arguments as they may be logged. Free text can hold anything, so only its length is kept.

    Tags, identifiers and numbers stay, because without them the log could not say what was
    changed. An argument the schema does not know is left out: its name came from the model.
    """
    if schema is None or not isinstance(arguments, dict):
        return {}
    shown: Dict[str, Any] = {}
    for name, arg in schema.args.items():
        if name not in arguments:
            continue
        try:
            value = arg.clean(name, arguments[name])
        except ValueError:
            shown[name] = "[not valid, not shown]"
        else:
            shown[name] = value if arg.type != "text" else f"[text, {len(value)} characters]"
    return shown


class AuditLog:
    def __init__(self, path: str, key: bytes, create: bool = True):
        """create=False: a missing log is damage, not a new start. Use it when a log should already exist."""
        if not isinstance(key, bytes) or len(key) < 32:
            raise ValueError("the audit key must be at least 32 bytes")
        self._path, self._head_path, self._key = Path(path), Path(f"{path}.head"), key
        self._lock = threading.Lock()
        if create and not self._path.exists() and not self._head_path.exists():
            self._count, self._last = 0, _START
            self._store_head()  # from here on, a missing head means damage
        self._count, self._last = self._check()  # refuses to continue a damaged log

    def _hash(self, content: Mapping[str, Any]) -> str:
        data = json.dumps(content, sort_keys=True, allow_nan=False).encode()
        return hmac.new(self._key, _CONTEXT + data, hashlib.sha256).hexdigest()

    def append(self, **facts: Any) -> dict:
        """Store one entry, or raise AuditError. When it returns, the entry is on disk."""
        with self._lock:
            if self._head_is_old:
                self._store_head()  # never more than one entry past the head
            entry = {**facts, "n": self._count + 1, "time": datetime.now(timezone.utc).isoformat(),
                     "previous": self._last}
            try:
                entry["hash"] = self._hash(entry)
                self._store((json.dumps(entry, sort_keys=True) + "\n").encode())
            except (OSError, TypeError, ValueError) as exc:
                raise AuditError(f"the audit log could not store an entry: {type(exc).__name__}") from exc
            self._count, self._last = entry["n"], entry["hash"]
            self._head_is_old = True
            self._store_head()
            return entry

    def _store(self, line: bytes) -> None:
        with open(self._path, "ab") as file:
            size = file.tell()
            try:
                file.write(line)
                file.flush()
                os.fsync(file.fileno())
            except OSError:
                _cut(self._path, size)  # half an entry would look like damage
                raise

    def _store_head(self) -> None:
        temporary = Path(f"{self._head_path}.new")
        try:
            with open(temporary, "w", encoding="utf-8") as file:
                file.write(f"{self.head()} {self._hash({'head': self.head()})}\n")
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self._head_path)
        except OSError as exc:
            raise AuditError(f"the audit log could not store its head: {type(exc).__name__}") from exc
        self._head_is_old = False

    def head(self) -> str:
        """The number and hash of the last entry. Keep a copy where this computer cannot change it."""
        return f"{self._count} {self._last}"

    def entries(self) -> List[dict]:
        return list(self._each())

    def _each(self) -> Iterator[Any]:
        """One entry at a time, because a log can grow far larger than memory."""
        if not self._path.exists():
            return
        try:
            with open(self._path, encoding="utf-8", newline="\n") as lines:
                for line in lines:
                    yield strictjson.loads(line)
        except (OSError, ValueError) as exc:
            raise AuditError(f"the audit log cannot be read: {type(exc).__name__}") from exc

    def verify(self, known_head: Optional[str] = None) -> int:
        """The number of entries, or AuditError. known_head: a line that head() gave earlier."""
        with self._lock:
            return self._check(known_head)[0]

    def _check(self, known_head: Optional[str] = None) -> Tuple[int, str]:
        # A crash after an entry and before its head leaves exactly one entry more, so the last two ends are kept.
        count, before, last = 0, "", f"0 {_START}"
        known = known_head is None or known_head.strip() == last
        for number, entry in enumerate(self._each(), 1):
            content = {k: v for k, v in entry.items() if k != "hash"} if isinstance(entry, dict) else {}
            if content.get("n") != number or content.get("previous") != last.split()[1] or \
                    not hmac.compare_digest(str(entry.get("hash")).encode(), self._hash(content).encode()):
                raise AuditError(f"entry {number} was changed, moved or removed")
            count, before, last = number, last, f"{number} {entry['hash']}"
            known = known or known_head.strip() == last
        try:
            head, _, signature = self._head_path.read_text(encoding="utf-8").strip().rpartition(" ")
        except (OSError, ValueError) as exc:
            raise AuditError(f"the head of the audit log cannot be read: {type(exc).__name__}") from exc
        if head not in (before, last) or not hmac.compare_digest(signature.encode(), self._hash({"head": head}).encode()):
            raise AuditError("the log does not end where its head says: entries were removed or added")
        if not known:
            raise AuditError("the log does not contain the head that was kept elsewhere")
        self._head_is_old = head != last
        return count, last.split()[1]


def _cut(path: Path, size: int) -> None:
    try:
        os.truncate(path, size)
    except OSError:
        pass  # then the next start reports the damage
