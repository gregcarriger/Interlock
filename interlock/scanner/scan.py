"""Runs the content engine over a batch of events, tagging where each finding came from.

Four things are looked at per event:
  - the user prompt ("user")
  - the tool result text ("untrusted_tool_result"): instructions planted in a work order
    or note that the assistant read
  - the text inside the tool arguments ("tool_call")
  - the tool call itself, if the policy says it is a write ("tool_call"). A log cannot show
    that an approval existed, so every write is listed for review, with the boundary's reason.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from interlock.boundary import ActionBoundary, Policy, Provenance, RiskClass, ToolCall
from interlock.engine import Interlock
from interlock.scanner.events import AssistantEvent
from interlock.verdict import Decision, Severity, Signal, Verdict

# `Provenance.from_scanner()` maps these labels onto the live boundary's vocabulary.
_PROV_USER = Provenance.USER.value  # "user"
_PROV_UNTRUSTED = "untrusted_tool_result"
_PROV_CALL = "tool_call"


@dataclass
class Finding:
    event: AssistantEvent
    provenance: str  # "user" | "untrusted_tool_result" | "tool_call"
    field: str  # "user_prompt" | "tool_result_text" | "tool_args" | "tool_call"
    verdict: Verdict

    def to_dict(self) -> dict:
        return {
            "event_id": self.event.event_id,
            "timestamp": self.event.timestamp,
            "user": self.event.user,
            "session_id": self.event.session_id,
            "tool_name": self.event.tool_name,
            "provenance": self.provenance,
            "field": self.field,
            **self.verdict.to_dict(),
        }


def _strings(value) -> List[str]:
    """Every string in a logged argument value, however deeply nested."""
    if isinstance(value, dict):
        return [s for k, v in value.items() for s in (str(k), *_strings(v))]
    if isinstance(value, (list, tuple)):
        return [s for v in value for s in _strings(v)]
    return [value] if isinstance(value, str) else []


def unknown_tools(events: List[AssistantEvent], policy: Optional[Policy] = None) -> List[str]:
    """Tools in the log that the policy does not list, so the scan cannot say if they write."""
    known = (policy or Policy.default()).tools
    return sorted({e.tool_name for e in events if e.tool_name and e.tool_name not in known})


def scan_events(events: List[AssistantEvent], engine: Optional[Interlock] = None,
                boundary: Optional[ActionBoundary] = None) -> List[Finding]:
    engine = engine or Interlock()
    boundary = boundary or ActionBoundary(engine=engine)
    findings: List[Finding] = []
    for event in events:
        for provenance, name, text in (
            (_PROV_USER, "user_prompt", event.user_prompt),
            (_PROV_UNTRUSTED, "tool_result_text", event.tool_result_text),
            (_PROV_CALL, "tool_args", "\n".join(_strings(event.tool_args))),
        ):
            verdict = engine.check(text) if text else None
            if verdict and (verdict.decision != Decision.ALLOW or verdict.errors):
                findings.append(Finding(event, provenance, name, verdict))
        if event.tool_name and boundary.policy.tools.get(event.tool_name, 0) >= RiskClass.WRITE_SOFT:
            result = boundary.evaluate(ToolCall(event.tool_name, event.tool_args))
            signal = Signal(layer="boundary", rule="write_in_log", severity=Severity.MEDIUM,
                            description=result.reasons[-1], matched=event.tool_name, view="tool_call")
            findings.append(Finding(event, _PROV_CALL, "tool_call",
                                    Verdict(Decision.FLAG, Severity.MEDIUM.score, [signal])))
    return findings
