from interlock.cli import main


def test_guard_eval_all_bundled_cases_match(capsys):
    # The bundled boundary-cases corpus must fully match the implemented boundary;
    # this guards SPEC §3.2 behavior against regressions and drift in the corpus.
    rc = main(["guard-eval"])
    out = capsys.readouterr().out
    assert "exact_match=" in out
    assert "DENY precision=1.00  recall=1.00" in out
    assert rc == 0  # every case matched
