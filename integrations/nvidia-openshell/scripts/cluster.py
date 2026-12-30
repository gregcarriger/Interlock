"""doctor, up, status and down."""

import hashlib
import json
import platform
import secrets
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from scripts.kit import (APPROVALS, CLUSTER, ENV, GUARD, HERE, REPO, SANDBOX, SPACE, STATE, VERSIONS, Problem, kubectl,
                         openshell, owned, sh)

PLANT = "http://plant:8000/mcp"
CLI = STATE / "operator-image" / "openshell"
LOCAL = ("interlock-lab-guard:local", "interlock-lab-services:local", "interlock-lab-client:local", "interlock-lab-operator:local")

# Asked inside a container, because on a Mac the kernel that matters is the one in Docker's Linux.
KERNEL = """
import ctypes, platform
libc = ctypes.CDLL(None, use_errno=True)
print(platform.release(), platform.machine(), libc.syscall(444, None, 0, 1))
"""


# --- doctor ---
def doctor() -> bool:
    """What this computer needs. True if the lab can run here."""
    good = True

    def line(ok: bool, what: str, found: str) -> None:
        nonlocal good
        good = good and ok
        print(f"  {'ok     ' if ok else 'MISSING'}  {what}: {found}")

    line(sys.version_info >= (3, 11), "Python 3.11 or newer", platform.python_version())
    for module in ("mcp", "jwt", "cryptography"):
        try:
            __import__(module)
            line(True, f"Python package {module}", "found")
        except ImportError:
            line(False, f"Python package {module}", 'run: pip install -e ".[mcp]"')
    for tool in ("docker", "kind", "kubectl", "helm", "git"):
        line(bool(shutil.which(tool)), tool, shutil.which(tool) or "not found")
    if shutil.which("docker"):
        info = sh("docker", "info", "--format", "{{json .}}", ok=False)
        host = json.loads(info.stdout) if info.returncode == 0 and info.stdout.strip() else {}
        version = host.get("ServerVersion") or ""
        line(version.split(".")[0].isdigit() and int(version.split(".")[0]) >= 28, "Docker 28 or newer, running",
             version or "no answer")
        if version:
            line(host["Architecture"] == "x86_64", "a Linux x86_64 Docker host (the only one tried)", host["Architecture"])
            line(host["MemTotal"] >= 6 * 2**30, "6 GiB of memory for Docker", f"{host['MemTotal'] / 2**30:.1f} GiB")
            image = "python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76"
            asked = sh("docker", "run", "--rm", "--network", "none", image, "python", "-c", KERNEL, ok=False)
            kernel = asked.stdout.split()
            line(len(kernel) == 3 and int(kernel[2]) >= 3, "Landlock ABI 3 or newer in that kernel",
                 f"ABI {kernel[2]}, Linux {kernel[0]}" if len(kernel) == 3 else "could not ask")
    print("  note     OpenShell runs as pods in the cluster, so nothing of it is installed on this computer.")
    if platform.system() == "Darwin" and platform.machine() == "x86_64":
        print("  note     NVIDIA does not list Intel Macs as a host. Linux pods in Docker's Linux are used instead. Passing here "
              "is not NVIDIA support.")
    return good


# --- up ---
def _fetch(url: str, digest: str, name: str):
    """Download once, and use it only if it is exactly the pinned file."""
    path = STATE / "cache" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if not (path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == digest):
        with urllib.request.urlopen(url, timeout=60) as reply, open(f"{path}.part", "wb") as file:
            shutil.copyfileobj(reply, file)
        found = hashlib.sha256(open(f"{path}.part", "rb").read()).hexdigest()
        if found != digest:
            raise Problem(f"{name} is not the pinned file (sha256 {found})")
        shutil.move(f"{path}.part", path)
    return path


def _operator_image() -> None:
    archive = _fetch(VERSIONS["openshell_cli_url"], VERSIONS["openshell_cli_sha256"], "openshell-cli.tar.gz")
    CLI.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(archive) as files:
        CLI.write_bytes(files.extractfile("openshell").read())
    CLI.chmod(0o755)
    sh("docker", "build", "-q", "-t", "interlock-lab-operator:local", "-f", str(HERE / "lab/operator.Dockerfile"),
       str(CLI.parent), seconds=600)


def _own_images() -> None:
    for target, name in (("interlock", "interlock-lab-guard:local"), ("demo", "interlock-lab-demo:local")):
        sh("docker", "build", "-q", "--target", target, "-t", name, str(REPO), seconds=900)  # the second reuses the first
    sh("docker", "build", "-q", "--build-arg", "BASE=interlock-lab-demo:local", "-t", "interlock-lab-services:local",
       str(HERE / "lab"), seconds=600)


def _client_image() -> None:
    sh("docker", "build", "-q", "-t", "interlock-lab-client:local", str(HERE / "client"), seconds=600)


