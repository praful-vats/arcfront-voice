import json

from arcfront_voice.runtime.decision_export import SCHEMA, to_jsonl, to_records


def _events():
    return [
        {"kind": "turn_caller", "why": "Caller turn received", "ts": 1_700_000_000.0,
         "data": {"text": "My name is Dana Whitfield", "barged": False}},
        {"kind": "slot", "why": "Captured 'patient_name' (value kept encrypted, not shown)",
         "ts": 1_700_000_001.0, "data": {"field": "patient_name", "value": "Dana Whitfield"}},
        {"kind": "question", "why": "Next missing field: 'dob'", "ts": 1_700_000_002.0,
         "data": {"field": "dob"}},
    ]


def test_records_link_situation_decision_and_outcome():
    recs = to_records(_events(), call_id="c1", practice="dental_clinic")
    assert [r["decision"] for r in recs] == ["turn_caller", "slot", "question"]
    assert recs[0]["situation"] == "call_start" and recs[0]["outcome"] == "slot"
    assert recs[1]["situation"] == "turn_caller" and recs[1]["outcome"] == "question"
    assert recs[2]["outcome"] == "call_end"
    assert all(r["schema"] == SCHEMA and r["call_id"] == "c1" for r in recs)


def test_caller_text_and_field_values_never_exported():
    out = to_jsonl(to_records(_events(), call_id="c1"))
    assert "Dana" not in out and "Whitfield" not in out
    assert "patient_name" in out  # field names are fine
    slot = json.loads(out.splitlines()[1])
    assert slot["data"] == {"field": "patient_name"}


def test_jsonl_is_one_valid_json_object_per_line():
    lines = to_jsonl(to_records(_events())).splitlines()
    assert len(lines) == 3
    for line in lines:
        assert isinstance(json.loads(line), dict)


def test_empty_trace_exports_nothing():
    assert to_jsonl(to_records([])) == ""
