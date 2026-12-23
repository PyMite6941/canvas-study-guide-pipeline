"""Tests for the style learner, Downloads ingest helpers and the Word filler."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import style  # noqa: E402
import ingest  # noqa: E402

WRITING = """Q: What was the Stamp Act? A: A tax on paper goods that made the colonists mad.
Q: Why boycott? A: To hurt British merchants so Parliament would change the law.
Q: What was the Boston Massacre? A: Soldiers fired into a crowd and five people died.
Q: Who were the Sons of Liberty? A: A group that protested British taxes, sometimes violently.
Q: What did the Declaratory Act say? A: Parliament could make laws for the colonies in all cases.
Q: What was the Tea Act? A: It let one company sell cheap tea, which colonists saw as a trick.
Q: Why was Lexington important? A: First shots of the war, it showed the colonists would fight.
Q: What was Common Sense? A: A pamphlet by Paine that pushed people toward independence.
Q: What was the Olive Branch Petition? A: A last try at peace that the King ignored.
Q: What was Valley Forge? A: A hard winter camp where the army trained and got stronger.
"""


class StyleTests(unittest.TestCase):
    def test_units_only_answers(self):
        u = style.units_from_text(WRITING)
        self.assertEqual(len(u), 10)
        self.assertFalse(any("?" in x for x in u))

    def test_profile_has_no_raw_text(self):
        prof = style.build(style.units_from_text(WRITING))
        blob = json.dumps(prof).lower()
        for fact in ("stamp", "boston", "paine", "valley forge", "parliament", "merchants"):
            self.assertNotIn(fact, blob, f"profile leaked content word '{fact}'")
        self.assertEqual(prof["n"], 10)
        self.assertTrue(8 <= prof["words_median"] <= 14)

    def test_skeleton_blanks_content(self):
        self.assertEqual(style.skeleton("Soldiers fired into a crowd."), "___ into a ___.")

    def test_rules_text(self):
        t = style.rules_text(style.build(style.units_from_text(WRITING)))
        self.assertIn("STYLE PROFILE", t)
        self.assertIn("Never use", t)

    def test_instructions_are_not_answers(self):
        self.assertEqual(style.answer_part("Complete this chart using the information from the lesson."), "")
        self.assertEqual(style.answer_part("What was X? It was a big deal for farmers."), "It was a big deal for farmers.")


class IngestTests(unittest.TestCase):
    def test_module_detection(self):
        self.assertEqual(ingest.module_of("HIST101 M4StudyGuide"), "4")
        self.assertEqual(ingest.module_of("Biology Module 12 Study Guide"), "12")
        self.assertEqual(ingest.module_of("Unit 3 guided notes"), "3")

    def test_course_match(self):
        cs = {"history1": {"id": 1, "match": ["hist101"]}, "bio": {"id": 2, "match": []}}
        self.assertEqual(ingest.match_course("HIST-101 M4 Study Guide.docx", cs, {}), "history1")
        self.assertEqual(ingest.match_course("BIO-220 Unit 2 Study Guide.docx", cs, {"2": "bio220"}), "bio")
        self.assertIsNone(ingest.match_course("Random Study Guide.docx", cs, {}))


class FillTests(unittest.TestCase):
    def test_fill_inserts_answers(self):
        import docx
        import fill_docx
        tmp = Path(tempfile.mkdtemp())
        try:
            d = docx.Document()
            d.add_heading("Lesson 1", 1)
            d.add_paragraph("What was the Stamp Act?", style="List Paragraph")
            d.add_paragraph("Why boycott?", style="List Paragraph")
            (tmp / "inbox" / "originals").mkdir(parents=True)
            d.save(tmp / "inbox" / "originals" / "G.docx")
            (tmp / "inbox" / "index.json").write_text(json.dumps({"c-m1": {"original": "inbox/originals/G.docx"}}))
            (tmp / "guides").mkdir(); (tmp / "out").mkdir()
            (tmp / "guides" / "c-m1.md").write_text("# G\n\nWhat was the Stamp Act?\n\nWhy boycott?\n")
            (tmp / "out" / "c-m1-draft.md").write_text("What was the Stamp Act?\nA tax on paper.\n\nWhy boycott?\nTo hurt merchants.\n")
            old = (fill_docx.ROOT, ingest.ROOT, ingest.INDEX)
            fill_docx.ROOT = ingest.ROOT = tmp
            ingest.INDEX = tmp / "inbox" / "index.json"
            import grade
            g_old = grade.ROOT
            try:
                out = fill_docx.fill("c-m1", tmp / "filled.docx")
            finally:
                fill_docx.ROOT, ingest.ROOT, ingest.INDEX = old
                grade.ROOT = g_old
            texts = [p.text for p in docx.Document(out).paragraphs]
            self.assertEqual(texts[texts.index("What was the Stamp Act?") + 1], "A tax on paper.")
            self.assertEqual(texts[texts.index("Why boycott?") + 1], "To hurt merchants.")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
