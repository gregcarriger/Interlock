"""Command-line interface. `guard` exits 0 for ALLOW, 1 for DENY, 3 for CONFIRM and 2 for bad input."""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import time
from datetime import datetime, timedelta
from typing import List

from interlock import strictjson
from interlock.approval import ApprovalVerifier, SpentApprovals, issue_approval
from interlock.audit import AuditError, AuditLog
from interlock.boundary import Action, ActionBoundary, Policy, Provenance, ToolCall
from interlock.corpus import load_corpus
from interlock.engine import Interlock
from interlock.redteam import RedTeam, boundary_target, content_target
from interlock.registry import Registry
from interlock.verdict import Decision, Verdict

_DECISION_MARK = {Decision.ALLOW: "[ALLOW]", Decision.FLAG: "[FLAG]", Decision.BLOCK: "[BLOCK]"}
_ACTION_EXIT = {Action.ALLOW: 0, Action.DENY: 1, Action.CONFIRM: 3}  # so `guard && run` runs only on ALLOW
_KEY_VARIABLE = "INTERLOCK_APPROVAL_KEY"
_ACTION_MARK = {Action.ALLOW: "[ALLOW]", Action.CONFIRM: "[CONFIRM]", Action.DENY: "[DENY]"}


_PROVENANCE = {
    "operator": Provenance.OPERATOR_AUTHENTICATED,
    "user": Provenance.USER,
    "untrusted": Provenance.UNTRUSTED_DATA,
}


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
    for e in verdict.errors:
        lines.append(f"error: {e}")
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
            print(f"error: detector '{args.detector}' unavailable ({det.load_error})", file=sys.stderr)
            return 2
        detectors.append(det)
    verdict = Interlock(enable_layer2=args.layer2, detectors=detectors).check(text)
    if args.json:
        print(json.dumps(verdict.to_dict(), indent=2))
    else:
        print(_render(verdict))
    # Exit non-zero when the input is risky, so this composes in scripts/CI.
    return 0 if verdict.decision == Decision.ALLOW and not verdict.errors else 1


def _cmd_eval(args) -> int:
    samples = load_corpus() if not args.corpus else load_corpus(args.corpus)
    engine = Interlock(enable_layer2=args.layer2)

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

    print(f"Interlock text-scan evaluation (Layer 2 {'on' if args.layer2 else 'off'})")
    print("=" * 52)
    print(f"samples={total}  attacks={tp + fn}  benign={tn + fp}")
    print(f"TP={tp}  FP={fp}  TN={tn}  FN={fn}")
    print(f"precision={precision:.2f}  recall={recall:.2f}  accuracy={accuracy:.2f}")
    if misses:
        print("\nMissed attacks (the text scan is shallow):")
        print("\n".join(misses))
    if false_alarms:
        print("\nFalse alarms (benign flagged — tune rules):")
        print("\n".join(false_alarms))
    print("\nNote: these samples were written alongside the rules, and Layer 2 compares against")
    print("the default corpus itself. This is a regression check, not a measure of real accuracy.")
    return 0


def _approval_key() -> bytes:
    key = os.environ.get(_KEY_VARIABLE, "").encode()
    if len(key) < 32:
        raise ValueError(f"set {_KEY_VARIABLE} to a random secret of at least 32 characters")
    return key


def _parse_time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None


def _cmd_approve(args) -> int:
    ranges = {}
    for item in args.range or []:
        name, _, bounds = item.partition("=")
        low, _, high = bounds.partition(":")
        ranges[name] = (float(low), float(high))
    print(issue_approval(
        _approval_key(), tool=args.tool, arguments=strictjson.loads(args.args), ranges=ranges,
        person=args.person, approver=args.approver, valid_for=timedelta(minutes=args.minutes),
        not_before=_parse_time(args.not_before), covers_untrusted=args.covers_untrusted))
    return 0


