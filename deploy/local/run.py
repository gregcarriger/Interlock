"""Interlock in a Kubernetes cluster on this computer. A local run, not a cloud deployment. Costs nothing.

    python deploy/local/run.py up      make a kind cluster called "interlock-local", and install everything
    python deploy/local/run.py check   about two minutes: attack it, break it, and print what happened (results/local-run.txt)
    python deploy/local/run.py down    delete that cluster and nothing else

Needs Docker, kind, kubectl and helm, and: pip install -e ".[mcp]". The first run downloads about 1.5 GB.
Your own kubectl settings are not touched: the cluster has its own file in .local-run/.
"""

import json
import os
import platform
import secrets
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from cryptography.hazmat.primitives import serialization

HERE = Path(__file__).parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))
from examples.plant_mcp.local import ISSUER, PEOPLE, Issuer  # noqa: E402

CLUSTER, SPACE = "interlock-local", "interlock"
STATE = REPO / ".local-run"
NODE, LGTM = "kindest/node:v1.36.1", "grafana/otel-lgtm:0.44.0"
GUARD, APPROVALS, PLANT = "http://guard:8000/mcp", "http://approvals:8000", "http://plant:8000/mcp"
CHANGE = {"tag": "TIC-101", "value": 180}
ENV = {**os.environ, "KUBECONFIG": str(STATE / "kubeconfig")}


def sh(*command: str, stdin: str = "", ok: bool = True) -> str:
    done = subprocess.run(command, input=stdin, capture_output=True, text=True, env=ENV, cwd=REPO)
    if ok and done.returncode:
        raise SystemExit(f"failed: {' '.join(command)[:200]}\n{done.stderr[-3000:]}")
    return done.stdout


def kubectl(*command: str, **kw) -> str:
    return sh("kubectl", "-n", SPACE, *command, **kw)


# --- up and down ---
def helm(*more: str) -> None:
    examples = REPO / "examples"
    sh("helm", "upgrade", "--install", "interlock", "deploy/chart", "-n", SPACE, "--wait", "--timeout", "3m",
       "--set", f"issuer={ISSUER},peopleClient={PEOPLE},serverUrl={PLANT},existingSecret=interlock",
       "--set", "otlpEndpoint=http://lgtm.monitoring:4318,metricInterval=5000",
       "--set-file", f"config.policy={examples}/plant_assistant/policy.json",
       "--set-file", f"config.registry={examples}/plant_mcp/registry.json",
       "--set-file", f"config.approvedTools={examples}/plant_mcp/approved_tools.json",
       "--set-file", f"config.issuerKey={STATE}/issuer.pem", *more)


def load(*images: str) -> None:
    """What `kind load` does, but for one platform. It fails on images that Docker keeps for several."""
    system = sh("docker", "version", "--format", "{{.Server.Os}}/{{.Server.Arch}}").strip()
    pairs = []
    for image in images:
        save = subprocess.Popen(["docker", "save", "--platform", system, image], stdout=subprocess.PIPE)
        pairs += [save, subprocess.Popen(["docker", "exec", "-i", f"{CLUSTER}-control-plane", "ctr", "-n", "k8s.io", "images",
                                          "import", "-"], stdin=save.stdout, stdout=subprocess.DEVNULL)]
        save.stdout.close()
    if any(part.wait() for part in pairs):
        raise SystemExit("the images could not be loaded")


def up() -> None:
    STATE.mkdir(mode=0o700, exist_ok=True)
    issuer = Issuer()  # stands in for a sign-in service. Its private key never enters the cluster
    (STATE / "issuer.pem").write_text(issuer.public)
    private = STATE / "issuer-private.pem"
    private.touch(mode=0o600)
    private.write_bytes(issuer._key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                  serialization.NoEncryption()))
    builds = [subprocess.Popen(["docker", "build", "-q", "--target", target, "-t", f"{name}:local", str(REPO)])
              for target, name in (("interlock", "interlock"), ("demo", "interlock-demo"))]
    if CLUSTER not in sh("kind", "get", "clusters").split():
        sh("kind", "create", "cluster", "--name", CLUSTER, "--image", NODE, "--wait", "120s")
    if any(build.wait() for build in builds):
        raise SystemExit("the images could not be built")
    if not sh("docker", "images", "-q", LGTM):
        sh("docker", "pull", LGTM)
    load("interlock:local", "interlock-demo:local", LGTM)
    sh("kubectl", "create", "namespace", SPACE)
    # Kubernetes itself now refuses any pod here that runs as root or asks for special rights.
    sh("kubectl", "label", "namespace", SPACE, "pod-security.kubernetes.io/enforce=restricted")
    keys = {name: secrets.token_hex(32) for name in ("APPROVAL_KEY", "AUDIT_KEY", "CLAIM_SECRET", "SERVER_TOKEN")}
    kubectl("apply", "-f", "-", stdin=json.dumps({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "interlock"},
                                                  "stringData": keys}))
    sh("kubectl", "apply", "-k", "deploy/monitoring")
    kubectl("apply", "-f", "deploy/local/demo.yaml")
    sh("kubectl", "-n", "monitoring", "rollout", "status", "deploy/lgtm", "--timeout=300s")
    helm()
    kubectl("wait", "--for=condition=Ready", "pod", "--all", "--timeout=120s")
    print("ready. Dashboard: "
          f"KUBECONFIG={ENV['KUBECONFIG']} kubectl -n monitoring port-forward svc/lgtm 3000 "
          "and then http://localhost:3000/d/interlock")


