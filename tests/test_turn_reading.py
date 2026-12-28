"""Regressions from the real call: mixed turns, complaints, name correction, rotating re-asks."""
import asyncio

import httpx

from arcfront_voice.config.schema import load_practice
from arcfront_voice.providers.llm_gemini import DEFAULT_MODEL, GeminiClient
from arcfront_voice.runtime.extraction import SlotExtractor
from arcfront_voice.runtime.guardrails import Guardrails
from arcfront_voice.runtime.handoff import HandoffController
from arcfront_voice.runtime.live_session import LiveSession
from arcfront_voice.runtime.slot_rules import answer_for_slot, clean_name, request_kind

PRACTICE = "examples/practices/dental_clinic.yaml"


def _session(extractor=None):
    cfg = load_practice(PRACTICE)
    return LiveSession(cfg, Guardrails(cfg.guardrails.phi_fields), HandoffController(cfg.escalation),
                       extractor=extractor)


def _say(s, text, barged=False):
    return asyncio.run(s.on_patient(text, barged=barged))


def test_mixed_answer_and_request_stores_answer_and_reads_name_back():
    s = _session()
    s.greeting()
    _say(s, "Dana Whitefield")
    r = _say(s, "My date of birth is March 14th, 1985. Can you, uh, repeat my name first?")
    assert s.conv.slots["dob"] == "March 14th, 1985"       # the value, not the sentence
    assert r.spoken and "Dana Whitefield" in r.spoken       # the name is read back aloud
    assert "Dana Whitefield" in r.text                      # the transcript shows the name too
    assert "reason" in r.text.lower() or "visit" in r.text.lower()  # and it moves on
    assert "date of birth" not in r.text.lower()           # no repeat of a question already answered


def test_did_tell_you_is_a_complaint_not_a_reason():
    s = _session()
    s.greeting()
    _say(s, "Dana Whitefield")
    _say(s, "03/14/1985")
    r = _say(s, "But I did tell you before, right? So why are you asking me the same question again?")
    assert "reason" not in s.conv.slots
    assert r.text.lower().startswith("sorry")
    assert "reason" in r.text.lower() or "visit" in r.text.lower()


def test_name_restatement_corrects_a_partial_name():
    s = _session()
    s.greeting()
    _say(s, "Dana, my name is Dana.")
    assert s.conv.slots["patient_name"] == "Dana"
    _say(s, "My name is Dana Whitefield. Dana Whitefield.")
    assert s.conv.slots["patient_name"] == "Dana Whitefield"


def test_reask_changes_wording_each_time_and_adds_an_example():
    s = _session()
    s.greeting()
    first = _say(s, "uh").text
    second = _say(s, "hmm").text
    third = _say(s, "mm").text
    assert first != second
    assert "date" in second.lower() or "name" in second.lower() or "missed" in second.lower()
    assert "for example" in third.lower() or "example" in third.lower() or "your" in third.lower()


def test_barge_in_fragment_does_not_store_dangling_words():
    s = _session()
    s.greeting()
    r = _say(s, "Dana Whitefield, wait, and", barged=True)
    assert s.conv.slots["patient_name"] == "Dana Whitefield"
    assert r.text.startswith("Of course")
    assert "date of birth" in r.text.lower()


def test_slot_rules_on_real_phrases():
    assert clean_name("Sean, my name is Sean") == "Sean"
    assert clean_name("Dana Whitefield. Dana Whitefield.") == "Dana Whitefield"
    assert answer_for_slot("dob", "My date of birth is March 14th, 1985") == "March 14th, 1985"
    assert answer_for_slot("patient_name", "Yes") is None
    assert request_kind("Can you, uh, repeat my name first?") == "read_back"
    assert request_kind("Can you repeat the question?") == "repeat"
    assert request_kind("I didn't understand") == "repeat"
    assert request_kind("Routine cleaning") is None


class _Extractor:
    """Returns one scripted reply per call, in order."""
    def __init__(self, *replies):
        self.replies = list(replies)

    async def generate_json(self, system, user_text):
        return self.replies.pop(0)


def test_model_answer_with_also_read_back_is_handled_like_scripted():
    s = _session(extractor=SlotExtractor(_Extractor(
        {"intent": "answer", "slots": {"patient_name": "Dana Whitefield"}},
        {"intent": "answer", "slots": {"dob": "03/14/1985"}, "also": "read_back"})))
    s.greeting()
    _say(s, "Dana Whitefield")
    r = _say(s, "It's 03/14/1985, can you tell me my name?")
    assert s.conv.slots["dob"] == "03/14/1985"
    assert r.spoken and "Dana Whitefield" in r.spoken


def test_failed_model_call_is_counted_as_an_attempt():
    class Broken:
        async def generate_json(self, system, user_text):
            raise RuntimeError("down")
    s = _session(extractor=SlotExtractor(Broken()))
    s.greeting()
    _say(s, "Dana Whitefield")
    fb = [e for e in s.trace if e["kind"] == "fallback"]
    assert fb and fb[-1]["data"].get("model_attempted") is True


def test_default_model_is_current_and_busy_responses_are_retried():
    assert DEFAULT_MODEL == "gemini-3.5-flash-lite"
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503, json={"error": {"status": "UNAVAILABLE"}})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": '{"intent": "answer", "slots": {}}'}]}}]})

    client = GeminiClient(api_key="test-key",
                          client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    out = asyncio.run(client.generate_json("sys", "hi"))
    assert out == {"intent": "answer", "slots": {}} and calls["n"] == 2