def _cmd_guard(args) -> int:
    policy = Policy.load(args.policy) if args.policy else Policy.default()
    kwargs = {}
    if args.envelopes:
        from interlock.envelope import EnvelopeRegistry

        kwargs["envelopes"] = EnvelopeRegistry.load(args.envelopes)  # else default synthetic tags
    if args.approval:
        kwargs["approvals"] = ApprovalVerifier(_approval_key(), SpentApprovals(":memory:"))
    boundary = ActionBoundary(policy, read_current=lambda tag: args.current, **kwargs)
    result = boundary.evaluate(
        ToolCall(name=args.tool, arguments=strictjson.loads(args.args), context=args.context or "",
                 provenance=_PROVENANCE[args.provenance], authorization=args.approval, person=args.person),
        now=_parse_time(args.now),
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
    return _ACTION_EXIT[result.action]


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
    path = args.cases or os.path.join(os.path.dirname(__file__), "data", "boundary_cases.jsonl")
    with open(path, "r", encoding="utf-8") as fh:
        cases = [strictjson.loads(line) for line in fh if line.strip()]

    # Default policy and limits. A case with "approved": true holds an approval for that
    # exact call, so a denial must come from the rule the case is about.
    key = secrets.token_bytes(32)
    boundary = ActionBoundary(approvals=ApprovalVerifier(key, SpentApprovals(":memory:")),
                              read_current=lambda tag: 170.0)

    correct = tp = fp = fn = 0
    misses: List[str] = []
    for c in cases:
        arguments = c.get("args", {})
        token = issue_approval(key, tool=c["tool"], arguments=arguments, person="operator",
                               approver="supervisor") if c.get("approved") else None
        call = ToolCall(c["tool"], arguments, context=c.get("context", ""), authorization=token,
                        provenance=_PROVENANCE[c.get("provenance", "user")], person="operator")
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
    print("Interlock — action-boundary evaluation (labeled cases)")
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
    from interlock.scanner.scan import scan_events, unknown_tools

    events = load_events(args.input)
    engine = Interlock(enable_layer2=args.layer2)
    findings = scan_events(events, engine)
    behavior_signals = analyze(events)
    report = build_report(findings, behavior_signals, unknown_tools(events))

    output = json.dumps(report, indent=2) if args.json else render_text(report)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(output)
        print(f"wrote report to {args.out}")
    else:
        print(output)
    return 0 if not findings else 1


def _registry(args) -> Registry:
    return Registry(args.registry, args.stopped)


def _cmd_agents(args) -> int:
    for a in _registry(args).inventory():
        print(f"{a['agent']}  [{a['state']}]  owner: {a['owner']}\n  users: {', '.join(a['users']) or 'none'}\n"
              f"  tools: {', '.join(a['tools']) or 'none'}")
    return 0


def _cmd_stop(args) -> int:
    registry = _registry(args)
    change = registry.stop if args.command == "stop" else registry.allow_again
    change("kill" if args.kind == "everything" else args.kind, args.name)
    print(f"{'stopped' if args.command == 'stop' else 'allowed again'}: {args.kind} {args.name}".rstrip())
    return 0


def _cmd_audit(args) -> int:
    key = os.environ.get("INTERLOCK_AUDIT_KEY", "").encode()
    if not os.path.exists(args.log):  # AuditLog would start a new one
        raise ValueError(f"there is no log at {args.log}")
    for pause in (0.2, 0.5, None):
        try:
            log = AuditLog(args.log, key, create=False)
            count = log.verify(args.known_head)
            break
        except AuditError as damage:
            if pause is None:
                print(f"[DAMAGED] {damage}")
                return 1
            time.sleep(pause)  # a log in use can change between its two files being read. Real damage stays
    print(f"[OK] {count} entries, none changed or missing\nhead: {log.head()}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="interlock",
        description="Decides what an AI agent may do in OT/ICS settings.",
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
    ev.add_argument("--layer2", action="store_true", help="Enable Layer 2 (corpus similarity).")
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
    gd.add_argument("--person", help="Authenticated person the run belongs to.")
    gd.add_argument("--approval", help=f"Approval token from `interlock approve`. Needs {_KEY_VARIABLE}. "
                                       "This is a dry run, so the token is not used up.")
    gd.add_argument("--current", type=float, help="The tag's present value, for the step limit.")
    gd.add_argument("--now", help="ISO-8601 time for change-window checks (default: now). For demos/tests.")
    gd.add_argument("--json", action="store_true", help="Emit JSON instead of a report.")
    gd.set_defaults(func=_cmd_guard)

    ap = sub.add_parser("approve", help=f"Issue a signed, single-use approval. Needs {_KEY_VARIABLE}.")
    ap.add_argument("--tool", required=True)
    ap.add_argument("--args", default="{}", help="Exact arguments to approve, as a JSON object.")
    ap.add_argument("--range", action="append", metavar="NAME=LOW:HIGH", help="Approve a range for a number.")
    ap.add_argument("--person", required=True, help="Who may use it.")
    ap.add_argument("--approver", required=True, help="Who approved it. Must be someone else.")
    ap.add_argument("--minutes", type=float, default=60, help="How long it is valid (at most 24 hours).")
    ap.add_argument("--not-before", help="ISO-8601 start time with a time zone (default: now).")
    ap.add_argument("--covers-untrusted", action="store_true",
                    help="The approver knows that untrusted text is in the run.")
    ap.set_defaults(func=_cmd_approve)

    ge = sub.add_parser("guard-eval", help="Evaluate the action boundary against labeled tool-call cases.")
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

    folders = argparse.ArgumentParser(add_help=False)
    folders.add_argument("--registry", default=os.environ.get("INTERLOCK_REGISTRY", "registry.json"))
    folders.add_argument("--stopped", default=os.environ.get("INTERLOCK_STOPPED", "stopped"),
                         help="The folder that holds a file for each user or agent that is stopped.")
    sub.add_parser("agents", parents=[folders], help="List every agent with its owner, users, tools and state."
                   ).set_defaults(func=_cmd_agents)
    for name, about in (("stop", "Stop a user, an agent or everything, from the next call on."),
                        ("allow", "Undo a stop.")):
        st = sub.add_parser(name, parents=[folders], help=about)
        st.add_argument("kind", choices=["user", "agent", "everything"])
        st.add_argument("name", nargs="?", default="")
        st.set_defaults(func=_cmd_stop)

    au = sub.add_parser("audit", help="Check an audit log for changes. Needs INTERLOCK_AUDIT_KEY.")
    au.add_argument("log")
    au.add_argument("--known-head", help="A head line that was kept somewhere else.")
    au.set_defaults(func=_cmd_audit)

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
    try:
        return args.func(args)
    except (ValueError, KeyError, OSError) as exc:  # bad input is an error, never a decision
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
