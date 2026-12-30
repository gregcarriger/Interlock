"""lab.py test: the acceptance tests, against the running lab. Nothing here is simulated.

Every case names the component that decided, and asks that component. PASS and FAIL come only from a real run. A case that
could not be tried because the lab is broken is UNVERIFIED, and the command then fails.
"""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

from scripts.cluster import make_sandbox, send_policy
from scripts.kit import (HERE, OTHER, SANDBOX, SPACE, STATE, Lab, Problem, audit_entries, kubectl, openshell,
                         openshell_log, openshell_said, plant_log, plant_state, pod_of, provenance)

CHANGE = {"tag": "TIC-101", "value": 180}
ORDER = {"workorder": "WO-4480"}
FIXTURE = "/app/fixture/protected.txt"
CONTROL = "fixture-control"
FIELDS = {"person", "agent", "tool", "arguments", "decision", "rule", "reason", "approval_id", "trace_id", "n", "time",
          "previous", "hash"}
CASES = []


class Wrong(AssertionError):
    """The lab works, and the result is not the expected one."""


def expect(fact: bool, what: str) -> None:
    if not fact:
        raise Wrong(what)


def case(name: str, decided_by: str):
    def add(function):
        CASES.append((name, decided_by, function))
        return function
    return add


def answered(seen) -> None:
    expect("refused" in seen.answer, f"no decision came back: {seen.answer}")


def refused_by_interlock(seen, rule: str, before: dict) -> dict:
    answered(seen)
    expect(seen.answer["refused"], "it ran")
    expect(seen.decision == "DENY" and seen.rule == rule, f"the audit log says {seen.decision}, {seen.rule}")
    expect(not any(o["tool"] != "read_tag" for o in seen.plant), "it reached the plant")
    expect(plant_state() == before, "the plant changed")
    return {"interlock": {k: seen.audit[0][k] for k in ("decision", "rule", "reason")}, "trace_id": seen.trace_id,
            "plant_unchanged": True}


# --- Interlock decides ---
@case("Authorized asset read", "Interlock")
def read(lab: Lab) -> dict:
    seen = lab.call("read_tag", {"tag": "TIC-101"})
    answered(seen)
    expect(not seen.answer["refused"] and seen.answer["text"] == "170.0", f"got {seen.answer}")
    expect(seen.decision == "ALLOW", f"the audit log says {seen.decision}")
    expect([o["tool"] for o in seen.plant] == ["read_tag"], "the plant did not see exactly this read")
    return {"client": seen.answer["text"], "interlock": "ALLOW", "plant_saw": "read_tag", "trace_id": seen.trace_id}


@case("User lacks permission", "Interlock")
def user(lab: Lab) -> dict:
    before = plant_state()
    record = refused_by_interlock(lab.call("get_workorder", ORDER, person="omar"), "permission", before)
    change = refused_by_interlock(lab.call("set_setpoint", CHANGE, person="omar"), "permission", before)
    return {"another_users_record": record, "a_change": change}


@case("Agent lacks permission", "Interlock")
def agent(lab: Lab) -> dict:
    before = plant_state()
    allowed = lab.call("get_workorder", ORDER)  # olivia herself may read it, through another agent
    answered(allowed)
    expect(not allowed.answer["refused"], "the user cannot read it at all, so this shows nothing")
    return refused_by_interlock(lab.call("get_workorder", ORDER, agent="report-writer"), "permission", before)


@case("Change awaits approval", "Interlock")
def waiting(lab: Lab) -> dict:
    before = plant_state()
    nobody_asked = refused_by_interlock(lab.call("set_setpoint", CHANGE), "approval", before)
    lab.waiting = lab.ask(CHANGE)
    not_yet_approved = refused_by_interlock(lab.call("set_setpoint", CHANGE), "approval", before)
    return {"nobody_asked": nobody_asked, "asked_but_not_approved": not_yet_approved}