def down() -> None:
    sh("kind", "delete", "cluster", "--name", CLUSTER)
    for file in ("issuer.pem", "issuer-private.pem", "kubeconfig"):
        (STATE / file).unlink(missing_ok=True)


# --- who calls what ---
class Callers:
    def __init__(self):
        self.issuer = Issuer()
        self.issuer._key = serialization.load_pem_private_key((STATE / "issuer-private.pem").read_bytes(), None)

    def send(self, pod: str, *requests: dict) -> list:
        lines = "".join(json.dumps(r) + "\n" for r in requests)
        answers = kubectl("exec", "-i", pod, "--", "python", "-m", "examples.plant_mcp.client", stdin=lines)
        return [json.loads(line) for line in answers.splitlines()]

    def call(self, tool: str, arguments: dict, person: str = "olivia", url: str = GUARD, times: int = 1) -> list:
        token = self.issuer.token(person, "maintenance-assistant", GUARD)
        return self.send("agent", *[{"url": url, "token": token, "tool": tool, "arguments": arguments}] * times)

    def people(self, who: str, path: str, body=None) -> dict:
        request = {"url": APPROVALS + path, "token": self.issuer.token(who, PEOPLE, APPROVALS), "method": "POST"}
        return self.send("people", request if body is None else {**request, "body": body})[0]

    def approve(self, change: dict) -> None:
        asked = self.people("olivia", "/requests", {"tool": "set_setpoint", "arguments": change})
        assert self.people("sam", f"/requests/{asked['body']['id']}/approve")["status"] == 200


# --- the check ---
failures = []


def report(what: str, answer: dict, wanted: str) -> None:
    text = answer.get("text") or answer.get("no_answer") or str(answer)
    good = wanted in text
    failures.extend([] if good else [what])
    print(f"  {'as expected' if good else 'WRONG'}: {what}\n      {text[:170]}")


def interlock(*command: str) -> str:
    return kubectl("exec", "deploy/guard", "--", "interlock", *command, ok=False).strip()


def stop(verb: str, *what: str) -> None:
    interlock(verb, *what, "--registry", "/config/registry.json", "--stopped", "/stopped")


def audit() -> str:
    return kubectl("exec", "deploy/guard", "--", "sh", "-c",
                   "INTERLOCK_AUDIT_KEY=$INTERLOCK_AUDIT_KEY interlock audit /state/audit.jsonl", ok=False).strip()


def scale(what: str, number: int, space: str = SPACE) -> None:
    sh("kubectl", "-n", space, "scale", f"deploy/{what}", f"--replicas={number}")
    sh("kubectl", "-n", space, "rollout", "status", f"deploy/{what}", "--timeout=180s")
    if not number:
        sh("kubectl", "-n", space, "wait", "--for=delete", "pod", "-l", f"app={what}", "--timeout=90s")


