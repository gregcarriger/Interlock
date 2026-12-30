"""Shared parts: running commands in the lab cluster, and asking each component what it saw."""

import json
import os
import secrets
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parents[1]
STATE = HERE / ".lab"
VERSIONS = json.loads((HERE / "versions.json").read_text(encoding="utf-8"))
CLUSTER, SPACE, SANDBOX = "interlock-openshell", "interlock", "plant-agent"
GUARD = "http://guard.interlock.svc.cluster.local:8000/mcp"
APPROVALS = "http://approvals:8000"
OTHER = "http://other-service.lab-other.svc.cluster.local:8000/"
ENV = {**os.environ, "KUBECONFIG": str(STATE / "kubeconfig")}  # your own kubectl settings are never read or changed


class Problem(RuntimeError):
    """The lab itself is broken. Never the same as a refusal."""


def sh(*command: str, stdin: str = "", ok: bool = True, seconds: float = 300) -> subprocess.CompletedProcess:
    try:
        done = subprocess.run(command, input=stdin, capture_output=True, text=True, env=ENV, cwd=REPO, timeout=seconds)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Problem(f"{command[0]}: {type(exc).__name__}") from exc
    if ok and done.returncode:
        raise Problem(f"failed: {' '.join(command)[:160]}\n{(done.stderr or done.stdout)[-1500:]}")
    return done


def kubectl(*command: str, **kw) -> str:
    return sh("kubectl", *command, **kw).stdout


def openshell(*command: str, stdin: str = "", ok: bool = True, seconds: float = 120) -> subprocess.CompletedProcess:
    """OpenShell's own command line, in the operator's pod."""
    return sh("kubectl", "-n", "lab-operator", "exec", "-i", "operator", "--", "openshell", *command,
              stdin=stdin, ok=ok, seconds=seconds)


def owned() -> bool:
    """True only for the cluster that this lab made: the id of its container was written down at the time."""
    note = STATE / "cluster-id"
    found = sh("docker", "ps", "-aq", "--no-trunc", "--filter", f"name=^{CLUSTER}-control-plane$").stdout.strip()
    return bool(found) and note.exists() and note.read_text().strip() == found


# --- who calls what ---
class Lab:
    """Tokens are made here, on the operator's side, and handed over through standard input."""

    def __init__(self):
        if not owned():
            raise Problem("the lab is not running. Start it with: lab.py up")
        sys.path.insert(0, str(REPO))
        from cryptography.hazmat.primitives import serialization
        from examples.plant_mcp.local import PEOPLE, Issuer
        self._people = PEOPLE
        self._issuer = Issuer()  # stands in for a sign-in service. Its private key never enters the cluster
        self._issuer._key = serialization.load_pem_private_key((STATE / "issuer-private.pem").read_bytes(), None)
        self.tokens = []  # everything handed out, to look for it later in the evidence

    def _token(self, person: str, client: str, audience: str) -> str:
        self.tokens.append(self._issuer.token(person, client, audience))
        return self.tokens[-1]

    def client(self, where: str, *requests: dict, seconds: float = 120) -> list:
        """Run the scripted client. where: "outside", "sandbox", or the name of another sandbox."""
        lines = "".join(json.dumps(r) + "\n" for r in requests)
        program = ("/usr/local/bin/python3.12", "/app/agent.py")
        if where != "outside":
            done = openshell("sandbox", "exec", "-n", SANDBOX if where == "sandbox" else where, "--no-login-shell", "--no-tty", "--", *program,
                             stdin=lines, seconds=seconds)
        else:
            done = sh("kubectl", "-n", SPACE, "exec", "-i", "outside", "--", *program, stdin=lines, seconds=seconds)
        answers = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
        if len(answers) != len(requests):
            raise Problem(f"the client gave {len(answers)} answers to {len(requests)} requests: {done.stderr[-500:]}")
        return answers

    def request(self, tool: str, arguments: dict, person: str = "olivia", agent: str = "maintenance-assistant", **more) -> dict:
        return {"op": "call", "url": GUARD, "token": self._token(person, agent, GUARD), "tool": tool,
                "arguments": arguments, "trace_id": secrets.token_hex(16), **more}

    def call(self, tool: str, arguments: dict, where: str = "sandbox", **who) -> "Seen":
        request = self.request(tool, arguments, **who)
        return Seen(request["trace_id"], self.client(where, request)[0])

    def people(self, person: str, path: str, body=None) -> dict:
        """A separate process for people, in its own pod. The sandbox has no way to it."""
        request = {"url": APPROVALS + path, "token": self._token(person, self._people, APPROVALS), "method": "POST"}
        if body is not None:
            request["body"] = body
        out = kubectl("-n", SPACE, "exec", "-i", "people", "--", "python", "-m", "examples.plant_mcp.client",
                      stdin=json.dumps(request) + "\n")
        return json.loads(out)

    def ask(self, change: dict) -> str:
        answer = self.people("olivia", "/requests", {"tool": "set_setpoint", "arguments": change})
        if answer.get("status") != 201:
            raise Problem(f"asking for an approval failed: {answer}")
        return answer["body"]["id"]

    def approve(self, number: str) -> None:
        answer = self.people("sam", f"/requests/{number}/approve")
        if answer.get("status") != 200:
            raise Problem(f"approving failed: {answer}")


