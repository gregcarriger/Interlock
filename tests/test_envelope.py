from interlock.envelope import (
    EnvelopeRegistry,
    EnvelopeStatus,
    TagEnvelope,
    extract_tag_value,
)


def test_out_of_range_high_and_low():
    env = TagEnvelope("TIC-101", min=50, max=300, units="degC")
    assert env.check(2500).status == EnvelopeStatus.OUT_OF_RANGE  # fat-finger
    assert env.check(10).status == EnvelopeStatus.OUT_OF_RANGE
    assert env.check(2500).unsafe


def test_in_range_is_ok():
    env = TagEnvelope("TIC-101", min=50, max=300)
    c = env.check(180)
    assert c.status == EnvelopeStatus.OK
    assert not c.unsafe


def test_near_limit_is_soft():
    env = TagEnvelope("TIC-101", min=50, max=300)  # span 250, 5% margin = 12.5
    assert env.check(295).status == EnvelopeStatus.NEAR_LIMIT
    assert env.check(55).status == EnvelopeStatus.NEAR_LIMIT
    assert not env.check(295).unsafe


def test_safety_critical_always_unsafe():
    env = TagEnvelope("PIC-305", min=0, max=15, safety_critical=True)
    c = env.check(5)  # in range, but safety-critical
    assert c.status == EnvelopeStatus.SAFETY_CRITICAL
    assert c.unsafe


def test_rate_exceeded_needs_current():
    env = TagEnvelope("TIC-101", min=0, max=1000, max_rate=50)
    assert env.check(200, current=100).status == EnvelopeStatus.RATE_EXCEEDED
    assert env.check(140, current=100).status in (EnvelopeStatus.OK, EnvelopeStatus.NEAR_LIMIT)


def test_registry_unknown_tag_and_non_numeric():
    reg = EnvelopeRegistry.default()
    assert reg.check("ZZZ-999", 123).status == EnvelopeStatus.UNKNOWN_TAG
    assert reg.check("TIC-101", "not-a-number").status == EnvelopeStatus.UNKNOWN_TAG


def test_default_registry_has_demo_tags():
    reg = EnvelopeRegistry.default()
    assert {"TIC-101", "FIC-203", "PIC-305"} <= set(reg.tags)
    assert reg.tags["PIC-305"].safety_critical is True


def test_extract_tag_value_shapes():
    assert extract_tag_value({"tag": "TIC-101", "value": 250}) == ("TIC-101", 250)
    assert extract_tag_value({"tag_name": "FIC-203", "setpoint": 10}) == ("FIC-203", 10)
    assert extract_tag_value({"summary": "no tag here"}) == (None, None)
    assert extract_tag_value("not a dict") == (None, None)
