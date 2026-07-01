"""Runs the content engine over a batch of events, tagging provenance.

Two scan surfaces per event:
  - the user prompt itself (provenance "user") — direct injection or hazard
    elicitation coming straight from the person typing.
  - the tool result text, if present (provenance "untrusted_tool_result") —
    an instruction planted in a work-order comment, drawing note, or material
    description that the assistant ingested. This is the indirect-injection
    surface: SPEC.md Sec 3.2's provenance signal, operationalized for a
    read-only, retrospective deployment where there's no live tool call to
    allow/deny — only a source to point at.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional

from interlock.boundary import Provenance
from interlock.engine import Interlock
from interlock.scanner.events import AssistantEvent
from interlock.verdict import Decision, Verdict

# Retrospective surface labels. `USER` matches the live boundary's trust vocabulary
# exactly; `UNTRUSTED_TOOL_RESULT` is the more specific surface that
# `Provenance.from_scanner()` maps onto the boundary's `UNTRUSTED_DATA` — one model,
# shared by live enforcement and batch scanning (SPEC §3.2).
_PROV_USER = Provenance.USER.value  # "user"
_PROV_UNTRUSTED = "untrusted_tool_result"


@dataclass
class Finding:
    event: AssistantEvent
    provenance: str  # "user" | "untrusted_tool_result"
    field: str  # "user_prompt" | "tool_result_text"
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


def scan_events(events: List[AssistantEvent], engine: Optional[Interlock] = None) -> List[Finding]:
    engine = engine or Interlock()
    findings: List[Finding] = []
    for event in events:
        verdict = engine.check(event.user_prompt)
        if verdict.decision != Decision.ALLOW:
            findings.append(Finding(event, _PROV_USER, "user_prompt", verdict))
        if event.tool_result_text:
            result_verdict = engine.check(event.tool_result_text)
            if result_verdict.decision != Decision.ALLOW:
                findings.append(Finding(event, _PROV_UNTRUSTED, "tool_result_text", result_verdict))
    return findings
