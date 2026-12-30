"""Checks on the files of the lab, without OpenShell, Docker or a network. They do not show that anything is enforced."""

import json
import re
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("mcp")
pytest.importorskip("jwt")
from conftest import HERE  # noqa: E402
from scripts import cluster, kit  # noqa: E402

POLICY = (HERE / "policies/sandbox.yaml").read_text(encoding="utf-8")
SERVICES = (HERE / "lab/services.yaml").read_text(encoding="utf-8")


def test_the_policy_names_one_destination_and_blocks_by_default():
    assert re.findall(r"host: (\S+)", POLICY) == ["guard.interlock.svc.cluster.local"]
    assert "compatibility: hard_requirement" in POLICY  # never a sandbox without its file rules
    assert "enforcement: enforce" in POLICY and "enforcement: audit" not in POLICY  # audit would only write it down
    assert "read_write: [/sandbox, /dev/null]" in POLICY


def test_everything_that_is_downloaded_is_pinned():
    v = kit.VERSIONS
    assert all(re.search(r":0\.1\.15@sha256:[0-9a-f]{64}$", image) for image in v["openshell_images"].values())
    assert all(re.fullmatch("[0-9a-f]{64}", v[k]) for k in ("openshell_cli_sha256", "agent_sandbox_sha256"))
    assert "latest" not in json.dumps(v)
    assert all("==" in line for line in (HERE / "client/requirements.txt").read_text().split())


def test_a_download_that_is_not_the_pinned_file_is_not_used(tmp_path, monkeypatch):
    monkeypatch.setattr(cluster, "STATE", tmp_path)
    other = tmp_path / "other"
    other.write_text("something else")
    with pytest.raises(kit.Problem, match="not the pinned file"):
        cluster._fetch(other.as_uri(), "0" * 64, "file")
    assert not (tmp_path / "cache" / "file").exists()


def test_a_cluster_that_the_lab_did_not_make_is_left_alone(tmp_path, monkeypatch):
    ran = []

    def sh(*command, **_):
        ran.append(command)
        out = {"kind": f"{kit.CLUSTER}\n", "docker": "somebody-elses-container\n"}[command[0]]
        return subprocess.CompletedProcess(command, 0, out, "")
    for module in (kit, cluster):
        monkeypatch.setattr(module, "sh", sh)
        monkeypatch.setattr(module, "STATE", tmp_path)
    (tmp_path / "cluster-id").write_text("the-one-we-made")
    for action in (cluster.down, cluster._cluster):
        with pytest.raises(kit.Problem):
            action()
    assert not [c for c in ran if "delete" in c or "create" in c]


@pytest.mark.parametrize("command", ["test", "demo", "benchmark"])
def test_without_a_lab_nothing_is_reported_as_passed(command, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(kit, "STATE", tmp_path)
    monkeypatch.setattr(kit, "sh", lambda *c, **_: subprocess.CompletedProcess(c, 0, "", ""))
    monkeypatch.setattr(sys, "argv", ["lab.py", command])
    import lab_entry
    assert lab_entry.main() == 2
    out = capsys.readouterr()
    assert "PASS" not in out.out and ("UNVERIFIED" in out.out or "not running" in out.err)


def test_no_pod_of_the_lab_runs_as_root_or_can_reach_docker():
    pods = SERVICES.count("containers:")
    assert pods == SERVICES.count("runAsNonRoot: true") == SERVICES.count("drop: [ALL]") == SERVICES.count("automountServiceAccountToken: false")
    everything = "\n".join(p.read_text(encoding="utf-8") for p in HERE.rglob("*.yaml") if ".lab" not in p.parts)
    assert not re.search(r"hostPath|docker\.sock|privileged: true|hostNetwork", everything)


@pytest.mark.skipif(not shutil.which("helm"), reason="helm is not installed")
def test_the_chart_accepts_the_labs_settings_unchanged(tmp_path, monkeypatch):
    monkeypatch.setattr(cluster, "STATE", tmp_path)
    (tmp_path / "issuer.pem").write_text("public key")
    text = cluster.helm_interlock(command=("template",))
    assert f"value: \"{kit.GUARD}\"" in text and "interlock-lab-guard:local" in text


def test_the_recorded_results_hold_no_token_and_no_home_folder():
    for file in (HERE / "results").glob("*"):
        text = file.read_text(encoding="utf-8")
        assert "eyJ" not in text and "/Users/" not in text and "/home/" not in text and "PRIVATE KEY" not in text, file.name


def test_every_local_link_in_the_guides_exists():
    for page in [HERE / "README.md", *(HERE / "docs").glob("*.md"), *(HERE / "results").glob("*.md")]:
        for link in re.findall(r"\]\(([^)\s]+)\)", re.sub(r"```.*?```", "", page.read_text(encoding="utf-8"), flags=re.S)):
            if not link.startswith("http"):
                path, _, heading = link.partition("#")
                target = page.parent / path
                assert target.exists(), f"{page.name}: {link}"
                if heading:
                    names = re.findall(r"^#+ (.+)$", target.read_text(encoding="utf-8"), flags=re.M)
                    assert heading in {re.sub(r"[^\w\- ]", "", n.lower()).replace(" ", "-") for n in names}, f"{page.name}: {link}"


def test_the_summary_says_what_the_recorded_runs_say():
    summary = (HERE / "results/README.md").read_text(encoding="utf-8")
    tests = json.loads((HERE / "results/acceptance.json").read_text())
    speed = json.loads((HERE / "results/benchmark.json").read_text())
    assert f"**{tests['count']['PASS']} of {len(tests['cases'])} passed**" in summary
    assert all(f"| {c['case']} | {c['status']} |" in summary for c in tests["cases"])
    for side in ("A_outside_openshell", "B_inside_openshell"):
        one = speed[side]
        assert f"| {one['successful']} of {one['calls']} | {one['wrongly_refused']} | {one['errors']} | {one['median_ms']} ms | {one['p95_ms']} ms |" in summary
    assert f"**{speed['difference_of_medians_ms']} ms**" in summary
