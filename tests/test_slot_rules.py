import pytest

from arcfront_voice.runtime.slot_rules import is_clarification, valid_for_slot


@pytest.mark.parametrize("text", [
    "Я не понял. Я", "не понял", "Can you repeat my name?", "No, can you repeat my name?",
    "I didn't understand", "what?", "pardon", "repita por favor", "no entendí", "повторите",
])
def test_clarification_requests_detected(text):
    assert is_clarification(text)


@pytest.mark.parametrize("text", ["Dana Whitfield", "routine cleaning", "03/14/1985"])
def test_answers_are_not_clarifications(text):
    assert not is_clarification(text)


@pytest.mark.parametrize("slot, text, ok", [
    ("patient_name", "Dana Whitfield", True),
    ("patient_name", "My name is Dana Whitfield", True),
    ("patient_name", "Иван Петров", True),
    ("patient_name", "Меня зовут Иван", True),
    ("patient_name", "Я не понял. Я", False),
    ("patient_name", "Can you repeat my name?", False),
    ("patient_name", "yes", False),
    ("patient_name", "sorry", False),
    ("dob", "03/14/1985", True),
    ("dob", "March 14th 1985", True),
    ("dob", "14 de marzo de 1985", True),
    ("dob", "I don't know", False),
    ("dob", "routine cleaning", False),
    ("reason", "routine cleaning", True),
    ("reason", "sorry", False),
    ("reason", "repeat", False),
    ("preferred_date", "next Tuesday morning", True),
    ("preferred_date", "anytime", True),
    ("preferred_date", "mañana", True),
    ("preferred_date", "asdf", False),
    ("preferred_date", "Я не понял", False),
])
def test_slot_values_must_fit_the_slot(slot, text, ok):
    assert valid_for_slot(slot, text) is ok


@pytest.mark.parametrize("text", [
    "But tell me the name first.", "See, you are not answering my question.",
    "Tell me my name", "Do you remember my name?",
])
def test_meta_talk_is_never_an_answer(text):
    from arcfront_voice.runtime.slot_rules import is_meta
    assert is_meta(text)
    for slot in ("patient_name", "reason", "preferred_date", "dob"):
        assert not valid_for_slot(slot, text)
