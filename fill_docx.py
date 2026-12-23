"""Write a finished draft back into a copy of the original Word study guide.

  python fill_docx.py <stem>                -> <output_dir>/<original name> (filled).docx
  python fill_docx.py <stem> --out FILE

The original comes from inbox/index.json (ingest.py). Each answer is inserted as a new paragraph
right under its question, keeping the document's own formatting. The original file is not changed.
Answers marked "Not covered in the materials" are inserted too, so you can see what to look up.
output_dir: pipeline.config.json "output_dir", default <Downloads>/Completed Study Guides.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import grade
import ingest

ROOT = Path(__file__).resolve().parent


def output_dir() -> Path:
    c = ingest.cfg().get("output_dir")
    return Path(c).expanduser() if c else ingest.downloads_dir() / "Completed Study Guides"


def filled_name(original_stem: str) -> str:
    """'Unit 2 Study Guide (1)-20261223-085908' -> 'Unit 2 Study Guide (filled).docx'"""
    import re
    base = re.sub(r"-\d{8}-\d{6}$", "", original_stem)
    base = re.sub(r"\s*\(\d+\)$", "", base).strip()
    return f"{base} (filled).docx"


def fill(stem: str, out: Path | None = None) -> Path:
    import docx
    import guard
    from docx.oxml import OxmlElement
    from docx.text.paragraph import Paragraph

    entry = ingest.load_index().get(stem)
    if not entry:
        raise SystemExit(f"No original Word file recorded for {stem} (only guides picked up from Downloads have one)")
    src = ROOT / entry["original"]
    if src.suffix.lower() != ".docx":
        raise SystemExit(f"Original for {stem} is {src.suffix}, not .docx - use out/{stem}-draft.md")
    draft_p = ROOT / "out" / f"{stem}-draft.md"
    if not draft_p.exists():
        raise SystemExit(f"No draft yet: {draft_p}")
    guide_text = (ROOT / "guides" / f"{stem}.md").read_text(encoding="utf-8-sig")
    questions = grade.parse_guide(guide_text)
    answers, missing, _ = grade.split_answers(draft_p.read_text(encoding="utf-8-sig"), questions)
    by_norm = {grade.norm(q): a for q, a in answers.items() if a}

    d = docx.Document(str(src))

    def para_targets():
        for p in d.paragraphs:
            yield p
        for t in d.tables:
            for row in t.rows:
                for c in row.cells:
                    yield from c.paragraphs

    filled, done = 0, set()
    for p in list(para_targets()):
        key = grade.norm(p.text)
        if not key or key in done or key not in by_norm:
            continue
        if guard.is_forbidden(p.text):  # never write into a test/quiz/DBQ/essay prompt
            continue
        done.add(key)
        new_p = OxmlElement("w:p")
        p._p.addnext(new_p)
        np = Paragraph(new_p, p._parent)
        if p._p.pPr is not None:  # same indent/spacing as the question, but no bullet/number
            ppr = copy.deepcopy(p._p.pPr)
            for tag in ("w:numPr", "w:pStyle"):
                el = ppr.find(docx.oxml.ns.qn(tag))
                if el is not None:
                    ppr.remove(el)
            new_p.insert(0, ppr)
        np.add_run(by_norm[key])
        filled += 1

    out = out or output_dir() / filled_name(src.stem)
    out.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(out))
    print(f"filled {filled}/{len(questions)} questions -> {out}")
    if missing:
        print(f"  {len(missing)} question(s) had no answer in the draft")
    return out


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__); return 0
    out = Path(argv[argv.index("--out") + 1]) if "--out" in argv else None
    fill(argv[0], out)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
