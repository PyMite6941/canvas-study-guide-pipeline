"""Guides with charts and "Explain..." prompts (not only "?" questions)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import fill_docx  # noqa: E402
import grade  # noqa: E402

GUIDE = """# Study Guide - x Module 1

## Lesson 1

Record important information about the tribes in each region.

| The Southwest |  |
| The Northeast |  |

Explain how the Spanish and the Native Americans viewed each other.

What are the three main motivations for exploration?

Record any additional notes you would like to include (optional).
"""

DRAFT = """# Study Guide - x Module 1

## Lesson 1

Record important information about the tribes in each region.

| The Southwest | Pueblo farmers built adobe homes. |
| The Northeast | Iroquois lived in longhouses. |

Explain how the Spanish and the Native Americans viewed each other.
The Spanish saw them as people to convert.

What are the three main motivations for exploration?
God, gold, and glory.
"""


def test_prompts_are_questions_but_chart_intros_are_not():
    qs = grade.parse_guide(GUIDE)
    assert qs == ["Explain how the Spanish and the Native Americans viewed each other.",
                  "What are the three main motivations for exploration?"]


def test_chart_rows_and_instructions_never_leak_into_answers():
    qs = grade.parse_guide(GUIDE)
    answers, missing, _ = grade.split_answers(DRAFT, qs, GUIDE)
    assert not missing
    assert answers[qs[0]] == "The Spanish saw them as people to convert."
    assert answers[qs[1]] == "God, gold, and glory."


def test_fill_tables_fills_matching_chart_and_skips_hipp():
    import docx
    d = docx.Document()
    d.add_paragraph("Lesson 1: Native American Cultures")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(1, 0).text = "The Southwest", "The Northeast"
    d.add_paragraph("Lesson 3: Document Analysis (HIPP)")
    h = d.add_table(rows=2, cols=2)
    h.cell(0, 0).text, h.cell(1, 0).text = "The Southwest", "The Northeast"
    n = fill_docx.fill_tables(d, DRAFT)
    assert n == 2
    assert t.cell(0, 1).text == "Pueblo farmers built adobe homes."
    assert h.cell(0, 1).text == "" and h.cell(1, 1).text == ""  # HIPP part stays blank


def test_docx_text_keeps_empty_chart_columns():
    import docx
    import canvas_scrape
    d = docx.Document()
    t = d.add_table(rows=2, cols=4)
    for i, h in enumerate(["", "Spanish", "French", "Dutch"]):
        t.cell(0, i).text = h
    t.cell(1, 0).text = "Religion"
    rows = [l for l in canvas_scrape.docx_text(d).splitlines() if l.startswith("|")]
    assert rows[1] == "| Religion |  |  |  |"


def test_guard_reports_skipped_parts_in_a_file_not_stderr(tmp_path):
    import subprocess
    g = tmp_path / "g.md"
    g.write_text("# T\n\n## HIPP Practice\n\nHIPP this document.\n\n## A\n\nWhat was it?\n", encoding="utf-8")
    out, sk = tmp_path / "o.md", tmp_path / "s.txt"
    r = subprocess.run([sys.executable, str(ROOT / "guard.py"), "strip", str(g), "--out", str(out), "--skipped", str(sk)],
                       capture_output=True, text=True)
    assert r.returncode == 0 and r.stderr == ""
    assert "HIPP" not in out.read_text(encoding="utf-8") and "HIPP Practice" in sk.read_text(encoding="utf-8")


def test_guide_markdown_keeps_chart_rows_together(tmp_path):
    import docx
    import ingest
    d = docx.Document()
    d.add_paragraph("Record information about each region.")
    t = d.add_table(rows=2, cols=2)
    t.cell(0, 0).text, t.cell(1, 0).text = "The Southwest", "The Northeast"
    f = tmp_path / "M1StudyGuide.docx"
    d.save(str(f))
    md, qs, _ = ingest.guide_markdown(f, "t")
    assert "| The Southwest |  |\n| The Northeast |  |" in md
    assert qs == 2  # two chart rows to fill; the intro line is not a question


def test_fill_tables_reads_a_sideways_chart():
    import docx
    d = docx.Document()
    d.add_paragraph("Lesson 1")
    t = d.add_table(rows=3, cols=2)
    for i, n in enumerate(["Aztecs", "Inca", "Maya"]):
        t.cell(i, 0).text = n
    draft = "| Aztecs |  | Inca |  | Maya |  |\n|---|---|---|---|---|---|\n| Built Tenochtitlan. |  | Ruled the Andes. |  | Built temples. |  |\n"
    assert fill_docx.fill_tables(d, draft) == 3
    assert t.cell(1, 1).text == "Ruled the Andes."


def test_fill_tables_joins_a_chart_split_by_blank_lines():
    import docx
    d = docx.Document()
    t = d.add_table(rows=3, cols=2)
    for i, n in enumerate(["Old World", "New World", "Both"]):
        t.cell(i, 0).text = n
    draft = "| Old World | Potatoes. |\n\n| New World | Disease. |\n\n| Both | Trade. |\n"
    assert fill_docx.fill_tables(d, draft) == 3
