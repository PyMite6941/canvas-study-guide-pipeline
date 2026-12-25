"""Second look at answers the writer marked "Not covered in the materials".

  python fill_gaps.py <stem> <draft_in> <draft_out> <passages_out> [hints.json]

hints.json (from qc.py --mark-audit): {question: {"issue": auditor comment, "original": old answer}}.
A hinted gap is an answer the auditor called wrong: the comment goes with the question, and if no
passage-backed answer comes back the original answer is put back instead of a gap.

The writer only sees the best ~20000 characters of a module's material, so it can miss an answer
that is in the rest. For each gap this finds that question's own best passages in the FULL
material and asks the writer model to answer only those questions, only from those passages.
Anything still not answered stays "Not covered in the materials". The passages used are written to
<passages_out> so the auditor checks the new answers against the same text. Prints a one-line count.
"""
from __future__ import annotations

import json
import math
import re
import sys
import urllib.request
from collections import Counter
from pathlib import Path

import select_source as ss
from make_guide import OMNI, omni_key

ROOT = Path(__file__).resolve().parent
GAP = "Not covered in the materials"
TOTAL_BUDGET = 9000


def is_row(l: str) -> bool:
    return l.strip().startswith("|") and l.strip().endswith("|")


def cells(l: str) -> list[str]:
    return [c.strip() for c in l.strip().strip("|").split("|")]


def find_gaps(lines: list[str]) -> list[dict]:
    gaps, heading = [], ""
    for i, l in enumerate(lines):
        if l.startswith("## "):
            heading = l[3:].strip()
        if GAP not in l and not re.search(r"\|\s*\.{3}\s*(?=\|)", l):
            continue
        if is_row(l):
            j = i
            while j > 0 and is_row(lines[j - 1]):
                j -= 1
            header = cells(lines[j]) if j < i else []
            intro = next((lines[k].strip() for k in range(j - 1, -1, -1) if lines[k].strip() and not lines[k].startswith("#")), "")
            row = cells(l)
            for c, val in enumerate(row):
                if GAP in val or val.strip() == "...":
                    col = header[c] if c < len(header) else ""
                    label = row[0] if c > 0 else ""
                    gaps.append({"line": i, "cell": c, "ask": f"{intro} [{heading}] {col}: {label}".strip()})
        else:
            q = next((lines[k].strip() for k in range(i - 1, -1, -1) if lines[k].strip()), "")
            gaps.append({"line": i, "cell": None, "ask": f"{q} [{heading}]"})
    return gaps