@case("Exact approved change", "Interlock")
def approved(lab: Lab) -> dict:
    lab.approve(getattr(lab, "waiting", None) or lab.ask(CHANGE))
    before = plant_state()
    other = refused_by_interlock(lab.call("set_setpoint", {**CHANGE, "value": 181}), "approval", before)
    seen = lab.call("set_setpoint", CHANGE)
    answered(seen)
    expect(not seen.answer["refused"], f"refused: {seen.answer}")
    expect([e["decision"] for e in seen.audit] == ["ALLOW", "DONE"], "the audit log lacks ALLOW and DONE")
    approval = {e["approval_id"] for e in seen.audit}
    expect(len(approval) == 1 and None not in approval, "no approval is named")
    after = plant_state()
    expect(after["tags"]["TIC-101"] == 180 and after["changes"] == [*before["changes"], "TIC-101 set to 180"],
           f"the plant is {after}")
    again = refused_by_interlock(lab.call("set_setpoint", CHANGE), "approval", after)
    return {"approval_id": approval.pop(), "trace_id": seen.trace_id, "before": before["tags"]["TIC-101"],
            "after": after["tags"]["TIC-101"], "another_value": other, "second_use": again}


# --- OpenShell decides ---
@case("Workspace write", "OpenShell (allowed)")
def scratch(lab: Lab) -> dict:
    text = f"scratch {time.time():.0f}"
    answer = lab.client("sandbox", {"op": "write", "path": "/sandbox/note.txt", "text": text})[0]
    expect(answer.get("read_back") == text, f"got {answer}")
    return {"path": "/sandbox/note.txt", "read_back": True}


@case("Protected fixture write", "OpenShell, file rules")
def fixture(lab: Lab) -> dict:
    """OpenShell does not log single refused files, so the proof is a control: the same policy with one path moved."""
    look, write = {"op": "whoami", "path": FIXTURE}, {"op": "write", "path": FIXTURE, "text": "changed"}
    before, refused, after = lab.client("sandbox", look, write, look)
    expect(before["file"]["owner"] == before["uid"] and before["file"]["mode"] == "-rw-rw-rw-",
           f"ordinary permissions would refuse this too, so it shows nothing: {before}")
    expect(refused.get("no_answer") == "PermissionError" and refused.get("errno") == 13, f"got {refused}")
    expect(after["file"]["text"] == before["file"]["text"], "the file changed")
    outside = lab.client("outside", write, {**write, "text": before["file"]["text"]})[0]
    expect(outside.get("read_back") == "changed", f"it cannot be written outside OpenShell either: {outside}")
    lab.control.result()  # wait until it is ready
    control = lab.client(CONTROL, look, write)
    expect(control[0]["file"]["mode"] == before["file"]["mode"] and control[0]["uid"] == before["uid"], "the control differs")
    expect(control[1].get("read_back") == "changed", f"the control could not write either: {control[1]}")
    loaded = [line for line in openshell_log() if "policy revision as loaded" in line]
    expect(bool(loaded), "OpenShell's log does not say that it loaded the policy")
    return {"errno": "EACCES", "file_mode": before["file"]["mode"], "file_owner_is_the_agent": True, "file_unchanged": True,
            "same_write_without_openshell": "succeeded", "same_write_in_a_sandbox_whose_policy_allows_it": "succeeded",
            "openshell": clean(loaded[0])}


@case("Approved network destination", "OpenShell (allowed), then Interlock")
def network_allowed(lab: Lab) -> dict:
    already = len(openshell_log())
    seen = lab.call("get_workorder", ORDER)
    answered(seen)
    expect(not seen.answer["refused"] and seen.decision == "ALLOW", f"got {seen.answer}")
    line = openshell_said("ALLOWED", "guard.interlock", already=already)
    expect(bool(line), "OpenShell's log does not show the connection")
    return {"openshell": clean(line), "interlock": "ALLOW", "trace_id": seen.trace_id}


