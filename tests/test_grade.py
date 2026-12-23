"""python -m unittest discover tests  - grader regression tests (no network, no models)."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import grade  # noqa: E402

SAMPLES = """# header
Q: What was the Northwest Ordinance? A: This ordinance helped start the public education system out west.
Q: What was the Virginia Plan? A: A bicameral legislature based on population and a national judiciary.
Q: Why did farmers rebel? A: Taxes and debt from the war were too high for them to pay.
Q: What did the treaty do? A: Let Americans trade on the river and set a border at the parallel.
"""
GUIDE = """# Test Guide

## Unit 1
What was the Stamp Act?

Who led the Green Mountain Boys?
"""
SOURCE = "The Stamp Act of 1765 taxed printed paper in the colonies. " * 10
AUDIT_PASS = {"verdict": "PASS", "unsupported_claims": [], "inferred_claims": []}


class GradeTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        for d in ("guides", "sources", "out"):
            (self.dir / d).mkdir()
        (self.dir / "samples.txt").write_text(SAMPLES, encoding="utf-8")
        (self.dir / "guides" / "t.md").write_text(GUIDE, encoding="utf-8")
        (self.dir / "sources" / "t.md").write_text(SOURCE, encoding="utf-8")
        grade.ROOT, grade.OUT, grade.LATEST = self.dir, self.dir / "out", False

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_grade(self, draft, audit=AUDIT_PASS):
        (self.dir / "out" / "t-draft.md").write_text(draft, encoding="utf-8")
        (self.dir / "out" / "t-audit.json").write_text(json.dumps(audit), encoding="utf-8")
        samples = grade.load_samples()
        return grade.grade("t", grade.profile([a for _, a in samples]), samples)

    def test_good_draft_scores_high(self):
        r = self.run_grade("# Test Guide\n\n## Unit 1\nWhat was the Stamp Act?\nA 1765 tax on printed paper in the colonies.\n\n"
                           "Who led the Green Mountain Boys?\nNot covered in the materials - the source does not name a leader.\n")
        self.assertGreaterEqual(r["score"], 95, r["issues"])

    def test_missing_question_penalized(self):
        r = self.run_grade("# Test Guide\n\n## Unit 1\nWhat was the Stamp Act?\nA 1765 tax on printed paper.\n")
        self.assertTrue(any("missing question" in i for i in r["issues"]))
        self.assertLess(r["parts"]["structure"], 25)

    def test_long_ai_answer_penalized(self):
        long = ("The Stamp Act was a pivotal measure that underscored tensions; moreover it fostered resistance "
                "and it's important to note that colonists across many towns and cities organized boycotts and "
                "protests that, in summary, showcased a nuanced and multifaceted response to imperial taxation policy.")
        r = self.run_grade(f"# Test Guide\n\n## Unit 1\nWhat was the Stamp Act?\n{long}\n\n"
                           "Who led the Green Mountain Boys?\nNot covered in the materials - no leader named.\n")
        self.assertLess(r["parts"]["clean"], 5)
        self.assertLess(r["parts"]["voice"], 25)

    def test_sample_copying_detected(self):
        r = self.run_grade("# Test Guide\n\n## Unit 1\nWhat was the Stamp Act?\n"
                           "This ordinance helped start the public education system out west.\n\n"
                           "Who led the Green Mountain Boys?\nNot covered in the materials - no leader named.\n")
        self.assertTrue(any("copied wording" in i for i in r["issues"]))

    def test_failed_audit_costs_points(self):
        r = self.run_grade("# Test Guide\n\n## Unit 1\nWhat was the Stamp Act?\nA tax.\n\n"
                           "Who led the Green Mountain Boys?\nEthan Allen.\n",
                           {"verdict": "FAIL", "unsupported_claims": ["Ethan Allen"], "inferred_claims": []})
        self.assertLessEqual(r["parts"]["audit"], 10)

    def test_profile_from_samples(self):
        p = grade.profile([a for _, a in grade.load_samples()])
        self.assertEqual(p["n"], 4)
        self.assertLess(p["words_median"], 20)


if __name__ == "__main__":
    unittest.main()
