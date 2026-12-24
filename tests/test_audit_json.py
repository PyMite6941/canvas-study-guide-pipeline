import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import audit_json  # noqa: E402


def test_last_object_and_cleared_entries_dropped():
    reply = ('thinking... {"verdict": "PASS"}\n{"verdict": "FAIL", "unsupported_claims": ['
             '{"question": "Q1", "issue": "Source says the same. This is SUPPORTED."},'
             '{"question": "Q2", "issue": "Leaves out the border-state exception."}], "notes": ""}')
    a = audit_json.clean(reply)
    assert a["verdict"] == "FAIL"
    assert a["unsupported_claims"] == ["Q2 - Leaves out the border-state exception."]


def test_broken_json_keeps_verdict_and_salvages_entries():
    reply = ('{"verdict": "FAIL", "unsupported_claims": [{"question": "Q1", "issue": "Not in the source."},'
             '{"question": "Q2", "issue": "Mark as SUPPORTED."} "notes": broken')
    a = audit_json.clean(reply)
    assert a["verdict"] == "FAIL" and a["unsupported_claims"] == ["Q1: Not in the source."]


def test_unreadable_reply_stays_unparseable():
    assert audit_json.clean("no json here")["verdict"] == "UNPARSEABLE"
