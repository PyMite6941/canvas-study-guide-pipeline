"""What this tool will never answer: tests, quizzes, exams, DBQs and other graded writing tasks.

  python guard.py strip guides/<stem>.md [--out FILE] [--skipped FILE]   the guide without those parts (for the writer)

Study guides sometimes include a DBQ/HIPP exercise, an essay or thesis prompt, or test questions.
Those are left blank: a section whose heading or prompt is one of them is removed before the writer
sees the guide, and any single question that mentions a test/quiz/exam is dropped. grade.py and
fill_docx.py use the same rule, so nothing is ever written into those parts of the Word copy.
"""
from __future__ import annotations

import re
import sys

# a whole section is skipped when its heading, or any prompt in it, is one of these tasks
SECTION = re.compile(r"\b(DBQs?|document[- ]based|HIPP|LEQs?|SAQs?|FRQs?|essays?|thesis|"
                     r"short[- ]answer questions?|long essay|free[- ]response|quiz(zes)?|exams?|tests?)\b", re.I)
# general notes such as "these notes will help you prepare for quizzes and exams" are not tasks
NOTE = re.compile(r"(help|prepare|study|ready) (you )?(for|to)\b.*\b(quiz|quizzes|exams?|tests?)\b", re.I)


def is_forbidden(line: str) -> bool:
    s = line.strip()
    return bool(s) and bool(SECTION.search(s)) and not NOTE.search(s)


def strip(md: str) -> tuple[str, list[str]]:
    """Return the guide without forbidden sections/questions, plus the headings/lines skipped."""
    out, skipped, block, heading = [], [], [], None

    def flush():
        nonlocal block
        # instructions (not questions) decide for the whole section; questions are judged one by one
        instr = [l for l in block[1:] if l.strip() and not l.strip().endswith("?")]
        if heading is not None and (is_forbidden(heading) or any(is_forbidden(l) for l in instr)):
            skipped.append(heading.lstrip("# ").strip())
        else:
            for l in block:
                if l.strip().endswith("?") and is_forbidden(l):
                    skipped.append(l.strip())
                else:
                    out.append(l)
        block = []

    for line in md.splitlines():
        if line.startswith("## "):
            flush()
            heading = line
        block.append(line)
    flush()
    return "\n".join(out) + "\n", skipped


def main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[0] != "strip":
        print(__doc__); return 2
    sys.stdout.reconfigure(encoding="utf-8")
    text, skipped = strip(open(argv[1], encoding="utf-8-sig").read())
    if "--out" in argv:  # a UTF-8 file: PowerShell would decode piped output in the console code page
        open(argv[argv.index("--out") + 1], "w", encoding="utf-8").write(text)
    else:
        sys.stdout.write(text)
    notes = "".join(f"skipped (never answered): {s}\n" for s in skipped)
    if "--skipped" in argv:  # a file, not stderr: PowerShell 5.1 treats stderr as an error
        open(argv[argv.index("--skipped") + 1], "w", encoding="utf-8").write(notes)
    else:
        sys.stderr.write(notes)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