# --- what each component saw ---
_supervisor = ""


def audit_entries() -> list:
    """Interlock's audit log, from the guard's own disk."""
    return [json.loads(line) for line in
            kubectl("-n", SPACE, "exec", "deploy/guard", "--", "cat", "/state/audit.jsonl").splitlines()]


def plant_log() -> list:
    """What reached the synthetic plant, and its state after each call. The guard does not write this."""
    return [json.loads(line) for line in kubectl("-n", SPACE, "logs", "deploy/plant").splitlines() if line.startswith("{")]


def plant_state() -> dict:
    last = plant_log()[-1]
    return {"tags": last["tags"], "changes": last["changes"]}


def pod_of(role: str) -> str:
    """The agent's pod ("workload") or OpenShell's pod that decides for it ("supervisor")."""
    number = json.loads(openshell("sandbox", "get", SANDBOX, "--output", "json").stdout)["id"]
    return kubectl("-n", "openshell", "get", "pods", "-l", f"openshell.ai/boundary-role={role},openshell.ai/boundary-pair={number}",
                   "-o", "jsonpath={.items[0].metadata.name}")


def openshell_log() -> list:
    """OpenShell's own decisions, one line each, from its supervisor. `openshell logs` shows the same, but only the latest."""
    global _supervisor
    _supervisor = _supervisor or pod_of("supervisor")
    return [line for line in kubectl("-n", "openshell", "logs", _supervisor).splitlines() if " OCSF " in line]


def openshell_said(*words: str, already: int = 0, seconds: float = 15) -> str:
    """The first new log line with all these words. The log arrives a moment after the decision."""
    end = time.time() + seconds
    while True:
        for line in openshell_log()[already:]:
            if all(word in line for word in words):
                return line.strip()
        if time.time() > end:
            return ""
        time.sleep(1)


class Seen:
    """One call, as the client, Interlock and the plant each saw it. The trace id joins them."""

    def __init__(self, trace_id: str, answer: dict):
        self.trace_id, self.answer = trace_id, answer
        self.audit = [e for e in audit_entries() if e.get("trace_id") == trace_id]
        self.plant = [o for o in plant_log() if o.get("trace_id") == trace_id]

    @property
    def decision(self) -> str:
        return self.audit[0]["decision"] if self.audit else "none"

    @property
    def rule(self) -> str:
        return self.audit[0]["rule"] if self.audit else "none"


def provenance() -> dict:
    """What the results belong to."""
    git = lambda *a: sh("git", *a).stdout.strip()  # noqa: E731
    server = json.loads(kubectl("version", "-o", "json"))["serverVersion"]["gitVersion"]
    host = json.loads(sh("docker", "info", "--format", "{{json .}}").stdout)
    return {
        "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "commit": git("rev-parse", "HEAD"), "uncommitted": git("status", "--porcelain").splitlines(),
        "guard_image": sh("docker", "images", "-q", "--no-trunc", "interlock-lab-guard:local").stdout.strip(),
        "openshell": VERSIONS["openshell"], "openshell_runtime": "kubernetes", "kubernetes": server,
        "docker": host["ServerVersion"], "linux_kernel": host["KernelVersion"], "architecture": host["Architecture"],
        "cpus": host["NCPU"], "memory_gib": round(host["MemTotal"] / 2**30, 1), "docker_host": host["OperatingSystem"],
        "place": "one kind cluster with one node, on one computer. Synthetic data",
    }
