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
