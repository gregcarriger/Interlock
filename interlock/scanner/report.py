"""Turns Findings + BehaviorSignals into a report a reviewer can act on."""

from __future__ import annotations

from typing import List

from interlock.scanner.behavior import BehaviorSignal
from interlock.scanner.scan import Finding


def build_report(findings: List[Finding], behavior_signals: List[BehaviorSignal]) -> dict:
    findings_sorted = sorted(findings, key=lambda f: f.verdict.risk_score, reverse=True)
    return {
        "summary": {
            "events_flagged": len(findings),
            "behavior_signals": len(behavior_signals),
        },
        "findings": [f.to_dict() for f in findings_sorted],
        "behavior_signals": [s.to_dict() for s in behavior_signals],
    }


def render_text(report: dict) -> str:
    lines: List[str] = []
    lines.append("Interlock — retrospective scan report")
    lines.append("=" * 44)
    lines.append(
        f"flagged events: {report['summary']['events_flagged']}   "
        f"behavior signals: {report['summary']['behavior_signals']}"
    )
    if report["findings"]:
        lines.append("\nFindings (highest risk first):")
        for f in report["findings"]:
            lines.append(
                f"  [{f['decision']}] {f['event_id']}  user={f['user']}  "
                f"provenance={f['provenance']}  field={f['field']}"
            )
            for tag in f["owasp_tags"]:
                lines.append(f"      OWASP: {tag}")
            for tag in f["atlas_tags"]:
                lines.append(f"      ATLAS: {tag}")
    if report["behavior_signals"]:
        lines.append("\nBehavioral signals:")
        for s in report["behavior_signals"]:
            lines.append(f"  [{s['rule']}] {s['user']}: {s['description']}")
    if not report["findings"] and not report["behavior_signals"]:
        lines.append("\nNo findings.")
    return "\n".join(lines)
