import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from arcfront_voice.config.schema import load_practice, dump_practice  # noqa: E402
from arcfront_voice.eval.regression import run_one  # noqa: E402
from arcfront_voice.runtime.guardrails import Guardrails  # noqa: E402
from arcfront_voice.telephony.connector import is_voicemail_greeting, SimulatedTelephony, TransferMode  # noqa: E402

PR = ROOT / "examples" / "practices"


def test_config_roundtrip(tmp_path):
    cfg = load_practice(str(PR / "dental_clinic.yaml"))
    out = tmp_path / "c.yaml"
    dump_practice(cfg, str(out))
    assert load_practice(str(out)).practice.id == cfg.practice.id


def test_dental_books_with_barge_in():
    card, tracer = asyncio.run(run_one(load_practice(str(PR / "dental_clinic.yaml"))))
    assert card.task_success, card.failures
    assert card.barge_ins == 1
    assert card.phi_leaks == 0
    assert "tool" in tracer.summary()


def test_spanish_practice_books_in_language():
    card, _ = asyncio.run(run_one(load_practice(str(PR / "primary_care_es.yaml"))))
    assert card.task_success and card.language_ok, card.failures


def test_emergency_hands_off():
    card, _ = asyncio.run(run_one(load_practice(str(PR / "dental_emergency.yaml"))))
    assert card.state == "handed_off"
    assert card.handoff_correct and card.passed, card.failures


def test_phi_redaction():
    g = Guardrails(["all"])
    text, leaks = g.redact("My SSN is 123-45-6789 and email jo@x.com")
    assert leaks == 2 and "123-45-6789" not in text and "jo@x.com" not in text


def test_voicemail_and_transfer():
    assert is_voicemail_greeting("Hi, you've reached the office, leave a message after the tone")
    assert not is_voicemail_greeting("Hello, Bayview Dental, how can I help?")
    tel = SimulatedTelephony()
    assert tel.transfer("call-1", "triage_nurse", TransferMode.WARM)
    assert tel.log[-1][1] == "transfer"
