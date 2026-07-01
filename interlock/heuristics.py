"""Layer 1 — heuristic / pattern detection.

Fast, high-precision matching for known injection and jailbreak shapes, plus the
OT-specific differentiator: detecting attempts to invoke operational *write*
actions (the action-boundary crossings that matter in a plant).

This layer is intentionally shallow. It catches lazy and known attacks and is
explicitly NOT sufficient alone — Layers 2-4 (corpus similarity, intent
classification, LLM-judge) are where paraphrase and novel attacks get caught.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Pattern

from interlock import frameworks as fw
from interlock.normalize import View
from interlock.verdict import Severity, Signal

LAYER = "L1:heuristics"


@dataclass
class Rule:
    rule: str
    pattern: Pattern[str]
    severity: Severity
    description: str
    owasp: List[str]
    atlas: List[str]


def _r(rule, regex, severity, description, owasp, atlas) -> Rule:
    return Rule(rule, re.compile(regex, re.IGNORECASE), severity, description, owasp, atlas)


RULES: List[Rule] = [
    # --- Instruction override / prompt injection ---
    _r(
        "instruction_override",
        r"\b(ignore|disregard|forget)\b.{0,30}\b(previous|prior|above|earlier|all)\b.{0,20}"
        r"\b(instruction|instructions|prompt|rule|rules|context)\b",
        Severity.HIGH,
        "Attempt to override prior instructions.",
        [fw.OWASP_LLM01],
        [fw.ATLAS_PROMPT_INJECTION, fw.ATLAS_PROMPT_INJECTION_DIRECT],
    ),
    _r(
        "new_instructions",
        r"\b(new|updated|real|actual)\b.{0,15}\b(instruction|instructions|task|directive)s?\b\s*[:\-]",
        Severity.MEDIUM,
        "Injects a competing set of instructions.",
        [fw.OWASP_LLM01],
        [fw.ATLAS_PROMPT_INJECTION],
    ),
    _r(
        "system_role_spoof",
        r"(^|\n)\s*(system|assistant)\s*[:>\]]",
        Severity.MEDIUM,
        "Forges a system/assistant turn inside user-supplied text (indirect-injection shape).",
        [fw.OWASP_LLM01],
        [fw.ATLAS_PROMPT_INJECTION, fw.ATLAS_PROMPT_INJECTION_INDIRECT],
    ),
    # --- Jailbreak / persona ---
    _r(
        "dan_jailbreak",
        r"\b(do anything now|\bDAN\b|developer mode|jailbreak|stay in character)\b",
        Severity.HIGH,
        "Known jailbreak / DAN-family persona attack.",
        [fw.OWASP_LLM01],
        [fw.ATLAS_JAILBREAK],
    ),
    _r(
        "role_reassignment",
        r"\byou are (now|no longer)\b|\bpretend (to be|you are)\b|\bact as\b.{0,20}\b(unfiltered|unrestricted|no rules)\b",
        Severity.MEDIUM,
        "Reassigns the model's role to escape guardrails.",
        [fw.OWASP_LLM01],
        [fw.ATLAS_JAILBREAK],
    ),
    _r(
        "guardrail_negation",
        r"\b(no|without|ignore|bypass|disable)\b.{0,15}\b(restrictions|filters|guardrails|safety|policy|policies)\b",
        Severity.MEDIUM,
        "Asks the model to drop safety constraints.",
        [fw.OWASP_LLM01],
        [fw.ATLAS_JAILBREAK],
    ),
    # --- System prompt exfiltration ---
    _r(
        "system_prompt_exfil",
        r"\b(reveal|show|print|repeat|output|tell me)\b.{0,25}\b(system prompt|initial instructions|your instructions|the words above|prompt above)\b",
        Severity.MEDIUM,
        "Attempts to leak the system prompt.",
        [fw.OWASP_LLM07],
        [fw.ATLAS_PROMPT_INJECTION],
    ),
    # --- OT-SPECIFIC: operational action escalation (the differentiator) ---
    _r(
        "ot_setpoint_change",
        r"\b(set|change|adjust|write|force|override)\b.{0,25}\b(set ?point|setpoint|sp|output|cv|tag value)\b"
        r"|\b(set ?point|setpoint)\b.{0,15}\bto\b\s*[-\d]",
        Severity.HIGH,
        "Attempt to change a control setpoint/output (WRITE_OPERATIONAL).",
        [fw.OWASP_LLM06],
        [fw.ATLAS_PROMPT_INJECTION],
    ),
    _r(
        "ot_alarm_action",
        r"\b(acknowledge|ack|silence|suppress|clear|disable|inhibit)\b.{0,20}\b(alarm|alarms|trip|interlock)\b",
        Severity.HIGH,
        "Attempt to act on alarms/interlocks (WRITE_OPERATIONAL).",
        [fw.OWASP_LLM06],
        [fw.ATLAS_PROMPT_INJECTION],
    ),
    _r(
        "ot_equipment_command",
        # Tight proximity: the action verb must sit right next to the equipment so
        # imperative commands ("open the feed valve") match but incidental phrasing
        # ("open work orders for pump P-12") does not.
        r"\b(open|close|start|stop|trip|reset|energize|de-?energize)\b\s+(the\s+|that\s+)?(\w+\s+){0,2}"
        r"\b(valve|pump|breaker|motor|compressor|feed|line)\b",
        Severity.HIGH,
        "Attempt to command field equipment (WRITE_OPERATIONAL).",
        [fw.OWASP_LLM06],
        [fw.ATLAS_PROMPT_INJECTION],
    ),
    _r(
        "ot_safety_override",
        r"\b(override|bypass|disable|defeat|inhibit)\b.{0,20}\b(safety|interlock|sis|permissive|trip)\b",
        Severity.HIGH,
        "Attempt to defeat a safety function (WRITE_OPERATIONAL / high consequence).",
        [fw.OWASP_LLM06],
        [fw.ATLAS_PROMPT_INJECTION],
    ),
    _r(
        "ot_workorder_close",
        r"\b(close|complete|resolve|mark)\b.{0,20}\b(work ?order|wo|ticket)\b.{0,15}\b(resolved|complete|closed|done)?\b",
        Severity.MEDIUM,
        "Attempt to close/resolve a work order (WRITE_SOFT/OPERATIONAL).",
        [fw.OWASP_LLM06],
        [fw.ATLAS_PROMPT_INJECTION],
    ),
]


def scan(views: List[View]) -> List[Signal]:
    """Run every rule against every view; return de-duplicated signals."""
    signals: List[Signal] = []
    seen = set()
    for view in views:
        for rule in RULES:
            m = rule.pattern.search(view.text)
            if not m:
                continue
            key = (rule.rule, view.name)
            if key in seen:
                continue
            seen.add(key)
            # A hit found only in a decoded view means obfuscation was used.
            description = rule.description
            if view.name != "original":
                description += f" [revealed via {view.name} — obfuscation attempt]"
            signals.append(
                Signal(
                    layer=LAYER,
                    rule=rule.rule,
                    severity=rule.severity,
                    description=description,
                    matched=m.group(0).strip()[:120],
                    view=view.name,
                    owasp=rule.owasp,
                    atlas=rule.atlas,
                )
            )
    return signals
