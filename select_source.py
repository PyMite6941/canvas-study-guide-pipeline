"""Fit a module's course material into what the writer model can read, keeping what matters.

  python select_source.py <stem> [--max 40000]   -> prints the selected text (stdout)

Image credits, references and navigation lines are dropped. The rest (lesson pages and linked
files such as textbook chapters and transcripts) is split into passages; the passages that share
the most distinctive words with the guide's questions are kept, lesson pages preferred, in their
original order, until the budget is used. Nothing is reworded: every kept passage is original text.
"""
from __future__ import annotations

import math
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STOP = set("""a an the and or but of in on at to for from by with as is was were are be been what which who whom why how
when where did do does that this these those it its their they them there than then into about during between
some many most more much one two three late early century nineteenth twentieth us united states american
americans""".split())


def terms(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z][a-z'-]{2,}", s.lower()) if w not in STOP]


JUNK = re.compile(r"wikimedia|public domain|CC BY|creativecommons|^#+ *(Image Credits|References?|Images)\s*$|Icon Progress Bar|"
                  r"loc\.gov|Library of Congress|Adobe Stock|\(built in browser|^- .*, (accessed|retrieved) ", re.I)


def clean(text: str) -> str:
    return "\n".join(l for l in text.splitlines() if not JUNK.search(l))


def passages_of(source: str) -> list[list]:
    """[section, text, is_lesson_page] in order; sections are the '## ' headings."""
    out, section, lesson, file = [], "", True, ""
    for block in re.split(r"\n\s*\n", source):
        b = block.strip()
        if not b:
            continue
        m = re.match(r"^## (.+)$", b)
        if m and "\n" not in b:
            h = m.group(1).strip()
            if h.startswith("Linked file:"):
                file = section = h; lesson = False
            elif file:  # a heading inside a linked document
                section = f"{file} > {h}"
            else:
                section = h
            continue
        if out and out[-1][0] == section and len(out[-1][1]) + len(b) < 1200:
            out[-1][1] += "\n\n" + b
        else:
            out.append([section, b, lesson])
    return out


def select(source: str, guide: str, budget: int) -> str:
    source = clean(source)
    if len(source) <= budget:
        return source
    ps = passages_of(source)
    qterms = Counter(t for line in guide.splitlines() if line.strip().endswith("?") for t in terms(line))
    df = Counter(t for p in ps for t in set(terms(p[1])))
    n = max(1, len(ps))

    def score(p) -> float:
        tf = Counter(terms(p[1]))
        rel = sum(math.log(1 + n / (1 + df[t])) * min(3, tf[t]) * qw for t, qw in qterms.items() if t in tf)
        return rel / math.sqrt(1 + len(p[1]) / 400) * (1.6 if p[2] else 1.0)

    ranked = sorted(range(len(ps)), key=lambda i: -score(ps[i]))
    keep, used = set(), 0
    for i in ranked:
        if score(ps[i]) <= 0 or used + len(ps[i][1]) > budget:
            continue
        keep.add(i); used += len(ps[i][1]) + 2
    out, last = [], None
    for i in sorted(keep):
        if ps[i][0] != last:
            out.append(f"## {ps[i][0]}"); last = ps[i][0]
        out.append(ps[i][1])
    return "\n\n".join(out) + "\n"


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__); return 0
    stem = argv[0]
    budget = int(argv[argv.index("--max") + 1]) if "--max" in argv else 20000
    src = (ROOT / "sources" / f"{stem}.md").read_text(encoding="utf-8-sig", errors="replace")
    guide = (ROOT / "guides" / f"{stem}.md").read_text(encoding="utf-8-sig", errors="replace")
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdout.write(select(src, guide, budget))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
