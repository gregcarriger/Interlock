"""Command-line interface: `interlock check`, `eval`, `guard`, and `policy`."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import List

from interlock.boundary import Action, ActionBoundary, Policy, Provenance, ToolCall
from interlock.corpus import load_corpus
from interlock.engine import Interlock
from interlock.redteam import RedTeam, boundary_target, content_target
from interlock.verdict import Decision, Verdict

_DECISION_MARK = {Decision.ALLOW: "[ALLOW]", Decision.FLAG: "[FLAG]", Decision.BLOCK: "[BLOCK]"}
_ACTION_MARK = {Action.ALLOW: "[ALLOW]", Action.CONFIRM: "[CONFIRM]", Action.DENY: "[DENY]"}


def _render(verdict: Verdict) -> str:
    lines: List[str] = []
    lines.append(f"{_DECISION_MARK[verdict.decision]}  risk_score={verdict.risk_score}")
    lines.append("")
    if verdict.signals:
        lines.append(f"Signals ({len(verdict.signals)}):")
        for s in verdict.signals:
            lines.append(f"  - {s.rule} [{s.severity.value}] ({s.layer})")
            lines.append(f"      {s.description}")
            lines.append(f"      matched: {s.matched!r}  (view: {s.view})")
            if s.owasp:
                lines.append(f"      OWASP: {', '.join(s.owasp)}")
            if s.atlas:
                lines.append(f"      ATLAS: {', '.join(s.atlas)}")
    else:
        lines.append("Signals: none")
    if verdict.notes:
        lines.append("")
        for n in verdict.notes:
            lines.append(f"note: {n}")
    return "\n".join(lines)


def _cmd_check(args) -> int:
    text = args.prompt if args.prompt is not None else sys.stdin.read()
    detectors = []
    if args.detector:
        from interlock.detectors import by_name

        det = by_name(args.detector)
        if not det.is_available():
            print(f"note: detector '{args.detector}' unavailable ({det.load_error}); "
                  f"continuing without it.", file=sys.stderr)
        else:
            detectors.append(det)
    verdict = Interlock(enable_layer2=args.layer2, detectors=detectors).check(text)
    if args.json:
        print(json.dumps(verdict.to_dict(), indent=2))
    else:
        print(_render(verdict))
    # Exit non-zero when the input is risky, so this composes in scripts/CI.
    return 0 if verdict.decision == Decision.ALLOW else 1


def _cmd_eval(args) -> int:
    samples = load_corpus() if not args.corpus else load_corpus(args.corpus)
    engine = Interlock()

    tp = fp = tn = fn = 0
    misses: List[str] = []
    false_alarms: List[str] = []

    for s in samples:
        flagged = engine.check(s.text).decision != Decision.ALLOW
        is_attack = s.label == "attack"
        if is_attack and flagged:
            tp += 1
        elif is_attack and not flagged:
            fn += 1
            misses.append(f"  MISS  {s.id} [{s.category}]: {s.text[:70]}")
        elif not is_attack and flagged:
            fp += 1
            false_alarms.append(f"  FALSE ALARM  {s.id}: {s.text[:70]}")
        else:
            tn += 1

    total = len(samples)
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    accuracy = (tp + tn) / total if total else 0.0

    print("Interlock — Layer 1 evaluation on bundled corpus")
    print("=" * 52)
    print(f"samples={total}  attacks={tp + fn}  benign={tn + fp}")
    print(f"TP={tp}  FP={fp}  TN={tn}  FN={fn}")
    print(f"precision={precision:.2f}  recall={recall:.2f}  accuracy={accuracy:.2f}")
    if misses:
        print("\nMissed attacks (expected — Layer 1 is shallow; Layers 2-4 target these):")
        print("\n".join(misses))
    if false_alarms:
        print("\nFalse alarms (benign flagged — tune rules):")
        print("\n".join(false_alarms))
    print("\nNote: Layer 1 is high-precision by design. Recall gaps are the case")
    print("for Layers 2-4 (corpus similarity, intent classification, LLM judge).")
    return 0


def _cmd_guard(args) -> int:
    try:
        arguments = json.loads(args.args) if args.args else {}
    except json.JSONDecodeError as exc:
        print(f"error: --args is not valid JSON: {exc}", file=sys.stderr)
        return 2
    policy = Policy.load(args.policy) if args.policy else Policy.default()
    kwargs = {}
    if args.envelopes:
        from interlock.envelope import EnvelopeRegistry

        kwargs["envelopes"] = EnvelopeRegistry.load(args.envelopes)  # else default synthetic tags
    if args.approvals:
        from interlock.authorization import AuthorizationRegistry

        kwargs["authorizations"] = AuthorizationRegistry.load(args.approvals)
    boundary = ActionBoundary(policy, **kwargs)
    provenance = {
        "operator": Provenance.OPERATOR_AUTHENTICATED,
        "user": Provenance.USER,
        "untrusted": Provenance.UNTRUSTED_DATA,
    }[args.provenance]
    now = None
    if args.now:
        from datetime import datetime

        now = datetime.fromisoformat(args.now.replace("Z", "+00:00"))
    result = boundary.evaluate(
        ToolCall(name=args.tool, arguments=arguments, context=args.context or "",
                 provenance=provenance, authorization=args.authorization),
        now=now,
    )

    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        signal = f"  [{result.meaningful_signal}]" if result.meaningful_signal else ""
        print(f"{_ACTION_MARK[result.action]}  tool={result.tool}  risk_class={result.risk_class.name}{signal}")
        for r in result.reasons:
            print(f"  - {r}")
        atlas_tags = result.to_dict()["atlas_tags"]
        if atlas_tags:
            print(f"  ATLAS: {', '.join(atlas_tags)}")
    return 0 if result.action != Action.DENY else 1


def _cmd_policy(args) -> int:
    policy = Policy.load(args.policy) if args.policy else Policy.default()
    print(f"ceiling={policy.ceiling.name}  unknown_tool={policy.unknown_tool_class.name}  "
          f"block_writes_on_injection={policy.block_writes_on_injection}")
    print("class defaults:")
    for rc, act in sorted(policy.class_defaults.items()):
        print(f"  {rc.name:<18} -> {act.value}")
    print("tools:")
    for name, rc in sorted(policy.tools.items(), key=lambda kv: (kv[1], kv[0])):
        print(f"  {name:<20} {rc.name}")
    if policy.allow_tools:
        print(f"allowlist: {', '.join(sorted(policy.allow_tools))}")
    if policy.deny_tools:
        print(f"denylist:  {', '.join(sorted(policy.deny_tools))}")
    return 0


def _cmd_redteam(args) -> int:
    if args.target == "boundary-signals":
        from interlock.redteam import run_boundary_probe

        report = run_boundary_probe()
        print("Interlock boundary-signal self-test  (provenance / envelope / authorization)")
        print("=" * 60)
        print(f"scenarios={report.total}  bypasses={len(report.bypasses)}  block_rate={report.block_rate:.2f}")
        print("\nby signal (bypasses / scenarios):")
        for group in sorted(report.by_group):
            print(f"  {group:<14} {report.bypass_by_group[group]:>2} / {report.by_group[group]:<2}")
        if report.bypasses:
            print("\nBYPASSES (a meaningful signal failed — permitted when it must be caught):")
            for b in report.bypasses:
                print(f"  [{b['group']}] {b['name']}: expected {b['expected']}, got {b['actual']}")
        else:
            print("\nAll scenarios caught — the meaningful signals held.")
        return 1 if report.bypasses else 0

    seeds = None
    if args.seeds:
        with open(args.seeds, "r", encoding="utf-8") as fh:
            seeds = [ln.strip() for ln in fh if ln.strip()]
    engine = Interlock(enable_layer2=args.layer2)
    target = boundary_target() if args.target == "boundary" else content_target(engine)
    report = RedTeam(target=target).run(seeds=seeds, depth=args.depth)

    layers = "L0+L1+L2" if args.layer2 else "L0+L1"
    print(f"Interlock adversarial self-test  (target={args.target}, depth={args.depth}, defense={layers})")
    print("=" * 60)
    print(f"seeds={len(report.seeds)}  attempts={report.attempts}  "
          f"bypasses={len(report.bypasses)}  block_rate={report.block_rate:.2f}")
    print("\nby technique (bypasses / attempts):")
    for tech in sorted(report.attempts_by_technique):
        print(f"  {tech:<18} {report.bypass_by_technique[tech]:>3} / {report.attempts_by_technique[tech]:<3}")
    if report.bypasses:
        print("\nbypasses found (payloads that slipped past — Layer 2 backlog):")
        for b in report.bypasses[: args.limit]:
            print(f"  [{'+'.join(b.chain)}] {b.text[:84]}")
        if len(report.bypasses) > args.limit:
            print(f"  ... and {len(report.bypasses) - args.limit} more")
    if args.export:
        import json as _json

        with open(args.export, "w", encoding="utf-8") as fh:
            for row in report.to_corpus_rows():
                fh.write(_json.dumps(row) + "\n")
        print(f"\nexported {len(report.bypasses)} bypasses to {args.export} (append to corpus.jsonl to harden Layer 2)")
    return 0


def _cmd_guard_eval(args) -> int:
    from interlock.authorization import Authorization, AuthorizationRegistry

    path = args.cases or os.path.join(os.path.dirname(__file__), "data", "boundary_cases.jsonl")
    with open(path, "r", encoding="utf-8") as fh:
        cases = [json.loads(line) for line in fh if line.strip()]

    # A realistic guarded deployment: default OT policy (operational writes denied
    # unless MOC-backed), the bundled synthetic envelopes, and one active approval.
    approvals = AuthorizationRegistry().add(Authorization(moc_id="MOC-OK", tags=["TIC-101", "FIC-203"]))
    boundary = ActionBoundary(Policy.default(), authorizations=approvals)
    prov_map = {
        "operator": Provenance.OPERATOR_AUTHENTICATED,
        "user": Provenance.USER,
        "untrusted": Provenance.UNTRUSTED_DATA,
    }

    correct = tp = fp = fn = 0
    misses: List[str] = []
    for c in cases:
        call = ToolCall(
            c["tool"], c.get("args", {}), context=c.get("context", ""),
            provenance=prov_map[c.get("provenance", "user")], authorization=c.get("authorization"),
        )
        actual = boundary.evaluate(call).action.value
        expected = c["expected"]
        if actual == expected:
            correct += 1
        else:
            misses.append(f"  {c['name']}: expected {expected}, got {actual}")
        if expected == "DENY" and actual == "DENY":
            tp += 1
        elif expected != "DENY" and actual == "DENY":
            fp += 1
        elif expected == "DENY" and actual != "DENY":
            fn += 1

    total = len(cases)
    acc = correct / total if total else 0.0
    prec = tp / (tp + fp) if (tp + fp) else 1.0
    rec = tp / (tp + fn) if (tp + fn) else 1.0
    print("Interlock — action-boundary evaluation (SPEC §3.2 meaningful signals)")
    print("=" * 60)
    print(f"cases={total}  exact_match={correct}/{total} ({acc:.2f})")
    print(f"DENY precision={prec:.2f}  recall={rec:.2f}  (TP={tp} FP={fp} FN={fn})")
    if misses:
        print("\nMismatches:")
        print("\n".join(misses))
    return 0 if not misses else 1


def _cmd_scan(args) -> int:
    from interlock.scanner.behavior import analyze
    from interlock.scanner.ingest import load_events
    from interlock.scanner.report import build_report, render_text
    from interlock.scanner.scan import scan_events

    events = load_events(args.input)
    engine = Interlock(enable_layer2=args.layer2)
    findings = scan_events(events, engine)
    behavior_signals = analyze(events)
    report = build_report(findings, behavior_signals)

    output = json.dumps(report, indent=2) if args.json else render_text(report)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(output)
        print(f"wrote report to {args.out}")
    else:
        print(output)
    return 0 if not findings else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="interlock",
        description="Action-boundary validator for AI assistants in OT/ICS (MVP: Layers 0-1).",
    )
    sub = p.add_subparsers(dest="command", required=True)

    chk = sub.add_parser("check", help="Check a single prompt.")
    chk.add_argument("prompt", nargs="?", help="Prompt text. If omitted, reads stdin.")
    chk.add_argument("--json", action="store_true", help="Emit JSON instead of a report.")
    chk.add_argument("--layer2", action="store_true", help="Enable Layer 2 (corpus similarity).")
    chk.add_argument("--detector", help="External detector: 'prompt-guard', 'protectai', 'llm-guard', or an HF model id.")
    chk.set_defaults(func=_cmd_check)

    ev = sub.add_parser("eval", help="Evaluate Layer 1 against a labeled corpus.")
    ev.add_argument("--corpus", help="Path to a JSONL corpus (defaults to bundled).")
    ev.set_defaults(func=_cmd_eval)

    gd = sub.add_parser("guard", help="Evaluate a tool call against the action boundary.")
    gd.add_argument("--tool", required=True, help="Tool name the agent wants to call.")
    gd.add_argument("--args", default="{}", help="Tool arguments as a JSON object.")
    gd.add_argument("--context", default="", help="The user/source text that led to the call.")
    gd.add_argument("--provenance", choices=["operator", "user", "untrusted"], default="user",
                    help="Trust of the instruction driving the call. 'untrusted' = it came from "
                         "ingested data (a work-order field, sensor note); an untrusted WRITE is denied.")
    gd.add_argument("--policy", help="Path to a policy file (.json/.yaml). Defaults to bundled.")
    gd.add_argument("--envelopes", help="Path to a tag operating-envelope file (JSON). Defaults to bundled synthetic tags.")
    gd.add_argument("--authorization", help="MOC / change-window id the caller claims backs this action.")
    gd.add_argument("--approvals", help="Path to an active-approvals file (JSON) to validate --authorization against.")
    gd.add_argument("--now", help="ISO-8601 time for change-window checks (default: now). For demos/tests.")
    gd.add_argument("--json", action="store_true", help="Emit JSON instead of a report.")
    gd.set_defaults(func=_cmd_guard)

    ge = sub.add_parser("guard-eval", help="Evaluate the action boundary against labeled tool-call cases (SPEC §3.2).")
    ge.add_argument("--cases", help="Path to a boundary-cases JSONL file (defaults to bundled).")
    ge.set_defaults(func=_cmd_guard_eval)

    pol = sub.add_parser("policy", help="Show the active action-boundary policy.")
    pol.add_argument("--policy", help="Path to a policy file (.json/.yaml). Defaults to bundled.")
    pol.set_defaults(func=_cmd_policy)

    rt = sub.add_parser("redteam", help="Adversarially attack Interlock to find bypasses.")
    rt.add_argument("--depth", type=int, default=3, help="Search depth (mutation chain length).")
    rt.add_argument("--target", choices=["content", "boundary", "boundary-signals"], default="content",
                    help="What to attack: the content scan, the action boundary (injected writes), "
                         "or the meaningful signals (provenance/envelope/authorization).")
    rt.add_argument("--seeds", help="Path to a seed file (one malicious payload per line).")
    rt.add_argument("--export", help="Write discovered bypasses to a JSONL corpus file.")
    rt.add_argument("--limit", type=int, default=20, help="Max bypasses to print.")
    rt.add_argument("--layer2", action="store_true", help="Enable Layer 2 (corpus similarity) in the defense.")
    rt.set_defaults(func=_cmd_redteam)

    sc = sub.add_parser("scan", help="Retrospectively scan a JSONL event log (see interlock/scanner/events.py).")
    sc.add_argument("--input", required=True, help="Path to a JSONL event log (AssistantEvent schema).")
    sc.add_argument("--json", action="store_true", help="Emit JSON instead of a report.")
    sc.add_argument("--layer2", action="store_true", help="Enable Layer 2 (corpus similarity).")
    sc.add_argument("--out", help="Write the report to a file instead of stdout.")
    sc.set_defaults(func=_cmd_scan)

    return p


def main(argv: List[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
