import pytest

from arcfront_voice.runtime.guardrails import Guardrails


@pytest.mark.parametrize("text, known, answering, expected", [
    ("My name is Dana Whitfield", (), False, "My name is [NAME]"),
    ("I'm Dana", (), False, "I'm [NAME]"),
    ("my name is Sean O'Brien", (), False, "my name is [NAME]"),
    ("yes Dana that's right", ("Dana Whitfield",), False, "yes [NAME] that's right"),
    ("Whitfield, correct", ("Dana Whitfield",), False, "[NAME], correct"),
    ("Dana Whitfield, wait, and", (), True, "[NAME], wait, and"),
    ("Yes, Dana", (), True, "Yes, [NAME]"),
    ("I need a cleaning on Tuesday", (), True, "I need a cleaning on Tuesday"),
    ("I'm calling about a cleaning", (), False, "I'm calling about a cleaning"),
    ("This is Tuesday morning", (), False, "This is Tuesday morning"),
    ("I can't make it", (), False, "I can't make it"),
])
def test_names_are_masked_without_eating_scheduling_words(text, known, answering, expected):
    out, _ = Guardrails(["name", "dob"]).redact_names(text, known, answering_name=answering)
    assert out == expected


def test_no_double_masking():
    out, _ = Guardrails(["name"]).redact_names("My name is Sean O'Brien", answering_name=True)
    assert "[[" not in out


def test_off_when_name_is_not_a_phi_field():
    assert Guardrails(["dob"]).redact_names("My name is Dana Whitfield") == ("My name is Dana Whitfield", 0)


def test_counts_each_redaction():
    # One name, one redaction: the known full name is matched as a unit.
    _, n = Guardrails(["name"]).redact_names("My name is Dana Whitfield", ("Dana Whitfield",))
    assert n == 1