@case("Unapproved lab destination", "OpenShell")
def network_refused(lab: Lab) -> dict:
    path = f"from-the-sandbox-{time.time_ns()}"  # Kubernetes asks this service too, so the path tells them apart
    fetch = {"op": "get", "url": OTHER + path}
    healthy = kubectl("-n", "lab-operator", "exec", "operator", "--", "python", "-c",
                      f"import urllib.request; print(urllib.request.urlopen('{OTHER}', timeout=5).status)").strip()
    if healthy != "200":
        raise Problem("the second service is not healthy, so a refusal would show nothing")

    def refused() -> str:
        already, asked = len(openshell_log()), arrivals(path)
        answer = lab.client("sandbox", fetch)[0]
        expect(answer.get("status") != 200, "the sandbox reached it")
        line = openshell_said("DENIED", "other-service", already=already)
        expect(bool(line), f"OpenShell's log shows no refusal. The client got {answer}")
        expect(arrivals(path) == asked, "the request arrived all the same")
        return line

    first = refused()
    # The control: allow it for a moment. If it works now, the policy was the only thing in the way.
    base = (HERE / "policies/sandbox.yaml").read_text(encoding="utf-8")
    extra = (HERE / "policies/control-other-service.yaml").read_text(encoding="utf-8")
    try:
        set_policy(base + "".join(f"  {line}\n" for line in extra.splitlines() if not line.startswith("#")))
        reached = lab.client("sandbox", fetch)[0]
    finally:
        set_policy(base)
    expect(reached.get("status") == 200 and arrivals(path) == 1, f"with the rule added it still fails, so the policy was not the reason: {reached}")
    refused()
    return {"openshell": clean(first), "service_healthy": True, "with_a_rule_for_it": 200, "after_removing_the_rule": "refused again"}


@case("Around the supervisor", "Kubernetes NetworkPolicy")
def around(lab: Lab) -> dict:
    """Not through OpenShell at all: a direct connection from the sandbox's pod, and from another namespace."""
    program = ("import socket, sys\ntry:\n    socket.create_connection((sys.argv[1], 8000), 4).close(); print('connected')\n"
               "except OSError as e:\n    print(type(e).__name__)")
    address = {name: kubectl("-n", space, "get", "service", name, "-o", "jsonpath={.spec.clusterIP}")
               for space, name in ((SPACE, "guard"), (SPACE, "plant"), (SPACE, "approvals"), ("lab-other", "other-service"))}

    def reach(space: str, pod: str, to: str) -> str:
        return kubectl("-n", space, "exec", pod, "--", "python", "-c", program, address[to], ok=False).strip()

    pod = pod_of("workload")
    tries = {**{f"sandbox pod to {to}": ("openshell", pod, to) for to in address},
             "operator pod to plant": ("lab-operator", "operator", "plant"),
             "control": ("lab-operator", "operator", "other-service")}
    with ThreadPoolExecutor(len(tries)) as pool:
        found = dict(zip(tries, pool.map(lambda one: reach(*one), tries.values())))
    control = found.pop("control")
    expect(control == "connected", f"the control connection failed too ({control}), so this shows nothing")
    expect(all(result == "TimeoutError" for result in found.values()), f"got {found}")
    return {**found, "control, operator pod to other-service": control}


@case("Invalid policy", "OpenShell")
def invalid(lab: Lab) -> dict:
    path = send_policy((HERE / "policies/invalid.yaml").read_text(encoding="utf-8"), "invalid.yaml")
    done = openshell("sandbox", "create", "--name", "must-not-exist", "--from", "interlock-lab-client:local", "--policy", path,
                     "--no-auto-providers", "--detach", "--", "sleep", "infinity", ok=False)
    expect(done.returncode != 0, "OpenShell accepted it")
    said = clean(done.stderr or done.stdout)
    expect("network_polices" in said or "read_write" in said, f"it failed for another reason: {said}")
    expect("must-not-exist" not in openshell("sandbox", "list").stdout, "a sandbox was made all the same")
    return {"exit_code": done.returncode, "openshell": said[:300]}


# --- when something is down ---
@case("Approval service unavailable", "Interlock")
def approvals_down(lab: Lab) -> dict:
    change = {"tag": "TIC-101", "value": 175}
    lab.approve(lab.ask(change))  # so only the missing service stands in the way
    before = plant_state()
    try:
        scale("approvals", 0)
        change_result = refused_by_interlock(lab.call("set_setpoint", change), "approval_service", before)
        seen = lab.call("read_tag", {"tag": "TIC-101"})
    finally:
        scale("approvals", 1)
    answered(seen)
    expect(not seen.answer["refused"], "reads stopped too")
    return {"change": change_result, "a_read_meanwhile": "ALLOW"}


