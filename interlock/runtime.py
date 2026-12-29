"""GuardedRun: the only path from an agent to its tools.

The host application creates one per agent run, using the identity from its own login.
The model supplies a tool name and arguments, and nothing else. Where text came from is
recorded here as it enters, so neither the model nor a tool can claim to be trusted.

Once untrusted text enters a run it stays: every later write in that run is denied
unless its approval says the approver knew about it.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, List, Mapping, Optional, Tuple

from interlock.boundary import ActionBoundary, BoundaryResult, Provenance, ToolCall


def _is_only_numbers(output: Any) -> bool:
    """Numbers, true/false and nothing cannot carry instructions. Any text can."""
    if type(output) in (list, tuple):
        return all(_is_only_numbers(item) for item in output)
    return output is None or type(output) in (int, float, bool)


class GuardedRun:
    def __init__(self, boundary: ActionBoundary, tools: Mapping[str, Callable[..., Any]], *,
                 person: Optional[str] = None,
                 clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc)):
        self._boundary = boundary
        self._tools = dict(tools)
        self._person = person  # an authenticated identity from the host, or None
        self._clock = clock
        self._texts: List[str] = []
        self._untrusted: List[str] = []

    @property
    def provenance(self) -> Provenance:
        if self._untrusted:
            return Provenance.UNTRUSTED_DATA
        return Provenance.OPERATOR_AUTHENTICATED if self._person else Provenance.USER

    @property
    def untrusted_sources(self) -> Tuple[str, ...]:
        return tuple(self._untrusted)

    def add_user_text(self, text: str) -> None:
        """Text typed by the person who owns this run."""
        self._texts.append(str(text))

    def add_untrusted_text(self, source: str, text: Any) -> None:
        """Any other text: documents, search results, messages, tool output."""
        self._untrusted.append(source)  # first, so a failure below still marks the run
        self._texts.append(str(text))

    def _call(self, name: str, arguments: dict, approval: Optional[str]) -> ToolCall:
        return ToolCall(name, arguments, context="\n".join(self._texts), provenance=self.provenance,
                        authorization=approval, person=self._person)

    def check(self, name: str, arguments: dict, approval: Optional[str] = None) -> BoundaryResult:
        """What would happen? Runs nothing and does not use up the approval."""
        return self._boundary.evaluate(self._call(name, arguments, approval), self._clock())

    def execute(self, name: str, arguments: dict, approval: Optional[str] = None) -> Any:
        """Check, then run the tool with exactly the arguments that were checked.

        Raises BoundaryDenied, or its subclass ApprovalRequired, without running anything.
        The approval is used up before the tool runs, so a failed tool needs a new one.
        """
        tool = self._tools.get(name) if isinstance(name, str) else None
        if tool is None:
            raise LookupError("no such tool in this run")
        result = self._boundary.enforce(self._call(name, arguments, approval), self._clock())
        try:
            output = tool(**result.arguments)
        except Exception as exc:
            self.add_untrusted_text(f"error from {name}", exc)
            raise
        if not _is_only_numbers(output):
            self.add_untrusted_text(f"output of {name}", output)
        return output