class Grafana:
    def __enter__(self):
        self._forward = subprocess.Popen(["kubectl", "-n", "monitoring", "port-forward", "svc/lgtm", "38300:3000"], env=ENV,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return self

    def __exit__(self, *_):
        self._forward.terminate()

    def get(self, path: str, until, seconds: int = 60):
        """Ask again until the answer satisfies `until`. None if it never does."""
        end = time.time() + seconds
        while time.time() < end:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:38300{path}", timeout=5) as reply:
                    found = until(json.loads(reply.read()))
                    if found:
                        return found
            except (OSError, ValueError, KeyError, IndexError):
                pass
            time.sleep(1)
        return None


def show_trace(grafana: Grafana, query: str) -> None:
    where = "/api/datasources/proxy/uid/tempo/api"
    now = int(time.time())
    found = grafana.get(f"{where}/search?limit=1&start={now - 3600}&end={now + 60}&q={urllib.parse.quote(query)}", lambda a: a["traces"][0]["traceID"])
    trace = found and grafana.get(f"{where}/traces/{found}", lambda a: a["batches"])
    failures.extend([] if trace else ["trace"])
    spans = [(b, s) for b in trace or [] for scope in b["scopeSpans"] for s in scope["spans"]]
    begin = min((int(s["startTimeUnixNano"]) for _, s in spans), default=0)
    for batch, span in sorted(spans, key=lambda pair: int(pair[1]["startTimeUnixNano"])):
        start, end = (int(span[k]) - begin for k in ("startTimeUnixNano", "endTimeUnixNano"))
        facts = {a["key"]: next(iter(a["value"].values())) for a in span.get("attributes", [])}
        kept = {k: v for k, v in facts.items() if k.startswith(("interlock.", "gen_ai.tool", "error"))}
        print(f"  {start / 1e6:7.1f} ms  +{(end - start) / 1e6:6.1f} ms  {span['name']}  {kept or ''}")


def check() -> None:
    who = Callers()
    commit = sh("git", "rev-parse", "--short", "HEAD").strip()
    changed = sh("git", "status", "--porcelain", "--untracked-files=no", "--", "interlock", "deploy", "examples", "Dockerfile")
    versions = json.loads(sh("kubectl", "version", "-o", "json"))
    print("A local run, not a cloud deployment. Synthetic plant and made-up people.\n"
          f"date:    {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC\n"
          f"place:   one kind cluster with one node, on a {platform.system()} {platform.machine()} computer\n"
          f"commit:  {commit}{' with uncommitted changes' if changed else ''}\n"
          f"version: Kubernetes {versions['serverVersion']['gitVersion']}, {LGTM}\n"
          "cost:    0. No cloud service and no language model was used")

    print("\n1. Normal use")
    report("a read runs", who.call("read_tag", {"tag": "TIC-101"})[0], "170.0")
    report("a change without an approval", who.call("set_setpoint", CHANGE)[0], "needs an approval")
    who.approve(CHANGE)
    report("the same change, asked for by olivia and approved by sam", who.call("set_setpoint", CHANGE)[0], "done")
    report("once more on the same approval", who.call("set_setpoint", CHANGE)[0], "already been used")

    print("\n2. The network: the agent cannot go around the guard")
    direct = {"token": "x", "method": "GET"}
    for pod, address, wanted in (("agent", "http://plant:8000/healthz", "URLError"),
                                 ("agent", "http://approvals:8000/healthz", "URLError"),
                                 ("agent", "http://guard:8000/healthz", "200"),
                                 ("people", "http://approvals:8000/healthz", "200")):
        report(f"{pod} pod to {address}", who.send(pod, {**direct, "url": address})[0], wanted)

    print("\n3. The approval service is down")
    who.approve({"tag": "TIC-101", "value": 175})
    scale("approvals", 0)
    report("an approved change", who.call("set_setpoint", {"tag": "TIC-101", "value": 175})[0], "approval service is not available")
    report("a read", who.call("read_tag", {"tag": "TIC-101"})[0], "180.0")
    scale("approvals", 1)

    print("\n4. The guard restarts")
    scale("guard", 0)
    scale("guard", 1)
    report("the log is still whole", {"text": audit()}, "[OK]")
    report("the plant", who.call("read_tag", {"tag": "TIC-101"})[0], "180.0")

    print("\n5. Stop one agent, then allow it again")
    stop("stop", "agent", "maintenance-assistant")
    report("a read by the stopped agent", who.call("read_tag", {"tag": "TIC-101"})[0], "has been stopped")
    stop("allow", "agent", "maintenance-assistant")
    report("a read after that", who.call("read_tag", {"tag": "TIC-101"})[0], "180.0")

    with Grafana() as grafana:
        print("\n6. The alert for repeated denied changes")
        rules = "/api/prometheus/grafana/api/v1/rules"
        state = lambda wanted: lambda a: any(r["name"] == "Repeated denied changes" and r["state"] == wanted  # noqa: E731
                                             for g in a["data"]["groups"] for r in g["rules"])
        began = time.time()
        who.call("set_setpoint", {"tag": "TIC-101", "value": 215}, times=8)
        fired = grafana.get(rules, state("firing"), 90)
        report("8 denied changes in a row", {"text": f"firing after {time.time() - began:.0f} s" if fired else "never fired"}, "firing")
        print("\n7. One approved change as a trace. No person, token or argument is in it")
        show_trace(grafana, '{resource.service.name="interlock-guard" && span.interlock.decision="allow" '
                            '&& span.interlock.write=true && name=~"tools/call.*"}')

    print("\n8. The monitoring is down")
    scale("lgtm", 0, "monitoring")
    report("a read", who.call("read_tag", {"tag": "TIC-101"})[0], "180.0")
    scale("lgtm", 1, "monitoring")

    print("\n9. The disk for the audit log is full (a real 1 MiB volume, filled up)")
    helm("--set", "state.persistent=false,state.size=1Mi")
    who.approve({"tag": "TIC-101", "value": 175})
    kubectl("exec", "deploy/guard", "--", "sh", "-c", "head -c 2000000 /dev/zero > /state/filler", ok=False)
    report("an approved change", who.call("set_setpoint", {"tag": "TIC-101", "value": 175})[0], "REFUSED")
    report("a read", who.call("read_tag", {"tag": "TIC-101"})[0], "audit log is not available")
    kubectl("exec", "deploy/guard", "--", "rm", "/state/filler")
    report("the plant, after making room", who.call("read_tag", {"tag": "TIC-101"})[0], "180.0")
    helm()  # back to the lasting volume
    report("the lasting log", {"text": audit()}, "[OK]")

    print(f"\n{'everything as expected' if not failures else 'WRONG: ' + '; '.join(failures)}")
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    steps = {"up": up, "check": check, "down": down}
    if len(sys.argv) != 2 or sys.argv[1] not in steps:
        raise SystemExit(__doc__)
    steps[sys.argv[1]]()
