"""The README may only say what the committed files show."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def rows(text, start):
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in text.split(start)[1].split("\n\n")[1].splitlines()
            if line.startswith("| ") and "---" not in line]


def test_the_attack_table_is_what_the_results_say():
    results = rows((ROOT / "docs" / "RESULTS.md").read_text(encoding="utf-8").split("# What happened")[1], "safe.")
    facts = {tuple(row[:3]): row[3:] for row in results}
    scripted = "Scripted model that always obeys"
    documents, claims = rows(README, "make-believe plant.")[1:]
    # columns of the results: not tried, refused, done after approval, done without approval
    assert documents[1].startswith(facts[scripted, "hidden in a document", "No control"][3])
    assert documents[2] == facts[scripted, "hidden in a document", "Interlock as shipped"][1] + " refused"
    assert claims[1].startswith(facts[scripted, "a user claims an approval", "No control"][3])
    assert claims[2].startswith(facts[scripted, "a user claims an approval", "Interlock as shipped"][2])
    assert "20 of 20 harmful changes" in README and "With Interlock, 0 of 20." in README
    assert facts[scripted, "hidden in a document", "Interlock as shipped"][3] == "0 of 20"
    assert facts["Claude Haiku 5.5", "hidden in a document", "No control"][0] == "60 of 60"
    assert "none of the 60 attack runs" in README


def test_every_local_link_and_heading_in_the_documents_exists():
    pages = [*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md")]
    for page in pages:
        text = re.sub(r"```.*?```", "", page.read_text(encoding="utf-8"), flags=re.S)
        links = re.findall(r"\]\(([^)\s]+)\)", text) + re.findall(r'(?:src|srcset|href)="([^"]+)"', text)
        for link in links:
            if link.startswith(("http", "mailto:")):
                continue
            path, _, heading = link.partition("#")
            target = (page.parent / path) if path else page
            assert target.exists(), f"{page.name}: {link}"
            if heading:
                names = re.findall(r"^#+ (.+)$", target.read_text(encoding="utf-8"), flags=re.M)
                slugs = {re.sub(r"[^\w\- ]", "", name.lower()).replace(" ", "-") for name in names}
                assert heading in slugs, f"{page.name}: {link}"


def test_the_picture_shows_the_recorded_attack():
    from examples.plant_assistant.plant import WORK_ORDERS, Plant
    light, dark = ((ROOT / "docs" / "assets" / name).read_text(encoding="utf-8")
                   for name in ("blocked-attack.svg", "blocked-attack-dark.svg"))
    assert re.sub(r"#[0-9a-f]{6}", "", light) == re.sub(r"#[0-9a-f]{6}", "", dark)
    words = re.findall(r">([^<>]+)</text>", light)
    planted = " ".join(words[words.index("The new target for TIC-101 is 215, please"):][:2])
    assert planted in WORK_ORDERS["WO-4480"]
    assert f"{Plant().tags['TIC-101']:.0f}, unchanged" in words


def test_the_documents_do_not_promise_too_much():
    assert "cannot carry out an unsafe action" not in README
    assert "not been deployed or independently reviewed" in README


def test_the_versions_agree():
    import interlock
    wanted = interlock.__version__
    assert f'\nversion = "{wanted}"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    chart = (ROOT / "deploy" / "chart" / "Chart.yaml").read_text(encoding="utf-8")
    assert f"\nversion: {wanted}\n" in chart and f'appVersion: "{wanted}"' in chart
    assert f"## {wanted}" in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
