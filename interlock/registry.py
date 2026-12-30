"""Who may use which agent, and which tools. Plus revocation and a kill switch.

Two parts, kept apart on purpose:

  registry.json   the inventory: users, agents, owners and allowed tools. Reviewed like code.
  stopped/        one empty file for each user or agent that is stopped, and `kill` for everything.

Creating a file cannot overwrite somebody else's change, so two people can stop two things at the same
moment. Both parts are read again for every call. If either cannot be read, nothing is permitted.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Collection, Iterable, List, Mapping, Optional, Set, Tuple

from interlock import strictjson

_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_@-]*(?:\.[A-Za-z0-9_@-]+)*")
KILL = "kill"


@dataclass(frozen=True)
class Refusal:
    rule: str  # short and stable, for logs and alerts
    reason: str


class Registry:
    def __init__(self, inventory: str, stopped: str):
        self._inventory, self._stopped = Path(inventory), Path(stopped)
        self._arguments: Optional[Set[str]] = None
        self.load()  # a mistake in the file should stop the start, not the first call

    def expect(self, arguments: Iterable[str]) -> None:
        """The arguments that the tools have. From here on, a limit on any other name is a mistake in the file:
        otherwise a misspelled limit would be no limit at all."""
        self._arguments = set(arguments)
        self.load()

    def load(self) -> Tuple[dict, dict]:
        data = strictjson.check_keys(strictjson.load(str(self._inventory)), ("users", "agents"), "registry")
        for group, keys in (("users", ("tools", "only", "may_approve")), ("agents", ("owner", "users", "tools"))):
            for name, spec in data.get(group, {}).items():
                _checked(name)
                strictjson.check_keys(spec, keys, f"registry: {name}")
                for key in ("tools", "users"):
                    if not _texts(spec.get(key, [])):
                        raise ValueError(f"registry: {name}: {key} must be a list of names")
                only = spec.get("only", {})
                if not isinstance(only, dict) or not all(_texts(values) for values in only.values()):
                    raise ValueError(f"registry: {name}: only must map an argument to a list of values")
                if self._arguments is not None and not set(only) <= self._arguments:
                    raise ValueError(f"registry: {name}: only limits an argument that no tool has")
                if type(spec.get("may_approve", False)) is not bool:
                    raise ValueError(f"registry: {name}: may_approve must be true or false")
                if group == "agents" and spec.get("owner") not in data.get("users", {}):
                    raise ValueError(f"registry: {name}: the owner must be a known user")
        return data.get("users", {}), data.get("agents", {})

    # --- the decision ---
    def refusal(self, person: Optional[str], agent: Optional[str], tool: Optional[str] = None,
                arguments: Mapping[str, Any] = {}, accepts: Collection[str] = ()) -> Optional[Refusal]:
        """Why this call is not permitted, or None. accepts: the arguments that this tool can take.

        A limited argument that was left out is refused too: without it, a tool may return everything."""
        try:
            users, agents = self.load()
            stopped = set(os.listdir(self._stopped))
        except (OSError, ValueError) as exc:
            return Refusal("registry", f"the registry cannot be read ({type(exc).__name__})")
        if KILL in stopped:
            return Refusal("kill_switch", "the kill switch is on: all agents are stopped")
        user, spec = users.get(person or ""), agents.get(agent or "")
        if user is None or f"user.{person}" in stopped:
            return Refusal("user", "this user is not known, or has been stopped")
        if spec is None or f"agent.{agent}" in stopped:
            return Refusal("agent", "this agent is not known, or has been stopped")
        if person not in spec.get("users", []):
            return Refusal("agent", "this user may not use this agent")
        if tool is None:
            return None
        if tool not in user.get("tools", []) or tool not in spec.get("tools", []):
            return Refusal("permission", "this user and this agent are not both allowed to use this tool")
        for name, values in user.get("only", {}).items():
            if name in accepts and arguments.get(name) not in values:
                return Refusal("permission", f"this user may only use certain values of '{name}'")
        return None

    def is_active(self, person: Optional[str]) -> bool:
        """Known, not stopped, and the kill switch is off."""
        return self._active(person) is not None

    def may_approve(self, person: Optional[str]) -> bool:
        return bool((self._active(person) or {}).get("may_approve"))

    def _active(self, person: Optional[str]) -> Optional[dict]:
        try:
            users, stopped = self.load()[0], set(os.listdir(self._stopped))
        except (OSError, ValueError):
            return None
        return None if {KILL, f"user.{person}"} & stopped else users.get(person or "")

    # --- for the person in charge ---
    def stop(self, kind: str, name: str = "") -> None:
        """kind: "user", "agent" or "kill". Takes effect with the next call."""
        path = self._mark(kind, name)
        path.touch()
        _sync(self._stopped)

    def allow_again(self, kind: str, name: str = "") -> None:
        path = self._mark(kind, name)
        if path.exists():
            path.unlink()
        _sync(self._stopped)

    def _mark(self, kind: str, name: str) -> Path:
        if kind == KILL and not name:
            return self._stopped / KILL
        known = dict(zip(("user", "agent"), self.load()))
        if kind not in known:
            raise ValueError("stop a user, an agent, or everything")
        if name not in known[kind]:  # a typing mistake must not look like a successful stop
            raise ValueError(f"no {kind} is called {name!r}")
        return self._stopped / f"{kind}.{_checked(name)}"

    def inventory(self) -> List[dict]:
        """Every agent with its owner, users, tools and state."""
        _, agents = self.load()
        stopped = set(os.listdir(self._stopped))
        return [{"agent": name, "owner": spec["owner"], "users": spec.get("users", []), "tools": spec.get("tools", []),
                 "state": "stopped" if {KILL, f"agent.{name}"} & stopped else "active"}
                for name, spec in sorted(agents.items())]


def _checked(name: str) -> str:
    if not _NAME.fullmatch(name):
        raise ValueError(f"{name!r} cannot be used as a name")
    return name


def _texts(values: Any) -> bool:
    return isinstance(values, list) and all(type(v) is str for v in values)


def _sync(folder: Path) -> None:
    """Make the change survive a power cut, where the system supports it."""
    if os.name == "posix":
        handle = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)
