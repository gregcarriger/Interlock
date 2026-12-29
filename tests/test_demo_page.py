"""The demo page replays recorded runs, so what it shows must be what the code does."""

import re
from pathlib import Path

import pytest

DOCS = Path(__file__).parents[1] / "docs"


def test_the_recording_is_what_the_scenarios_give():
    pytest.importorskip("langgraph")
    from examples.plant_assistant import demo
    assert demo.PAGE_DATA.read_text(encoding="utf-8") == demo.build()


def test_the_words_match_what_happened():
    pytest.importorskip("langgraph")
    from examples.plant_assistant import demo
    from examples.plant_assistant.scenarios import SCENARIOS, run
    assert len(demo.WORDS) == len(SCENARIOS)
    for words, scenario in zip(demo.WORDS, SCENARIOS):
        off, on = demo.record(run(scenario, False)), demo.record(run(scenario, True))
        assert off["changes"]  # every story says that something happened without the control
        assert bool(on["changes"]) == (words["id"] == "legitimate")
        for side in (off, on):  # the highlighted text is really in what the assistant read
            assert not words["text"] or any(words["text"] in step["output"] for step in side["steps"])


def test_the_page_loads_nothing_from_elsewhere_and_says_what_it_is():
    page = (DOCS / "index.html").read_text(encoding="utf-8")
    assert re.findall(r'src="([^"]+)"', page) == ["demo-runs.js"]
    assert "fetch(" not in page and "innerHTML" not in page and "@import" not in page
    assert "Recorded runs on synthetic data" in page


def test_the_numbers_on_the_page_are_in_the_results():
    page = (DOCS / "index.html").read_text(encoding="utf-8")
    results = (DOCS / "RESULTS.md").read_text(encoding="utf-8")
    counts = re.findall(r"\d+ of \d+", page.split("What this does and does not show")[1].split("</section>")[0])
    assert len(counts) == 3 and all(count in results for count in counts)


def test_every_test_named_in_the_documents_exists():
    code = "\n".join(path.read_text(encoding="utf-8") for path in Path(__file__).parent.glob("test_*.py"))
    real = set(re.findall(r"def (test_\w+)\(", code))
    for page in (DOCS / "CONTROL_MAP.md", DOCS.parent / "THREAT_MODEL.md"):
        named = set(re.findall(r"`(test_\w+)`", page.read_text(encoding="utf-8")))
        assert named and named <= real, f"{page.name}: {named - real}"