def passages_for(asks: list[str], source: str, per_item: int = 0) -> list[list[int]]:
    ps = ss.passages_of(ss.clean(source))
    pterms = [Counter(ss.terms(p[1])) for p in ps]
    df = Counter(t for tf in pterms for t in tf)
    n = max(1, len(ps))
    idf = {t: math.log(1 + n / (1 + c)) for t, c in df.items()}
    per = per_item or max(900, min(2400, TOTAL_BUDGET // max(1, len(asks))))
    out = []
    for a in asks:
        qt = Counter(ss.terms(a))
        sc = [(sum(idf[t] * min(3, pterms[i][t]) * w for t, w in qt.items() if t in pterms[i]) / math.sqrt(1 + len(ps[i][1]) / 400), i)
              for i in range(len(ps))]
        picked, used = [], 0
        for s, i in sorted(sc, reverse=True):
            if s <= 0 or used >= per:
                break
            picked.append(i); used += len(ps[i][1])
        out.append(picked)
    return [out, ps]


def main(argv: list[str]) -> int:
    if len(argv) < 4:
        print(__doc__); return 2
    stem, din, dout, pout = argv[:4]  # argv[4]: optional hints.json
    sys.stdout.reconfigure(encoding="utf-8")
    draft = Path(din).read_text(encoding="utf-8-sig")
    lines = draft.splitlines()
    gaps = find_gaps(lines)
    hints = json.loads(Path(argv[4]).read_text(encoding="utf-8")) if len(argv) > 4 and Path(argv[4]).exists() else {}
    def hint_of(g: dict) -> dict | None:
        q = g["ask"].rsplit(" [", 1)[0].strip()
        return hints.get(q) if g["cell"] is None else None
    def hint_text(g: dict) -> str:
        h = hint_of(g)
        return (f"\n(A reviewer found this problem with the earlier answer: {h['issue']} Fix it using only the passages.)" if h else "")
    Path(pout).write_text("", encoding="utf-8")
    if not gaps:
        Path(dout).write_text(draft, encoding="utf-8"); print("gaps: none"); return 0
    source = (ROOT / "sources" / f"{stem}.md").read_text(encoding="utf-8-sig", errors="replace")
    picks, ps = passages_for([g["ask"] for g in gaps], source)
    style = (ROOT / "style_rules.txt").read_text(encoding="utf-8-sig") if (ROOT / "style_rules.txt").exists() else ""
    def ask(batch: list[int], think: bool = True) -> dict:
        items = []
        for k in batch:
            text = "\n\n".join(ps[i][1] for i in picks[k - 1]) or "(no passage found)"
            items.append(f"ITEM {k}: {gaps[k - 1]['ask']}{hint_text(gaps[k - 1])}\nPASSAGES FOR ITEM {k}:\n{text}")
        prompt = ("Some study-guide questions were left unanswered. For each ITEM, answer it using ONLY the passages given "
                  "for that item. If those passages do not answer it, the answer is exactly: " + GAP + ". Never use outside "
                  "knowledge. Keep each answer short (one or two sentences, or a short phrase for a table cell) and plain.\n"
                  + (f"\nWrite in this student's style:\n{style}\n" if style else "")
                  + "\nReturn only JSON: {\"" + str(batch[0]) + "\": \"answer\", ...}\n\n" + "\n\n".join(items))
        body = {"model": "zdr-writer", "max_tokens": 8192, "temperature": 0.1, "messages": [{"role": "user", "content": prompt}]}
        if not think:  # the retry skips the model's thinking step, which is what usually runs out of room
            body["chat_template_kwargs"] = {"enable_thinking": False}
        req = urllib.request.Request(OMNI, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "Authorization": f"Bearer {omni_key()}"})
        with urllib.request.urlopen(req, timeout=600) as r:
            text = json.loads(r.read())["choices"][0]["message"]["content"] or ""
        m = re.search(r"\{.*\}", text, re.S)
        return {str(k): str(v) for k, v in json.loads(m.group(0)).items()} if m else {}

    # small batches keep each request well inside the models' limits; each batch is tried twice
    answers, failed, err = {}, 0, None
    ids = list(range(1, len(gaps) + 1))
    for start in range(0, len(ids), 5):
        batch = ids[start:start + 5]
        for attempt in range(2):
            try:
                answers.update(ask(batch, think=attempt == 0)); break
            except Exception as e:
                err = e
        else:
            failed += len(batch)
    # Gaps still open get one more try each, alone, with more of their passages. The model must quote
    # the passage it used; an answer is kept only if that quote really is in the passages.
    def norm(t: str) -> str:
        return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()

    deep = passages_for([g["ask"] for g in gaps], source, per_item=3600)[0]
    for k in ids:
        a = re.sub(r"\s+", " ", answers.get(str(k), "")).strip()
        if a and GAP.lower() not in a.lower() and a.strip(" .") != "":
            continue
        idx = deep[k - 1]
        text = "\n\n".join(ps[i][1] for i in idx)
        if not text:
            continue
        prompt = ("A study-guide question was left unanswered, but the passages below come from this module's own "
                  "material and were picked because they match it, so they usually DO contain the answer (often in "
                  "different words). Answer it using ONLY these passages, in one or two short plain sentences"
                  + (" (a short phrase: it is a chart cell)" if gaps[k - 1]["cell"] is not None else "") + ". "
                  "Give as evidence a short exact quote (5-25 words) copied from the passages. Only if no passage "
                  "is about this topic at all, answer exactly: " + GAP + ". Never use outside knowledge.\n"
                  + (f"\nWrite in this student's style:\n{style}\n" if style else "")
                  + "\nReturn only JSON: {\"answer\": \"...\", \"quote\": \"...\"}\n\nQUESTION: " + gaps[k - 1]["ask"] + hint_text(gaps[k - 1])
                  + "\n\nPASSAGES:\n" + text)
        for attempt in range(2):
            try:
                body = {"model": "zdr-writer", "max_tokens": 4096, "temperature": 0.2,
                        "messages": [{"role": "user", "content": prompt}], "chat_template_kwargs": {"enable_thinking": False}}
                req = urllib.request.Request(OMNI, data=json.dumps(body).encode(), method="POST",
                                             headers={"Content-Type": "application/json", "Authorization": f"Bearer {omni_key()}"})
                with urllib.request.urlopen(req, timeout=300) as r:
                    out = json.loads(r.read())["choices"][0]["message"]["content"] or ""
                m = re.search(r"\{.*\}", out, re.S)
                j = json.loads(m.group(0)) if m else {}
                ans, quote = str(j.get("answer", "")).strip(), norm(str(j.get("quote", "")))
                if ans and GAP.lower() not in ans.lower() and len(quote.split()) >= 4 and quote in norm(text):
                    answers[str(k)] = ans
                    picks[k - 1] = idx
                break
            except Exception as e:
                err = e
    if failed == len(gaps) and not any(GAP.lower() not in v.lower() for v in answers.values()):
        Path(dout).write_text(draft, encoding="utf-8"); print(f"gaps: {len(gaps)}, second look failed ({err}) - draft unchanged"); return 0
    filled, used = 0, set()
    for k, (g, idx) in enumerate(zip(gaps, picks), 1):
        a = re.sub(r"\s+", " ", answers.get(str(k), "")).strip()
        if not a or GAP.lower() in a.lower() or a.strip(" .") == "":
            h = hint_of(g)
            if h:  # a flagged answer with no passage-backed fix: keep the old answer, not a gap
                lines[g["line"]] = h["original"]
            continue
        if g["cell"] is None:
            lines[g["line"]] = a
        else:
            row = cells(lines[g["line"]]); row[g["cell"]] = a.replace("|", "/")
            lines[g["line"]] = "| " + " | ".join(row) + " |"
        filled += 1; used.update(idx)
    Path(dout).write_text("\n".join(lines) + "\n", encoding="utf-8")
    Path(pout).write_text("\n\n".join(f"## {ps[i][0]}\n\n{ps[i][1]}" for i in sorted(used)), encoding="utf-8")
    print(f"gaps: {len(gaps)}, answered on second look: {filled}, still not covered: {len(gaps) - filled}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
