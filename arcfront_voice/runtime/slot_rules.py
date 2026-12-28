"""Answer checks for the live flow: is this a request to repeat, and does this answer fit the slot?

Why this exists: with no model configured, the scripted fallback used to store *whatever the caller
said* as the answer to the question just asked. A caller who said "I didn't understand" or
"can you repeat my name?" had those words stored as their name, and the appointment request went to
staff with junk in it. These rules stop that: clarification requests never fill a slot, and a value
must look like the thing it is for before it is stored.

Plain string rules, no model. They are deliberately strict: a rejected answer costs one re-ask, while a
wrong stored value reaches the front desk.
"""
from __future__ import annotations

import re
from typing import Optional

# Requests to repeat or clarify, in the languages the practices use (English, Spanish, Russian).
_CLARIFY = (
    "repeat", "say again", "say that again", "come again", "pardon", "what?", "what was that",
    "didn't understand", "did not understand", "don't understand", "didn't hear", "did you get",
    "can you repeat", "sorry, what",
    "repite", "repita", "no entendí", "no le entendí", "no entiendo", "perdón", "no oí", "cómo?", "como?",
    "не понял", "не поняла", "не понимаю", "повторите", "повтори", "не расслышал", "простите", "что?",
)

_NOT_A_NAME = {
    "yes", "no", "yeah", "nope", "sorry", "what", "ok", "okay", "fine", "hello", "hi", "pardon", "thanks",
    "thank", "understand", "repeat", "sure", "well", "um", "uh", "hmm", "si", "sí", "da", "net", "нет", "да",
}
_MONTHS = (
    "january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
    "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "nov", "dec",
    "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
    "noviembre", "diciembre",
)
_DAY_WORDS = (
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "today", "tomorrow",
    "tonight", "next", "this", "morning", "afternoon", "evening", "week", "anytime", "any day", "whenever",
    "asap", "soon", "earliest",
    "lunes", "martes", "miércoles", "miercoles", "jueves", "viernes", "sábado", "sabado", "domingo", "hoy",
    "mañana", "manana", "tarde", "noche", "semana", "cualquier",
)
_NUMERIC_DATE = re.compile(r"\b\d{1,2}\s*[/\-.]\s*\d{1,2}\s*[/\-.]\s*\d{2,4}\b")
_YEAR = re.compile(r"\b(19|20)\d{2}\b")
_DIGIT = re.compile(r"\d")


# Things a caller says *to the agent* rather than answering the question: "tell me my name",
# "you are not answering my question". These were stored as answers in a real call.
_META = (
    "tell me", "tell you my", "not answering", "answer my", "answer the", "my question",
    "you didn't", "you did not", "you are not", "you're not", "you aren't", "do you remember",
    "remember my", "what's my name", "what is my name", "name first", "before i tell",
    "did tell you", "i told you", "told you already", "already told", "already said", "i said",
    "same question", "asking me the same", "why are you asking", "not listening",
)


def is_meta(text: str) -> bool:
    low = text.lower()
    return any(marker in low for marker in _META)


