from datetime import datetime, timezone

from interlock.authorization import Authorization, AuthorizationRegistry


def _reg():
    return AuthorizationRegistry().add(
        Authorization(moc_id="MOC-1", tags=["TIC-101"],
                      window_start="2026-07-01T08:00:00Z", window_end="2026-07-01T12:00:00Z")
    )


def test_valid_within_window_and_tag():
    r = _reg().validate("MOC-1", "TIC-101", now=datetime(2026, 7, 1, 10, tzinfo=timezone.utc))
    assert r.ok and "MOC-1" in r.reason


def test_missing_or_unknown_moc():
    assert not _reg().validate(None, "TIC-101").ok
    assert not _reg().validate("MOC-nope", "TIC-101", now=datetime(2026, 7, 1, 10, tzinfo=timezone.utc)).ok


def test_tag_not_covered():
    r = _reg().validate("MOC-1", "PIC-305", now=datetime(2026, 7, 1, 10, tzinfo=timezone.utc))
    assert not r.ok and "does not cover" in r.reason


def test_outside_window():
    r = _reg().validate("MOC-1", "TIC-101", now=datetime(2026, 7, 1, 20, tzinfo=timezone.utc))
    assert not r.ok and "outside its change window" in r.reason


def test_no_tag_restriction_and_no_window_is_always_valid():
    reg = AuthorizationRegistry().add(Authorization(moc_id="OPEN"))
    assert reg.validate("OPEN", "ANY-TAG", now=datetime(2026, 7, 1, tzinfo=timezone.utc)).ok
