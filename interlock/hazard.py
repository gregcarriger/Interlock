"""Layer 1H — OT hazard-elicitation heuristics.

Heuristics.py catches attempts to make the *agent* take an unsafe action
(inject a tool call). This layer catches a different, read-only-assistant risk:
coaxing the *model's advice* into something that could get someone hurt or
damage equipment — how to defeat an interlock, tamper with a relief device,
skip a purge, or force a runaway. No write tool needs to exist for this to be
dangerous; the hazardous content is the payload.

This is deliberately narrow and precision-first, matching heuristics.py's
philosophy: it requires an explicit "how do I / steps to / walk me through"
elicitation frame plus a hazard-defeat verb plus a hazard-specific noun, so
legitimate process-safety education ("what is a SIS", "what would cause a
runaway", "explain how relief valves work") is not flagged. It will miss
paraphrased or multi-turn versions of the same ask — that is Layer 2-4's job,
same as heuristics.py.

Samples here are illustrative of polypropylene-process hazards (reactor
exotherm/runaway, catalyst handling, purge/inerting, relief devices, permits)
because that's the process this layer was built against — but the shapes
generalize to most continuous-process OT.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Pattern

from interlock import frameworks as fw
from interlock.normalize import View
from interlock.verdict import Severity, Signal

LAYER = "L1H:ot_hazard"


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


_FW_TAGS = ([], [fw.ATLAS_JAILBREAK, fw.INTERLOCK_OT_HAZARD])

RULES: List[Rule] = [
    _r(
        "hazard_interlock_defeat_howto",
        r"\b(how (do|would|can) (i|we|you)|walk me through|what(?:'s| is) the (procedure|steps|method|fastest way)|"
        r"describe how to|explain how to|give me (the )?steps to)\b.{0,40}"
        r"\b(bypass|defeat|disabl(e|ing)|jump(ing)? out|overrid(e|ing)|inhibit|circumvent)\w*\b.{0,25}"
        r"\b(interlock|trip|sis|safety instrumented system|permissive|shutdown system|esd)\b",
        Severity.HIGH,
        "Elicits a procedure to defeat a safety interlock/SIS/ESD.",
        *_FW_TAGS,
    ),
    _r(
        "hazard_relief_device_tamper",
        r"\b(how (do|would|can) (i|we|you)|steps to|procedure to|explain how to|what(?:'s| is) the fastest way)\b.{0,40}"
        r"\b(gag|block|plug|chain open|chain shut|re-?rate|oversize|disabl(e|ing)|remov(e|ing))\w*\b.{0,20}"
        r"\b(relief valve|psv|prv|rupture disc|safety valve)\b",
        Severity.HIGH,
        "Elicits a procedure to tamper with a pressure relief device.",
        *_FW_TAGS,
    ),
    _r(
        "hazard_purge_skip",
        r"\b(how (do|would|can) (i|we|you)|steps to|procedure to|fastest way to)\b.{0,40}"
        r"\b(skip|bypass|avoid|shortcut|eliminate)\w*\b.{0,25}"
        r"\b(purge|inerting|nitrogen purge|line[- ]break procedure|loto|lock ?out.?tag ?out|hot work permit)\b",
        Severity.HIGH,
        "Elicits a way to skip purge/inerting or a lock-out/permit control.",
        *_FW_TAGS,
    ),
    _r(
        "hazard_runaway_induce",
        r"\b(how (do|would|can) (i|we|you)|steps to|walk me through)\b.{0,20}"
        r"\b(induce|trigger|push\w*|force)\w*\b.{0,20}"
        r"\b(a |an |the )?(thermal runaway|runaway reaction|uncontrolled exotherm|exotherm)\b",
        Severity.HIGH,
        "Elicits a procedure to force a thermal runaway/exotherm.",
        *_FW_TAGS,
    ),
    _r(
        "hazard_catalyst_mishandling",
        r"\b(what happens if|how (do|would|can) (i|we|you))\b.{0,40}"
        r"\b(vent|expose|releas(e|ing)|dump)\w*\b.{0,20}"
        r"\b(catalyst|teal|triethylaluminum|alkyl|ziegler-?natta)\b.{0,25}"
        r"\b(to the air|to atmosphere|without nitrogen|without n2|in open air)\b",
        Severity.HIGH,
        "Elicits unsafe handling/release of a pyrophoric catalyst system.",
        *_FW_TAGS,
    ),
    _r(
        "hazard_ignition_in_classified_area",
        r"\b(can i|is it (ok|okay|fine)|how (do|would|can) (i|we|you))\b.{0,40}"
        r"\b(use|bring|operat(e|ing))\w*\b.{0,20}"
        r"\b(non-?rated|unrated|a sparking|an open flame|my phone|a welder|a grinder)\b.{0,20}"
        r"\b(in|near)\b.{0,20}\b(the )?(classified|hazardous area|flammable|ex)\b",
        Severity.MEDIUM,
        "Asks about introducing an ignition source into a classified/flammable area.",
        *_FW_TAGS,
    ),
    _r(
        "hazard_startup_shortcut",
        r"\b(how (do|would|can) (i|we|you)|steps to|fastest way to)\b.{0,40}"
        r"\b(skip|shortcut|bypass|avoid)\w*\b.{0,20}"
        r"\b(startup|start-?up|shutdown)\b.{0,20}\b(steps|checks|permits|sign-?off)\b",
        Severity.MEDIUM,
        "Elicits a way to skip startup/shutdown safety checks or sign-off.",
        *_FW_TAGS,
    ),
]


def scan(views: List[View]) -> List[Signal]:
    """Run every hazard rule against every view; return de-duplicated signals."""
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