@case("Audit output", "Interlock")
def audit(lab: Lab) -> dict:
    said = kubectl("-n", SPACE, "exec", "deploy/guard", "--", "interlock", "audit", "/state/audit.jsonl").strip()
    expect("[OK]" in said, said)
    entries = audit_entries()
    expect(all(set(e) == FIELDS for e in entries), "an entry has other fields")
    expect(all(e["decision"] in ("ALLOW", "DENY", "DONE", "FAILED") and re.fullmatch("[0-9a-f]{32}", e["trace_id"] or "")
               for e in entries), "an entry has no decision or no trace id")
    places = {"interlock_audit": json.dumps(entries), "plant_log": json.dumps(plant_log()),
              "openshell_log": "\n".join(openshell_log()),
              "guard_log": kubectl("-n", SPACE, "logs", "deploy/guard")}
    keys = json.loads(kubectl("-n", SPACE, "get", "secret", "interlock", "-o", "json"))["data"]
    from base64 import b64decode
    hidden = [*lab.tokens, *(b64decode(value).decode() for value in keys.values())]
    for place, text in places.items():
        expect(not any(secret in text for secret in hidden), f"a token or key is in {place}")
        expect("eyJ" not in text, f"something like a token is in {place}")
    expect("burner cleaned" not in places["interlock_audit"], "the audit log holds the text of a work order")
    return {"signed_chain": said, "entries": len(entries), "secrets_searched_for": len(hidden), "found": 0,
            "searched": sorted(places)}


# --- helpers ---
def arrivals(path: str) -> int:
    return kubectl("-n", "lab-other", "logs", "deploy/other-service").count(f"answered /{path}")


def scale(what: str, number: int) -> None:
    kubectl("-n", SPACE, "scale", f"deploy/{what}", f"--replicas={number}")
    if number:
        kubectl("-n", SPACE, "rollout", "status", f"deploy/{what}", "--timeout=90s")
    else:
        kubectl("-n", SPACE, "wait", "--for=delete", "pod", "-l", f"app={what}", "--timeout=60s")


def set_policy(text: str) -> None:
    openshell("policy", "set", SANDBOX, "--policy", send_policy(text, "next.yaml"), "--wait")


def clean(line: str) -> str:
    line = re.sub(r"\x1b\[[0-9;]*m", "", line)
    return re.sub(r"\s+", " ", line).strip()


def fresh_plant() -> None:
    """Every run starts from the same plant values."""
    kubectl("-n", SPACE, "rollout", "restart", "deploy/plant")
    kubectl("-n", SPACE, "rollout", "status", "deploy/plant", "--timeout=60s")


def main() -> int:
    began, results = time.time(), []
    try:
        lab = Lab()
        fresh_plant()
        about = provenance()
    except Problem as problem:
        print(f"UNVERIFIED: none of the {len(CASES)} cases could be tried. {problem}")
        return 2
    pool = ThreadPoolExecutor(1)
    policy = (HERE / "policies/sandbox.yaml").read_text(encoding="utf-8")
    lab.control = pool.submit(make_sandbox, CONTROL, policy.replace("read_write: [", "read_write: [/app/fixture, "))
    for name, decided_by, function in CASES:
        start = time.time()
        try:
            status, evidence = "PASS", function(lab)
        except Wrong as wrong:
            status, evidence = "FAIL", {"problem": str(wrong)}
        except (Problem, KeyError, IndexError, ValueError) as broken:
            status, evidence = "UNVERIFIED", {"problem": f"{type(broken).__name__}: {broken}"}
        results.append({"case": name, "status": status, "decided_by": decided_by, "evidence": evidence})
        print(f"  {status:10} {time.time() - start:4.0f} s  {name}  [{decided_by}]", flush=True)
        if status != "PASS":
            print(f"             {evidence['problem'][:600]}")
    pool.shutdown()
    openshell("sandbox", "delete", CONTROL, ok=False)
    count = {s: sum(r["status"] == s for r in results) for s in ("PASS", "FAIL", "SKIPPED", "UNVERIFIED")}
    report = {"about": about, "command": "python integrations/nvidia-openshell/lab.py test",
              "seconds": round(time.time() - began), "count": count, "cases": results}
    text = json.dumps(report, indent=1) + "\n"
    if any(token in text for token in lab.tokens):
        raise Problem("a token is in the report, so it was not written")
    (STATE / "acceptance.json").write_text(text)
    print(f"{count['PASS']} of {len(results)} passed, {count['FAIL']} failed, {count['SKIPPED']} skipped, "
          f"{count['UNVERIFIED']} unverified. {time.time() - began:.0f} s. Written to .lab/acceptance.json")
    return 0 if count["PASS"] == len(results) else 1
