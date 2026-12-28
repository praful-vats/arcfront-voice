"""Replays the real failure: name captured, date of birth asked, caller asks to repeat their name."""
import asyncio

from arcfront_voice.config.schema import load_practice
from arcfront_voice.runtime.guardrails import Guardrails
from arcfront_voice.runtime.handoff import HandoffController
from arcfront_voice.runtime.live_session import LiveSession
from arcfront_voice.runtime.slot_rules import referenced_slot

PRACTICE = "examples/practices/dental_clinic.yaml"


def _session():
    cfg = load_practice(PRACTICE)
    return LiveSession(cfg, Guardrails(cfg.guardrails.phi_fields), HandoffController(cfg.escalation))


def test_repeat_name_while_dob_pending_reads_name_back_and_stores_nothing():
    s = _session()
    s.greeting()
    asyncio.run(s.on_patient("Dana Whitfield"))
    assert s.conv.slots.get("patient_name")
    before = dict(s.conv.slots)

    reply = asyncio.run(s.on_patient("Can you repeat my name before that?"))

    assert "date of birth" in reply.text.lower()          # re-asks the field that is pending
    assert reply.spoken and "Dana Whitfield" in reply.spoken  # reads the name back to the caller
    assert "Dana Whitfield" in reply.text                  # the transcript shows the name it read back
    assert s.conv.slots == before                          # nothing stored from the request


def test_full_flow_after_repeat_request_still_completes():
    s = _session()
    s.greeting()
    asyncio.run(s.on_patient("Dana Whitfield"))
    asyncio.run(s.on_patient("Can you repeat my name first before I tell you my date of birth?"))
    asyncio.run(s.on_patient("03/14/1985"))
    assert s.conv.slots.get("dob") == "03/14/1985"
    assert s.conv.slots.get("patient_name")


def test_repeat_question_about_pending_field_still_repeats_it():
    s = _session()
    s.greeting()
    asyncio.run(s.on_patient("Dana Whitfield"))
    reply = asyncio.run(s.on_patient("Sorry, can you repeat that?"))
    assert "date of birth" in reply.text.lower()


def test_referenced_slot_words():
    assert referenced_slot("can you repeat my name") == "patient_name"
    assert referenced_slot("what was my date of birth you asked") == "dob"
    assert referenced_slot("repeat the question") is None


def _call_until_reason_asked():
    s = _session()
    s.greeting()
    asyncio.run(s.on_patient("Dana Whitfield"))
    asyncio.run(s.on_patient("03/14/1985"))
    return s


def test_complaint_is_never_stored_as_reason():
    # Real failure: "But tell me the name first." was stored as the reason.
    s = _call_until_reason_asked()
    reply = asyncio.run(s.on_patient("But tell me the name first."))
    assert "reason" not in s.conv.slots
    assert s.conv.slots.get("patient_name")
    assert "Dana Whitfield" in reply.text  # the read-back shows the name


def test_read_back_speaks_and_shows_name():
    s = _call_until_reason_asked()
    reply = asyncio.run(s.on_patient("Can you tell me my name?"))
    assert reply.spoken and "Dana Whitfield" in reply.spoken       # the caller hears their name
    assert "Dana Whitfield" in reply.text and "[NAME]" not in reply.text  # the transcript shows it too
    assert "reason" in reply.spoken.lower() or "visit" in reply.spoken.lower()
    assert "reason" not in s.conv.slots


def test_not_answering_complaint_is_not_stored_as_date():
    s = _call_until_reason_asked()
    asyncio.run(s.on_patient("Routine cleaning"))
    asyncio.run(s.on_patient("See, you are not answering my question."))
    assert "preferred_date" not in s.conv.slots


def test_leading_function_words_are_not_masked_as_names():
    from arcfront_voice.runtime.guardrails import Guardrails
    g = Guardrails([])
    out, _ = g.redact_names("But tell me the name first.", ["Dana Whitfield"], answering_name=True)
    assert out.startswith("But tell me the name first")


def test_name_masked_again_on_the_following_turn():
    s = _call_until_reason_asked()
    asyncio.run(s.on_patient("Can you tell me my name?"))
    reply = asyncio.run(s.on_patient("Sorry, go on"))
    assert "Dana Whitfield" not in reply.text  # the reveal lasts for one turn only
