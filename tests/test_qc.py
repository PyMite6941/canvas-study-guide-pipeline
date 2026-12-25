import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import qc  # noqa: E402


def setup(tmp_path, monkeypatch, draft):
    for d in ("guides", "sources", "out"):
        (tmp_path / d).mkdir()
    (tmp_path / "guides" / "t-m1.md").write_text(
        "# t\n\n## Lesson 1\n\nWho wrote the Declaration of Independence?\n\nWhat did the Stamp Act tax?\n", encoding="utf-8")
    (tmp_path / "sources" / "t-m1.md").write_text(
        "## Lesson 1\n\nThomas Jefferson drafted the Declaration of Independence in 1776 in Philadelphia.\n\n"
        "The Stamp Act of 1765 taxed printed paper such as newspapers and legal documents in the colonies.\n",
        encoding="utf-8")
    (tmp_path / "out" / "t-m1-draft.md").write_text(draft, encoding="utf-8")
    monkeypatch.setattr(qc, "ROOT", tmp_path)
    monkeypatch.setattr(qc, "OUT", tmp_path / "out")
    import grade
    monkeypatch.setattr(grade, "ROOT", tmp_path, raising=False)


DRAFT = ("# t\n\n## Lesson 1\n\nWho wrote the Declaration of Independence?\n\nThomas Jefferson drafted it in 1776.\n\n"
         "What did the Stamp Act tax?\n\nNapoleon Bonaparte invaded Moscow with cavalry regiments.\n")


def test_qc_flags_answers_the_material_does_not_back(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch, DRAFT)
    rep = qc.check("t-m1")
    assert rep["answers"] == 2 and rep["supported"] == 1 and rep["unsupported"] == 1
    assert "Napoleon" in rep["flagged"][0]["answer"]


def test_mark_gaps_sends_unsupported_answers_to_second_look(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch, DRAFT)
    out = tmp_path / "marked.md"
    assert qc.mark_gaps("t-m1", tmp_path / "out" / "t-m1-draft.md", out) == 1
    text = out.read_text(encoding="utf-8")
    assert "Napoleon" not in text and "Not covered in the materials" in text and "Jefferson" in text


def test_mark_audit_marks_only_the_flagged_answer(tmp_path, monkeypatch):
    setup(tmp_path, monkeypatch, DRAFT.replace("Napoleon Bonaparte invaded Moscow with cavalry regiments.",
                                               "It taxed printed paper."))
    audit = tmp_path / "audit.json"
    audit.write_text('{"verdict": "FAIL", "unsupported_claims": [], "notes": "The Stamp Act answer leaves out '
                     'that the tax applied to newspapers and legal documents. The Declaration answer is supported."}',
                     encoding="utf-8")
    out, hints = tmp_path / "m.md", tmp_path / "h.json"
    assert qc.mark_audit("t-m1", audit, tmp_path / "out" / "t-m1-draft.md", out, hints) == 1
    text = out.read_text(encoding="utf-8")
    assert "It taxed printed paper." not in text and "Jefferson" in text
    import json
    h = json.loads(hints.read_text(encoding="utf-8"))
    assert list(h) == ["What did the Stamp Act tax?"] and h["What did the Stamp Act tax?"]["original"] == "It taxed printed paper."


def test_audit_problems_ignores_a_fail_that_names_nothing(tmp_path):
    a = tmp_path / "a.json"
    a.write_text('{"verdict": "FAIL", "unsupported_claims": [], "notes": "Fort Sumter question: this is supported. '
                 'Bull Run question: supported. Women question: Not covered is a valid PASS response per rule 6."}',
                 encoding="utf-8")
    assert qc.audit_problems(a) == []
    a.write_text('{"verdict": "FAIL", "unsupported_claims": [], "notes": "The Emancipation answer leaves out '
                 'that border states were exempt."}', encoding="utf-8")
    assert len(qc.audit_problems(a)) == 1
