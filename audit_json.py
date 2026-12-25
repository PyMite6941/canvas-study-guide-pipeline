"""Clean up an auditor reply so the pipeline can read it.

  python audit_json.py <reply_file>      prints the cleaned audit JSON (one line)

Some auditor replies wrap the JSON in text, repeat it, break it, or list items under
"unsupported_claims" and then say in the same entry that the item IS supported. This recovers the
last readable audit object, drops list entries the auditor itself cleared, and, if no JSON can be
read at all, recovers just the verdict. It never adds a problem or invents a verdict: a reply with
no readable verdict stays UNPARSEABLE.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

LISTS = ["unsupported_claims", "inferred_claims", "missing_questions", "extra_questions",
         "wording_changes", "ai_phrasing_flags"]
CLEARED = re.compile(r"\bmark(ed)? (it )?as supported\b(?! but)|(this is|is|are|answer is|claim is)\s+(fully |directly |explicitly )?(supported|correct|accurate|fine)\b"
                     r"|\bno ai phrasing\b|\bcorrect identification\b|\bpass for this item\b|\bvalid pass\b|\bso this is fine\b|\bno (issue|problem)s?\b|\bnot an issue\b|\bnot (necessarily )?ai[- ]sounding\b|\bis a standard\b", re.I)


def objects(text: str) -> list[dict]:
    """Every top-level {...} block that parses as JSON, in order."""
    out, depth, start, in_str, esc = [], 0, -1, False, False
    for i, ch in enumerate(text):
        if in_str:
            esc = (ch == "\\") and not esc
            if ch == '"' and not esc:
                in_str = False
            elif ch != "\\":
                esc = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}" and depth:
            depth -= 1
            if depth == 0:
                try:
                    o = json.loads(text[start:i + 1])
                    if isinstance(o, dict):
                        out.append(o)
                except ValueError:
                    pass
    return out


def clean(text: str) -> dict:
    found = [o for o in objects(text) if "verdict" in o]
    if found:
        a = found[-1]
    else:
        m = re.findall(r'"verdict"\s*:\s*"(PASS|FAIL)"', text)
        a = {"verdict": m[-1] if m else "UNPARSEABLE", "notes": "auditor reply was not valid JSON; verdict recovered from text" if m else "auditor reply could not be read"}
        # salvage the entries of a broken reply: "question": "...", "issue": "..."
        pairs = re.findall(r'"question":\s*"((?:[^"\\]|\\.)*)",\s*"issue":\s*"((?:[^"\\]|\\.)*)"', text)
        a["unsupported_claims"] = [f"{q}: {i}" for q, i in pairs]
    for k in LISTS:
        items = a.get(k) or []
        if not isinstance(items, list):
            items = [items]
        keep = []
        for it in items:
            s = json.dumps(it, ensure_ascii=False) if not isinstance(it, str) else it
            if s.strip() and not CLEARED.search(s):
                keep.append(it if isinstance(it, str) else " - ".join(str(v) for v in it.values()) if isinstance(it, dict) else str(it))
        a[k] = keep
    a.setdefault("notes", "")
    return a


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__); return 2
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(clean(Path(argv[0]).read_text(encoding="utf-8-sig", errors="replace")), ensure_ascii=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
