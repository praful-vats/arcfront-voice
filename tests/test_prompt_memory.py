"""Intent prompt with session memory: what the model sees, and what code does with its answer."""
import asyncio
import json

from arcfront_voice.config.schema import load_practice
from arcfront_voice.runtime.extraction import PROMPT_VERSION, SlotExtractor, parse_judgement
from arcfront_voice.runtime.guardrails import Guardrails
from arcfront_voice.runtime.handoff import HandoffController
from arcfront_voice.runtime.live_session import LiveSession

PRACTICE = "examples/practices/dental_clinic.yaml"


class RecordingLLM:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    async def generate_json(self, system, user_text):
        self.calls.append((system, user_text))
        reply = self.replies.pop(0) if self.replies else {}
        if isinstance(reply, Exception):
            raise reply
        return reply


def _session(replies):
    cfg = load_practice(PRACTICE)
    llm = RecordingLLM(replies)
    s = LiveSession(cfg, Guardrails(cfg.guardrails.phi_fields), HandoffController(cfg.escalation),
                    extractor=SlotExtractor(llm))
    return s, llm


def _payload(llm, i=-1):
    return json.loads(llm.calls[i][1])


def test_model_sees_memory_of_the_call_but_no_values():
    s, llm = _session([
        {"intent": "answer", "slots": {"patient_name": "Dana Whitfield"}},
        {"intent": "answer", "slots": {"dob": "03/14/1985"}},
    ])
    s.greeting()
    asyncio.run(s.on_patient("My name is Dana Whitfield"))
    asyncio.run(s.on_patient("03/14/1985"))
    p = _payload(llm)
    assert p["asked_for"] == "dob"
    assert p["already_captured"] == ["patient_name"]
    assert any("Your" in t["text"] or "name" in t["text"].lower() for t in p["recent_turns"])
    blob = llm.calls[-1][1]
    assert "Dana" not in blob and "Whitfield" not in blob      # no stored value leaks to the model
    assert "03/14/1985" not in blob.split("caller_message")[0]  # the current answer is only the message


def test_system_prompt_states_the_rules_and_version():
    assert "Only an \"answer\" may fill slots" in SlotExtractor.judge.__globals__["SYSTEM"]
    s, llm = _session([{"intent": "answer", "slots": {}}])
    s.greeting()
    asyncio.run(s.on_patient("hello there"))
    assert PROMPT_VERSION in {e["data"].get("prompt") for e in s.trace if e["kind"] == "extraction"}


def test_model_complaint_is_not_stored_even_with_slots():
    s, llm = _session([
        {"intent": "answer", "slots": {"patient_name": "Dana Whitfield"}},
        {"intent": "answer", "slots": {"dob": "03/14/1985"}},
        {"intent": "complaint", "slots": {"reason": "tell me the name first"}},
    ])
    s.greeting()
    asyncio.run(s.on_patient("Dana Whitfield"))
    asyncio.run(s.on_patient("03/14/1985"))
    reply = asyncio.run(s.on_patient("that is not what I meant, forget that and skip it"))
    assert "reason" not in s.conv.slots
    assert "of course" in reply.text.lower() or "sorry" in reply.text.lower()
    assert any(e["kind"] == "extraction" and e["data"].get("intent") == "complaint" for e in s.trace)


def test_model_answer_with_invalid_value_is_rejected_by_code():
    s, llm = _session([
        {"intent": "answer", "slots": {"patient_name": "Dana Whitfield"}},
        {"intent": "answer", "slots": {"dob": "I don't know"}},
    ])
    s.greeting()
    asyncio.run(s.on_patient("Dana Whitfield"))
    asyncio.run(s.on_patient("I don't know"))
    assert "dob" not in s.conv.slots


def test_model_repeat_request_is_routed_to_clarify_without_model_slots():
    s, llm = _session([
        {"intent": "answer", "slots": {"patient_name": "Dana Whitfield"}},
        {"intent": "repeat_request", "slots": {"dob": "03/14/1985"}},
    ])
    s.greeting()
    asyncio.run(s.on_patient("Dana Whitfield"))
    reply = asyncio.run(s.on_patient("I am not sure I follow what you need from me"))
    assert "dob" not in s.conv.slots
    assert "date of birth" in reply.text.lower()


def test_emergency_from_model_still_escalates():
    s, llm = _session([{"intent": "emergency", "slots": {}, "emergency": True}])
    s.greeting()
    reply = asyncio.run(s.on_patient("my chest feels tight and heavy"))
    assert reply.handoff


def test_model_failure_falls_back_to_scripted_path():
    s, llm = _session([RuntimeError("down")])
    s.greeting()
    asyncio.run(s.on_patient("Dana Whitfield"))
    assert s.conv.slots.get("patient_name") == "Dana Whitfield"
    assert any(e["kind"] == "fallback" for e in s.trace)


def test_parse_judgement_guards_bad_output():
    assert parse_judgement("nonsense", ["dob"]).valid is False
    j = parse_judgement({"intent": "made up", "slots": {"dob": "x"}, "confidence": "high"}, ["dob"])
    assert j.intent == "other" and j.slots == {} and j.confidence == 0.0
    j = parse_judgement({"intent": "answer", "slots": {"dob": "1985"}, "confidence": 9}, ["dob"])
    assert j.slots == {"dob": "1985"} and j.confidence == 1.0
    assert parse_judgement({"intent": "other", "emergency": True}, []).emergency is True