def _pull() -> list:
    """The published images, by digest. The tag without the digest is what the pods name."""
    names = []
    for pinned in VERSIONS["openshell_images"].values():
        name = pinned.split("@")[0]
        repository = name.rpartition(":")[0]
        exact = f"{repository}@{pinned.split('@')[1]}"
        if sh("docker", "image", "inspect", exact, ok=False).returncode:
            sh("docker", "pull", "-q", "--platform", "linux/amd64", exact, seconds=900)
        sh("docker", "tag", exact, name)
        names.append(name)
    controller = VERSIONS["agent_sandbox_image"]
    if sh("docker", "image", "inspect", controller, ok=False).returncode:
        sh("docker", "pull", "-q", "--platform", "linux/amd64", controller, seconds=900)
    return [*names, controller]


def _cluster() -> None:
    if CLUSTER in sh("kind", "get", "clusters").stdout.split():
        if not owned():
            raise Problem(f"a cluster called {CLUSTER} exists, and this lab did not make it. Nothing was changed")
        return
    sh("kind", "create", "cluster", "--name", CLUSTER, "--image", VERSIONS["kind_node"], "--wait", "120s",
       "--kubeconfig", ENV["KUBECONFIG"], seconds=600)
    found = sh("docker", "ps", "-q", "--no-trunc", "--filter", f"name=^{CLUSTER}-control-plane$").stdout.strip()
    (STATE / "cluster-id").write_text(found)


def _load(*images: str) -> None:
    """What `kind load` does, but for one platform. It fails on images that Docker keeps for several."""
    save = subprocess.Popen(["docker", "save", "--platform", "linux/amd64", *images], stdout=subprocess.PIPE)
    done = subprocess.run(["docker", "exec", "-i", f"{CLUSTER}-control-plane", "ctr", "-n", "k8s.io", "images", "import", "-"],
                          stdin=save.stdout, capture_output=True, text=True)
    save.stdout.close()
    if save.wait() or done.returncode:
        raise Problem(f"the images could not be loaded: {done.stderr[-500:]}")


def _apply(*objects: dict) -> None:
    kubectl("apply", "-f", "-", stdin=json.dumps({"apiVersion": "v1", "kind": "List", "items": list(objects)}))


def _namespaces() -> None:
    _apply(*[{"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": name, "labels": {
        "pod-security.kubernetes.io/enforce": "restricted"}}} for name in (SPACE, "openshell", "lab-other", "lab-operator")])


def _secrets() -> None:
    """Made once for each cluster. The signing key of the sign-in service stays on this computer."""
    if "interlock" in kubectl("-n", SPACE, "get", "secrets", "-o", "name") and (STATE / "issuer-private.pem").exists():
        return
    sys.path.insert(0, str(REPO))
    from cryptography.hazmat.primitives import serialization
    from examples.plant_mcp.local import Issuer
    issuer = Issuer()
    (STATE / "issuer.pem").write_text(issuer.public)
    private = STATE / "issuer-private.pem"
    private.touch(mode=0o600)
    private.write_bytes(issuer._key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                  serialization.NoEncryption()))
    keys = {name: secrets.token_hex(32) for name in ("APPROVAL_KEY", "AUDIT_KEY", "CLAIM_SECRET", "SERVER_TOKEN")}
    _apply({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "interlock", "namespace": SPACE}, "stringData": keys})


def helm_interlock(*more: str, command: tuple = ("upgrade", "--install")) -> str:
    """The chart from deploy/chart, unchanged."""
    sys.path.insert(0, str(REPO))
    from examples.plant_mcp.local import ISSUER, PEOPLE
    examples = REPO / "examples"
    return sh("helm", *command, "interlock", str(REPO / "deploy/chart"), "-n", SPACE,
              "--set", "image.repository=interlock-lab-guard,image.tag=local,image.pullPolicy=Never",
              "--set", f"guardUrl={GUARD},approvalsUrl={APPROVALS},serverUrl={PLANT}",
              "--set", f"issuer={ISSUER},peopleClient={PEOPLE},existingSecret=interlock",
              "--set-file", f"config.policy={examples}/plant_assistant/policy.json",
              "--set-file", f"config.registry={examples}/plant_mcp/registry.json",
              "--set-file", f"config.approvedTools={examples}/plant_mcp/approved_tools.json",
              "--set-file", f"config.issuerKey={STATE}/issuer.pem", *more).stdout


def _interlock() -> None:
    kubectl("apply", "-f", str(HERE / "lab/services.yaml"))
    helm_interlock("--wait", "--timeout", "3m")
    for where, what in ((SPACE, "deploy/plant"), ("lab-other", "deploy/other-service")):
        kubectl("-n", where, "rollout", "status", what, "--timeout=120s")
    kubectl("-n", SPACE, "wait", "--for=condition=Ready", "pod/people", "pod/outside", "--timeout=120s")


