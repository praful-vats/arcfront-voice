"""Turn-by-turn conversation for a live call.

The offline engine runs a simulated caller in a loop. A real call is event-driven: transcripts
arrive from the phone or browser, so this class exposes `greeting()` and `on_patient()` and the
transport calls them as turns complete.

Rules that hold regardless of model output:
  * Escalation keywords are checked before any model runs (safety floor).
  * Agent wording comes from the scripted workflow, never from a model.
  * Each caller turn is read as an answer, a request (repeat, read-back, complaint), or both.
    Only an answer fills a slot, and only after it is cleaned and validated.
  * A repeated question is never asked word for word twice in a row. Each re-ask changes wording.
  * A booking is a request for front-desk confirmation, not a confirmed appointment.
  * Turn text is PHI-redacted. Slot values are stored clean, encrypted at rest, and never appear
    in the decision trace (only field names do).

Every decision is also recorded in `trace` with a plain-language reason. The browser demo shows
this trace live, so a reviewer can see what the system did and why.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from typing import Optional

from arcfront_voice.config.schema import PracticeConfig
from arcfront_voice.observability.tracing import Tracer
from arcfront_voice.runtime.extraction import MEMORY_TURNS, Judgement, SlotExtractor
from arcfront_voice.runtime.guardrails import Guardrails
from arcfront_voice.runtime.handoff import HandoffController
from arcfront_voice.runtime.models import AgentAction, Conversation, ConversationState, Speaker, Turn
from arcfront_voice.runtime.slot_rules import (answer_for_slot, clean_value, referenced_slot,
                                               request_kind, split_segments)
from arcfront_voice.runtime.workflows import get_greeting, get_workflow

MAX_MISSES = 3
_NAME_RESTATE = re.compile(r"\b(my name is|my name's|меня зовут|me llamo)\b", re.IGNORECASE)
MAX_CLARIFY = 4   # repeat requests before we hand over to a human instead of looping
STAFF_FIELDS = {"booking_request": ("patient_name", "reason", "preferred_date")}
REQUEST_KINDS = ("repeat", "read_back", "complaint")
log = logging.getLogger("arcfront.agent")

# Short, human-sounding lines. Each re-ask uses a different line, so a repeat never sounds like
# a recording. Lines are English; other practice languages fall back to the workflow wording.
LINES = {
    "en": {
        "thanks": ["Thanks.", "Got it.", "Okay."],
        "repeat": ["Of course.", "Sure, let me ask again."],
        "complaint": ["Sorry about that.", "You're right, sorry."],
        "missed": ["Sorry, I missed that.", "Sorry, I didn't catch that."],
        "still_missed": ["Sorry, I still didn't catch that.", "I'm sorry, I'm not getting that yet."],
        "no_name": ["I don't have your name yet."],
        "noted": ["I have that noted."],
        "example": {"dob": "For example, March 14th, 1985.", "preferred_date": "For example, Tuesday morning.",
                    "patient_name": "Your first and last name, please.",
                    "reason": "For example, a cleaning or a toothache."},
    },
    "es": {
        "thanks": ["Gracias.", "Entendido."],
        "repeat": ["Claro."],
        "complaint": ["Perdone."],
        "missed": ["Perdone, no le entendí bien."],
        "still_missed": ["Perdone, todavía no le entendí."],
        "no_name": ["Todavía no tengo su nombre."],
        "noted": ["Ya lo tengo anotado."],
        "example": {},
    },
}


@dataclass
class Reply:
    text: str
    end_call: bool = False
    handoff: bool = False
    spoken: Optional[str] = None  # what TTS says, when it differs from the masked display text


class LiveSession:
    def __init__(self, cfg: PracticeConfig, guardrails: Guardrails, handoff: HandoffController,
                 extractor: Optional[SlotExtractor] = None, tracer: Optional[Tracer] = None) -> None:
        self.cfg = cfg
        self.guardrails = guardrails
        self.handoff = handoff
        self.extractor = extractor
        self.tracer = tracer or Tracer()
        self.conv = Conversation(practice_id=cfg.practice.id)
        self.wf = get_workflow(cfg.workflow.value)
        self._misses: dict[str, int] = {}
        self._clarifications = 0
        self._turn_no = 0
        self.trace: list[dict] = []

    # ---- trace ----
    def _emit(self, kind: str, why: str, **data) -> None:
        self.trace.append({"kind": kind, "why": why, "data": data, "ts": time.time()})
        # The debug log gets the same decision, minus caller text and field values.
        safe = {k: v for k, v in data.items() if k not in ("text",)}
        log.info("decision %s: %s %s", kind, why, safe)

    def drain_trace(self) -> list[dict]:
        out, self.trace = self.trace, []
        return out

    # ---- helpers ----
    def _lang(self) -> str:
        return self.cfg.language.value

    def _t(self, d: dict) -> str:
        return d.get(self._lang(), d["en"])

    def _line(self, key: str, index: int = 0) -> str:
        options = LINES.get(self._lang(), LINES["en"]).get(key) or LINES["en"][key]
        return options[index % len(options)]

    def _missing(self) -> list[str]:
        return [s for s in self.wf["required_slots"] if not self.conv.slots.get(s)]

    def _pending_slot(self) -> Optional[str]:
        last = self.conv.last_agent_turn()
        if last and isinstance(last.action, AgentAction):
            return last.action.args.get("ask_slot")
        return None

    def _known_names(self) -> list[str]:
        """Values already captured for name slots. Used to scrub them from later text."""
        return [v for k, v in self.conv.slots.items() if "name" in k.lower() and v]

    def _memory(self, pending: Optional[str]) -> dict:
        """What the model may see of the call so far: redacted turns and field names, never values."""
        earlier = self.conv.turns[:-1][-MEMORY_TURNS:]  # the current caller turn is excluded
        return {
            "asked_for": pending,
            "already_captured": sorted(self.conv.slots),
            "recent_turns": [{"speaker": t.speaker.value, "text": t.text} for t in earlier],
        }

    _reveal_name = False  # True only for the turn that reads the caller's name back

    def _agent_turn(self, text: str, slot: Optional[str], spoken: Optional[str] = None) -> Reply:
        """Store and display a turn. Names are masked, except on the turn where the caller asked
        for their name to be read back: then the transcript shows the name as it was spoken."""
        if self._reveal_name:
            display = text
        else:
            display, _ = self.guardrails.redact_names(text, self._known_names())
        self.conv.add(Turn(speaker=Speaker.AGENT, text=display,
                           action=AgentAction(kind="respond", args={"ask_slot": slot})))
        return Reply(display, spoken=spoken)

    def _question(self, slot: str) -> str:
        return self._t(self.wf["questions"][slot])

    def _readback(self, target: str) -> tuple[str, Optional[str]]:
        """A short sentence about a captured field: (display, spoken). Names are read aloud."""
        if target == "patient_name":
            name = self.conv.slots[target]
            self._reveal_name = True
            return f"Your name is {name}.", f"Your name is {name}."
        return self._line("noted"), None

    # ---- entry points ----
    def greeting(self) -> Reply:
        missing = self._missing()
        slot = missing[0] if missing else None
        hello = get_greeting(self._lang()).format(practice=self.cfg.practice.name)
        question = self._question(slot) if slot else ""
        self._emit("turn_agent", "Opening: greet the caller and ask the first missing field",
                   field=slot)
        return self._agent_turn(f"{hello} {question}".strip(), slot)

    async def on_patient(self, raw_text: str, barged: bool = False) -> Reply:
        if self.conv.is_terminal():
            return Reply("", end_call=True)
        self._reveal_name = False
        self._turn_no += 1
        text = raw_text.strip()
        redacted, leaks = self.guardrails.redact(text)
        pending_now = self._pending_slot()
        answering_name = bool(pending_now and "name" in pending_now.lower())
        redacted, name_hits = self.guardrails.redact_names(
            redacted, self._known_names(), answering_name=answering_name)
        leaks += name_hits
        self.conv.phi_redactions += leaks
        self.conv.add(Turn(speaker=Speaker.PATIENT, text=redacted, interrupted=barged,
                           events=["barge_in"] if barged else []))
        self._emit("turn_caller", "Caller turn received", text=redacted, barged=barged)
        if leaks:
            self._emit("guardrail", f"Redacted {leaks} PHI-pattern match(es) from the transcript "
                                    "before it was stored or displayed")
        if barged:
            self.conv.barge_ins += 1
            self._emit("barge_in", "Caller spoke over the agent: playback stopped, the agent "
                                   "acknowledges and carries on from where the caller changed the subject")

        # 1) Safety floor: keyword escalation before anything else.
        if self.handoff.should_escalate(text, []):
            self._emit("escalation", "Safety keyword matched. No model was consulted, "
                                     "so the call goes to a human", trigger="keyword")
            return self._handoff()

        pending = self._pending_slot()
        missing = self._missing()

        # 2) Read the turn: which fields it answers, and whether it asks for something.
        answers: dict[str, str] = {}
        request: Optional[str] = None
        if missing and self.extractor is not None:
            started = time.perf_counter()
            try:
                judgement = await self.extractor.judge(text, missing, self._memory(pending))
                latency = round((time.perf_counter() - started) * 1000)
                if judgement.emergency:
                    self._emit("escalation", "Model flagged a possible medical emergency",
                               trigger="model", prompt=judgement.prompt_version)
                    return self._handoff()
                request, answers = self._from_model(judgement, missing)
                self._emit("extraction", "Model read the message: "
                                         f"{judgement.intent}" + (f", also {judgement.also}" if judgement.also else "")
                                         + ". It never writes the reply",
                           fields_requested=missing, fields_found=sorted(answers),
                           intent=judgement.intent, also=judgement.also,
                           confidence=round(judgement.confidence, 2),
                           prompt=judgement.prompt_version, latency_ms=latency)
            except Exception as exc:
                log.warning("model call failed, using scripted fallback: %s: %s",
                            type(exc).__name__, exc)
                self.conv.notes.append("extractor_unavailable_fallback")
                answers, request = self._scripted(text, pending, missing)
                self._emit("fallback", f"Model call failed ({type(exc).__name__}). Using the scripted "
                                       "reading: the answer goes to the question just asked",
                           model_attempted=True, error=type(exc).__name__)
        else:
            answers, request = self._scripted(text, pending, missing)
            if pending:
                self._emit("fallback", "No model configured. Using the scripted reading: the answer "
                                       "goes to the question just asked",
                           model_attempted=False)

        # 3) Store only validated answers. A clear restatement of the name ("my name is Dana
        #    Whitefield") corrects a name we already hold, instead of being ignored.
        captured = []
        for slot, value in answers.items():
            if slot in missing and value:
                self.conv.slots[slot] = value
                captured.append(slot)
                self._emit("slot", f"Captured '{slot}' (value kept encrypted, not shown)", field=slot)
        correction = self._name_restatement(text, answers)
        if correction:
            self.conv.slots["patient_name"] = correction
            captured.append("patient_name")
            self._emit("slot", "Caller restated their name. Updated 'patient_name' (value kept encrypted)",
                       field="patient_name", correction=True)
        if pending and self.conv.slots.get(pending):
            self._misses.pop(pending, None)

        # 4) Compose the reply. Acknowledge what was captured, answer any request, then either move
        #    on or re-ask in new words.
        return self._respond(text, pending, captured, request, barged)

    def finish(self) -> Conversation:
        if not self.conv.is_terminal():
            self.conv.state = ConversationState.ENDED
        return self.conv

    # ---- reading a turn ----
    def _from_model(self, judgement: Judgement, missing: list[str]) -> tuple[Optional[str], dict[str, str]]:
        request = None
        if judgement.intent in ("repeat_request", "read_back", "complaint"):
            request = {"repeat_request": "repeat"}.get(judgement.intent, judgement.intent)
        elif judgement.also:
            request = {"repeat_request": "repeat"}.get(judgement.also, judgement.also)
        answers = {}
        for slot, value in judgement.slots.items():
            if slot in missing:
                cleaned = answer_for_slot(slot, value)
                if cleaned:
                    answers[slot] = cleaned
        return request, answers

    def _name_restatement(self, text: str, answers: dict[str, str]) -> Optional[str]:
        """A new, valid full name after 'my name is', when we already hold a name and it differs."""
        if "patient_name" not in self.conv.slots or "patient_name" in answers:
            return None
        if not _NAME_RESTATE.search(text):
            return None
        value = answer_for_slot("patient_name", text)
        if value and value.lower() != str(self.conv.slots["patient_name"]).lower():
            return value
        return None

    def _scripted(self, text: str, pending: Optional[str], missing: list[str]
                  ) -> tuple[dict[str, str], Optional[str]]:
        """No model: read the turn with the rules. Mixed turns are split at sentence ends, so
        'My birthday is March 14th, 1985. Can you repeat my name?' gives the date and a request."""
        request = request_kind(text) if pending else None
        answers: dict[str, str] = {}
        if pending and pending in missing:
            candidates = [text] if request is None else split_segments(text)
            for seg in candidates:
                if request_kind(seg) is not None:
                    continue  # this sentence is the request, not the answer
                value = answer_for_slot(pending, seg)
                if value:
                    answers[pending] = value
                    break
        return answers, request

    # ---- composing the reply ----
    def _respond(self, text: str, pending: Optional[str], captured: list[str],
                 request: Optional[str], barged: bool) -> Reply:
        display_parts: list[str] = []
        spoken_parts: list[str] = []
        spoke_raw = False

        if request == "read_back":
            target = referenced_slot(text) or "patient_name"
            if target == pending:
                request = "repeat"  # "repeat the date" while we ask for the date is just a repeat
            elif target in self.conv.slots:
                shown, said = self._readback(target)
                display_parts.append(shown)
                spoken_parts.append(said or shown)
                spoke_raw = spoke_raw or said is not None
            else:
                display_parts.append(self._line("no_name") if target == "patient_name" else self._line("missed"))
                spoken_parts.append(display_parts[-1])
            if target != pending:
                self._emit("reask", "Caller asked me to read back a field. Reading back what is stored "
                                    "(the name is shown in full on this turn)" if target in self.conv.slots else
                                    "Caller asked for a field I do not have yet", field=target)

        if request == "complaint":
            display_parts.append(self._line("complaint"))
            spoken_parts.append(display_parts[-1])
            self._emit("reask", "Caller is talking to me, not answering. I apologise and carry on, "
                                "and store nothing from this turn", field=pending)
        elif request == "repeat":
            self._clarifications += 1
            if self._clarifications > MAX_CLARIFY:
                self._emit("escalation", f"Caller asked for a repeat {MAX_CLARIFY} times. "
                                         "Escalating rather than looping", trigger="repeated_clarification")
                return self._handoff()
            if not captured:
                display_parts.append(self._line("repeat", self._clarifications - 1))
                spoken_parts.append(display_parts[-1])
                self._emit("reask", "Caller asked me to repeat. I repeat the question in new words "
                                    "and store nothing from this turn", field=pending)

        if captured and not display_parts and self._missing():
            # After an interruption, acknowledge that the caller had the floor; otherwise a short thanks.
            display_parts.append(self._line("repeat", 0) if barged else self._line("thanks", self._turn_no))
            spoken_parts.append(display_parts[-1])

        if captured and self._missing():
            # Captured this turn: move on, after any acknowledgement above.
            return self._advance(display_parts, spoken_parts, spoke_raw)

        if captured and not self._missing():
            return self._advance(display_parts, spoken_parts, spoke_raw)

        if request is not None and pending:
            # A request with nothing captured: answer it and ask the pending question again, in new words.
            question = self._question(pending)
            if request == "repeat" and not display_parts:
                display_parts.append(self._line("repeat", self._clarifications - 1))
            return self._turn_reply(display_parts + [question], spoken_parts + [question], spoke_raw, pending)

        # No answer, no request: the question is still open. Re-ask, and escalate after repeated misses.
        if pending:
            self._misses[pending] = self._misses.get(pending, 0) + 1
            if self._misses[pending] >= MAX_MISSES:
                self._emit("escalation", f"No usable answer after {MAX_MISSES} tries. "
                                         "Escalating rather than looping", trigger="repeated_misses")
                return self._handoff()
            attempt = self._misses[pending]
            self._emit("reask", f"Answer for '{pending}' not captured. Re-asking in new words "
                                f"(try {attempt + 1} of {MAX_MISSES})", field=pending)
            return self._reask(pending, attempt)
        return self._advance(display_parts, spoken_parts, spoke_raw)

    def _reask(self, slot: str, attempt: int) -> Reply:
        apology = self._line("missed") if attempt <= 1 else self._line("still_missed")
        example = LINES.get(self._lang(), LINES["en"])["example"].get(slot, "") if attempt >= 2 else ""
        text = " ".join(p for p in (apology, self._question(slot), example) if p)
        return self._agent_turn(text, slot)

    def _turn_reply(self, display_parts: list[str], spoken_parts: list[str], spoke_raw: bool,
                    slot: Optional[str]) -> Reply:
        display = " ".join(p for p in display_parts if p)
        spoken = " ".join(p for p in spoken_parts if p) if spoke_raw else None
        return self._agent_turn(display, slot, spoken=spoken)

    def _advance(self, display_parts: list[str], spoken_parts: list[str], spoke_raw: bool) -> Reply:
        missing = self._missing()
        if missing:
            slot = missing[0]
            self._emit("question", f"Next missing field: '{slot}'", field=slot)
            return self._turn_reply(display_parts + [self._question(slot)],
                                    spoken_parts + [self._question(slot)], spoke_raw, slot)
        self.conv.state = ConversationState.BOOKED
        staff_fields = [f for f in STAFF_FIELDS["booking_request"] if f in self.conv.slots]
        self._emit("booking_request", "All fields captured. Sent to the front desk as a request "
                                      "for confirmation, not as a confirmed booking",
                   staff_receives=staff_fields, withheld=["dob"] if "dob" in self.conv.slots else [])
        closing = [self._t(self.wf["confirm"]), self._t(self.wf["done"])]
        reply = self._turn_reply(display_parts + closing, spoken_parts + closing, spoke_raw, None)
        reply.end_call = True
        return reply

    def _handoff(self) -> Reply:
        turn = self.handoff.perform(self.conv)
        self.conv.add(turn)
        self._emit("handoff", "Transferred to a human. The staff queue receives the minimum "
                              "fields needed", target=self.handoff.cfg.target)
        return Reply(turn.text, handoff=True)
