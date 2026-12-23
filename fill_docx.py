"""Write a finished draft back into a copy of the original Word study guide.

  python fill_docx.py <stem>                -> <output_dir>/<original name> (filled).docx
  python fill_docx.py <stem> --out FILE

The original comes from inbox/index.json (ingest.py). Each answer is inserted as a new paragraph
right under its question, keeping the document's own formatting. The original file is not changed.
Charts (Word tables) get their empty cells filled from the matching chart in the draft. Answers
marked "Not covered in the materials" are inserted too, so you can see what to look up. Nothing is
ever written into a test/quiz/DBQ/HIPP/essay part (guard.py).
output_dir: pipeline.config.json "output_dir", default <Downloads>/Completed Study Guides.
"""
from __future__ import annotations

import copy
import json
import re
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


def draft_tables(draft: str) -> list[list[list[str]]]:
    """Markdown tables in the draft, as rows of cells (separator rows dropped)."""
    tables, cur = [], []
    for l in draft.splitlines() + [""]:
        t = l.strip()
        if t.startswith("|") and t.endswith("|"):
            cells = [c.strip() for c in t.strip("|").split("|")]
            if not all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
                cur.append(cells)
        elif cur:
            tables.append(cur); cur = []
    return tables


def sideways_answers(dts: list[list[list[str]]], labels: set[str]) -> dict[str, str]:
    """label -> answer for charts written sideways (label cells in a row, answers right below)."""
    found = {}
    for dt in dts:
        for k in range(len(dt) - 1):
            row, below = dt[k], dt[k + 1]
            for j, c in enumerate(row):
                key = grade.norm(c)
                if key in labels and key not in found:
                    ans = below[j] if j < len(below) and below[j] else (below[j + 1] if j + 1 < len(below) else "")
                    if ans and grade.norm(ans) not in labels:
                        found[key] = ans
    return {k: v for k, v in found.items()}


def fill_tables(d, draft: str) -> int:
    """Fill empty cells of each Word chart from the draft chart with the same row labels."""
    import guard
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    dts = draft_tables(draft)
    filled, blocked = 0, False
    for el in d.element.body.iterchildren():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(el, d)
            t = p.text.strip()
            if not t:
                continue
            heading = p.style.name.lower().startswith("heading") or bool(re.match(r"(lesson|module|unit|part)\s+\d+", t, re.I))
            if guard.is_forbidden(t):
                blocked = True          # a DBQ/HIPP/essay/test part starts: leave its charts blank
            elif heading:
                blocked = False
            continue
        if tag != "tbl" or blocked:
            continue
        tbl = Table(el, d)
        rows = [[" ".join(c.text.split()) for c in r.cells] for r in tbl.rows]
        if any(guard.is_forbidden(c) for r in rows for c in r):
            continue
        labels = {grade.norm(r[0]) for r in rows if r and r[0]}
        # the draft chart that shares the most row labels with this one
        best, score = None, 0
        for dt in dts:
            sc = len(labels & {grade.norm(r[0]) for r in dt if r and r[0]})
            if sc > score:
                best, score = dt, sc
        if not best or score < max(1, len(labels) // 2):
            # the writer sometimes turns a two-column chart sideways: labels across one row and each
            # answer in the cell below its label. Read that layout too.
            if len(rows[0]) == 2:
                side = sideways_answers(dts, labels)
                if len(side) >= max(1, len(labels) // 2):
                    best, score = [[k, v] for k, v in side.items()], len(side)
            if not best or score < max(1, len(labels) // 2):
                continue
        by_label = {grade.norm(r[0]): r for r in best if r and r[0]}
        # rows of one chart that the writer split up (blank lines between rows) are separate draft
        # tables: take this chart's missing labels from the other draft rows too
        for dt in dts:
            for r in dt:
                if r and r[0] and grade.norm(r[0]) in labels and grade.norm(r[0]) not in by_label:
                    by_label[grade.norm(r[0])] = r
        def has_answer(src: list[str]) -> bool:  # a cell that is just another row's label is no answer
            return any(c and grade.norm(c) not in labels for c in src[1:])
        usable = sum(1 for r in rows if r and grade.norm(r[0]) in by_label and has_answer(by_label[grade.norm(r[0])]))
        if not usable and len(rows[0]) == 2:  # matched rows have no answers: try the sideways layout
            side = sideways_answers(dts, labels)
            by_label = {k: [k, v] for k, v in side.items()}
        for r, row in zip(tbl.rows, rows):
            src = by_label.get(grade.norm(row[0])) if row and row[0] else None
            if not src:
                continue
            seen = []                        # merged cells repeat the same cell element
            for ci, cell in enumerate(r.cells):
                tc = cell._tc
                if ci == 0 or any(tc is x for x in seen):
                    continue
                seen.append(tc)
                if " ".join(cell.text.split()) or ci >= len(src) or not src[ci]:
                    continue
                cell.paragraphs[0].add_run(src[ci])
                filled += 1
    return filled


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
    answers, missing, _ = grade.split_answers(draft_p.read_text(encoding="utf-8-sig"), questions, guide_text)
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

    cells = fill_tables(d, draft_p.read_text(encoding="utf-8-sig"))
    out = out or output_dir() / filled_name(src.stem)
    out.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(out))
    print(f"filled {filled}/{len(questions)} questions" + (f" + {cells} chart cells" if cells else "") + f" -> {out}")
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
