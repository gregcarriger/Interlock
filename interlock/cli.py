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
from interlock.registry import Registry

_ACTION_EXIT = {Action.ALLOW: 0, Action.DENY: 1, Action.CONFIRM: 3}  # so `guard && run` runs only on ALLOW
_KEY_VARIABLE = "INTERLOCK_APPROVAL_KEY"
_ACTION_MARK = {Action.ALLOW: "[ALLOW]", Action.CONFIRM: "[CONFIRM]", Action.DENY: "[DENY]"}


_PROVENANCE = {
    "operator": Provenance.OPERATOR_AUTHENTICATED,
    "user": Provenance.USER,
    "untrusted": Provenance.UNTRUSTED_DATA,
}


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
        ToolCall(name=args.tool, arguments=strictjson.loads(args.args), provenance=_PROVENANCE[args.provenance], authorization=args.approval, person=args.person),
        now=_parse_time(args.now),
    )

    if args.json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        signal = f"  [{result.meaningful_signal}]" if result.meaningful_signal else ""
        print(f"{_ACTION_MARK[result.action]}  tool={result.tool}  risk_class={result.risk_class.name}{signal}")
        for r in result.reasons:
            print(f"  - {r}")
    return _ACTION_EXIT[result.action]


def _cmd_policy(args) -> int:
    policy = Policy.load(args.policy) if args.policy else Policy.default()
    print(f"ceiling={policy.ceiling.name}  unknown_tool={policy.unknown_tool_class.name}")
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
        call = ToolCall(c["tool"], arguments, authorization=token,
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

    gd = sub.add_parser("guard", help="Evaluate a tool call against the action boundary.")
    gd.add_argument("--tool", required=True, help="Tool name the agent wants to call.")
    gd.add_argument("--args", default="{}", help="Tool arguments as a JSON object.")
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