def _openshell() -> None:
    manifest = _fetch(VERSIONS["agent_sandbox_url"], VERSIONS["agent_sandbox_sha256"], "agent-sandbox.yaml")
    kubectl("apply", "--server-side", "-f", str(manifest))
    kubectl("-n", "agent-sandbox-system", "rollout", "status", "deploy/agent-sandbox-controller", "--timeout=180s")
    sh("helm", "upgrade", "--install", "openshell", f"{VERSIONS['openshell_chart']}@{VERSIONS['openshell_chart_digest']}",
       "-n", "openshell", "-f", str(HERE / "policies/openshell-values.yaml"), "--timeout", "4m", seconds=300)
    kubectl("-n", "openshell", "rollout", "status", "statefulset/openshell", "--timeout=180s")


def _sign_in() -> None:
    """Give the operator's pod its certificate for the gateway. The sandbox never gets one."""
    kubectl("-n", "lab-operator", "wait", "--for=condition=Ready", "pod/operator", "--timeout=120s")
    bundle = json.loads(kubectl("-n", "openshell", "get", "secret", "openshell-client-tls", "-o", "json"))["data"]
    program = ("import base64, json, os, sys\nfolder = os.path.expanduser('~/.config/openshell/gateways/lab/mtls')\n"
               "os.makedirs(folder, mode=0o700, exist_ok=True)\n"
               "for name, text in json.load(sys.stdin).items():\n"
               "    with open(os.open(os.path.join(folder, name), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'wb') as f:\n"
               "        f.write(base64.b64decode(text))\n")
    kubectl("-n", "lab-operator", "exec", "-i", "operator", "--", "python", "-c", program,
            stdin=json.dumps({name: bundle[name] for name in ("ca.crt", "tls.crt", "tls.key")}))
    if "lab" not in openshell("gateway", "list", ok=False).stdout:
        openshell("gateway", "add", "https://openshell.openshell.svc.cluster.local:8080", "--local", "--name", "lab")
    openshell("status")


def send_policy(text: str, name: str) -> str:
    """Put a policy file where OpenShell's command line can read it."""
    path = f"/home/operator/{name}"
    kubectl("-n", "lab-operator", "exec", "-i", "operator", "--", "sh", "-c", f"cat > {path}", stdin=text)
    return path


def make_sandbox(name: str, policy: str) -> None:
    if name in openshell("sandbox", "list", "--names").stdout.split():
        openshell("sandbox", "delete", name)
    path = send_policy(policy, f"{name}.yaml")
    openshell("sandbox", "create", "--name", name, "--from", "interlock-lab-client:local", "--policy", path,
              "--no-auto-providers", "--detach", "--", "sleep", "infinity", seconds=400)


def _sandbox() -> None:
    make_sandbox(SANDBOX, (HERE / "policies/sandbox.yaml").read_text(encoding="utf-8"))


def up() -> None:
    STATE.mkdir(mode=0o700, exist_ok=True)
    began = time.time()

    def step(what: str, *work) -> list:
        start = time.time()
        with ThreadPoolExecutor(4) as pool:
            done = [job.result() for job in [pool.submit(one) for one in work]]
        print(f"  {time.time() - start:5.0f} s  {what}", flush=True)
        return done

    pulled = step("cluster, images and downloads", _cluster, _pull, _own_images, _client_image, _operator_image)[1]
    step("images into the cluster", lambda: _load(*pulled, *LOCAL))
    step("namespaces and keys", _namespaces)
    _secrets()
    step("Interlock, the plant and NVIDIA OpenShell", _interlock, _openshell)
    step("the operator signs in to the OpenShell gateway", _sign_in)
    step("the sandbox", _sandbox)
    print(f"ready after {time.time() - began:.0f} s. Next: lab.py demo")


# --- status and down ---
def status() -> bool:
    if not owned():
        print("not running")
        return False
    print(kubectl("get", "pods", "-A", "--field-selector", "metadata.namespace!=kube-system"))
    print(openshell("sandbox", "list", ok=False).stdout)
    return True


def down() -> None:
    """Deletes the cluster that `up` made, and the keys. Downloads stay, so that the next start is quick."""
    if CLUSTER in sh("kind", "get", "clusters").stdout.split():
        if not owned():
            raise Problem(f"this lab did not make the cluster {CLUSTER}, so it is left alone")
        sh("kind", "delete", "cluster", "--name", CLUSTER, "--kubeconfig", ENV["KUBECONFIG"])
        print(f"deleted the cluster {CLUSTER}")
    else:
        print("no cluster to delete")
    for name in ("cluster-id", "kubeconfig", "issuer.pem", "issuer-private.pem"):
        (STATE / name).unlink(missing_ok=True)