def is_clarification(text: str) -> bool:
    """True when the caller is talking to the agent (repeat, clarify, complain) rather than answering."""
    low = text.lower().strip()
    return any(marker in low for marker in _CLARIFY) or is_meta(low)


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_][\w'’.\-]*", text)


_INTRO = re.compile(r"^\s*(my name is|name is|i am|i'm|it's|this is|me llamo|soy|меня зовут|я)\s+",
                    re.IGNORECASE)


def valid_name(text: str) -> bool:
    text = clean_name(text)
    if not text or len(text) > 60 or "?" in text or _DIGIT.search(text):
        return False
    words = _words(text)
    if not 1 <= len(words) <= 4:
        return False
    if all(w.lower().strip(".'’-") in _NOT_A_NAME for w in words):
        return False
    return sum(len(w) for w in words) >= 2


def valid_dob(text: str) -> bool:
    low = text.lower()
    if _NUMERIC_DATE.search(text):
        return True
    has_month = any(re.search(rf"\b{m}\b", low) for m in _MONTHS)
    return bool(_DIGIT.search(text) and (has_month or _YEAR.search(text)))


def valid_reason(text: str) -> bool:
    words = [w for w in _words(text) if w.lower() not in _NOT_A_NAME]
    return len(words) >= 1 and sum(len(w) for w in words) >= 4


def valid_day(text: str) -> bool:
    low = text.lower()
    return bool(_DIGIT.search(text) or any(re.search(rf"\b{re.escape(w)}\b", low) for w in _DAY_WORDS))


_VALIDATORS = {
    "name": valid_name,
    "dob": valid_dob,
    "reason": valid_reason,
    "date": valid_day,
}


def answer_for_slot(slot: str, text: str) -> Optional[str]:
    """The value to store for `slot`, or None. Clarification and meta-talk are never answers."""
    if not text or not text.strip() or is_clarification(text):
        return None
    value = clean_value(slot, text)
    for key, check in _VALIDATORS.items():
        if key in slot.lower():
            return value if check(value) else None
    return value if _words(value) else None


def valid_for_slot(slot: str, text: str) -> bool:
    return answer_for_slot(slot, text) is not None


# Which field a repeat request is about ("repeat my name" -> patient_name). Matched on words the
# caller uses for the field, in English, Spanish and Russian. Returns None when no field is named.
_REFERENCE = {
    "patient_name": ("name", "my name", "full name", "nombre", "имя", "зовут", "фамил"),
    "dob": ("birth", "born", "date of birth", "nacimiento", "рожден", "дата рождения"),
    "reason": ("reason", "why", "visit", "motivo", "причин", "зачем"),
    "preferred_date": ("date", "day", "time", "when", "fecha", "día", "дата", "день", "время", "когда"),
}


def referenced_slot(text: str) -> str | None:
    low = text.lower()
    for slot, words in _REFERENCE.items():
        if any(w in low for w in words):
            return slot
    return None


# ---- cleaning: store the value the caller meant, not the sentence they said it in ----
_NAME_INTROS = re.compile(
    r"\b(my name is|my name's|name is|i am|i'm|it's|it is|this is|they call me|i go by|"
    r"me llamo|soy|меня зовут|мое имя|моё имя|моя фамилия)\b|(?<![\w])я(?![\w])", re.IGNORECASE)
_DANGLING = {"and", "but", "or", "wait", "so", "the", "a", "an", "um", "uh", "like", "just", "then", "oh"}
_FILLERS = re.compile(r"\b(um+|uh+|erm|hmm+|so|yeah|yep|well|hi|hello|like)\b", re.IGNORECASE)
_DOB_LEAD = re.compile(
    r"^\s*(my (date of )?birth(day)?( is| was)?|i was born( on)?|born on|it'?s|it is|"
    r"date of birth( is)?|mi fecha de nacimiento es|fecha de nacimiento( es)?|дата рождения( -)?)\s*[:\-]?\s*",
    re.IGNORECASE)
_REASON_LEAD = re.compile(r"^\s*(my reason is|the reason is|i'?m here (for|because)|i need|i want)\s+",
                          re.IGNORECASE)
_DATE_LEAD = re.compile(r"^\s*(i'?d like|i would like|how about|let'?s say|maybe)\s+", re.IGNORECASE)


def clean_name(text: str) -> str:
    """'Sean, my name is Sean' -> 'Sean'. 'Yeah, um, Dana Whitefield' -> 'Dana Whitefield'."""
    t = _NAME_INTROS.sub(" ", text)
    t = _FILLERS.sub(" ", t)
    t = re.sub(r"[.,!?;:\"()]+", " ", t)
    out: list[str] = []
    for w in t.split():
        if out and out[-1].lower() == w.lower():
            continue  # "Sean Sean" from "Sean, my name is Sean"
        out.append(w)
    # Words left dangling by an interruption: "Dana Whitfield, wait, and" -> "Dana Whitfield"
    while out and out[-1].lower() in _DANGLING:
        out.pop()
    while out and out[0].lower() in _DANGLING:
        out.pop(0)
    # The whole name said twice ("Dana Whitefield. Dana Whitefield.") counts once.
    half = len(out) // 2
    if len(out) >= 2 and len(out) % 2 == 0 and [w.lower() for w in out[:half]] == [w.lower() for w in out[half:]]:
        out = out[:half]
    return " ".join(out)


def clean_value(slot: str, text: str) -> str:
    """Strip the wrapping words around the value for this slot. Never adds or changes content."""
    t = text.strip()
    if "name" in slot:
        t = clean_name(t)
    elif "dob" in slot:
        t = _DOB_LEAD.sub("", t)
    elif "reason" in slot:
        t = _REASON_LEAD.sub("", t)
    elif "date" in slot:
        t = _DATE_LEAD.sub("", t)
    return re.sub(r"\s+", " ", t).strip(" .,!?;:")


def split_segments(text: str) -> list[str]:
    """Split a mixed utterance at sentence ends: 'My birthday is 1985. Can you repeat my name?'."""
    return [s.strip() for s in re.split(r"[.?!;]+\s*", text) if s.strip()]


# What the caller wants from the agent when they are not answering. Used when no model is
# available, and it agrees with the model's labels when one is.
_COMPLAINT_CUES = (
    "not answering", "same question", "did tell", "told you", "already", "i said", "why are you",
    "not listening", "you are not", "you're not", "you didn't", "you did not", "answer my", "my question",
)
_READ_VERBS = ("tell me", "say", "repeat", "remember", "what", "read", "again",
               "повтор", "скаж", "напомн", "назов", "repita", "diga", "recuerda")


def request_kind(text: str) -> Optional[str]:
    """None when the text is an answer. Otherwise 'read_back', 'complaint', or 'repeat'."""
    if not is_clarification(text):
        return None
    low = text.lower()
    if any(c in low for c in _COMPLAINT_CUES):
        return "complaint"
    if referenced_slot(text) and any(v in low for v in _READ_VERBS):
        return "read_back"
    if any(marker in low for marker in _CLARIFY):
        return "repeat"
    return "complaint" if is_meta(text) else "repeat"
