"""Quality check: is every answer backed by the module's own material?

  python qc.py <stem> [--json]     check out/<stem>-draft.md against sources/<stem>.md
  python qc.py --all               every guide that has a draft
  python qc.py --mark-gaps <stem> <in> <out>   (pipeline) unsupported answers -> second look

For each answer (a question's answer or a filled chart cell) this finds the passage in the FULL
course material that best supports it and measures how much of the answer's key content (names,
numbers, distinctive words) appears there. No AI model is involved, so the check cannot invent
anything. Answers with little support are flagged together with the best evidence found, so the
student (or Cline, which reviews each run) can see what to look at. Writes out/<stem>-qc.json.

  supported   most key words found in one passage
  weak        some support, worth a look
  unsupported almost none of the key content is in the material
"""
from __future__ import annotations

import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

import grade
import select_source as ss

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"
GAP = "not covered in the materials"
FILLER = set("""also very really just like such being have has had would could should will can may might must
make made makes many much more most other others some same than that their there these they this those
through used using very well were what when where which while who whom whose with within without""".split())


def key_terms(text: str) -> list[str]:
    """Distinctive words of an answer: names, numbers and longer content words."""
    words = re.findall(r"[A-Za-z][A-Za-z'-]+|\d[\d,.]*", text)
    out = []
    for w in words:
        lw = w.lower().strip("'.,")
        if lw in ss.STOP or lw in FILLER:
            continue
        if w[0].isdigit() or w[0].isupper() or len(lw) >= 5:
            out.append(lw)
    return list(dict.fromkeys(out))


def stem_of(w: str) -> str:
    return re.sub(r"(isms?|ists?|ians?|ies|ied|es|ed|ing|s|ly)$", "", w) if len(w) > 5 else w


def answers_of(stem: str, draft_path: Path | None = None) -> list[dict]:
    guide = (ROOT / "guides" / f"{stem}.md").read_text(encoding="utf-8-sig")
    draft = (draft_path or OUT / f"{stem}-draft.md").read_text(encoding="utf-8-sig")
    qs = grade.parse_guide(guide)
    answers, _, _ = grade.split_answers(draft, qs, guide)
    items = [{"item": q, "answer": a} for q, a in answers.items() if a]
    # chart cells: row label + column header -> cell text
    import fill_docx
    for t in fill_docx.draft_tables(draft):
        header = t[0] if t else []
        for r in t[1:] if len(t) > 1 else t:
            for j, c in enumerate(r[1:], 1):
                if c and grade.norm(c) != grade.norm(header[j] if j < len(header) else ""):
                    col = header[j] if j < len(header) else ""
                    items.append({"item": f"{r[0]} / {col}".strip(" /"), "answer": c})
    return items


def check(stem: str, draft_path: Path | None = None, save: bool = True) -> dict:
    src_p = ROOT / "sources" / f"{stem}.md"
    draft_path = draft_path or OUT / f"{stem}-draft.md"
    if not draft_path.exists() or not src_p.exists():
        return {"stem": stem, "error": "no draft or no course material"}
    ps = ss.passages_of(ss.clean(src_p.read_text(encoding="utf-8-sig", errors="replace")))
    ptext = [p[1].lower() for p in ps]
    pstems = [set(stem_of(w.strip("'.,")) for w in re.findall(r"[a-z][a-z'-]+|\d[\d,.]*", t)) for t in ptext]
    df = Counter(t for s in pstems for t in s)
    n = max(1, len(ps))
    results = []
    for it in answers_of(stem, draft_path):
        a = it["answer"]
        if GAP in a.lower():
            results.append({**it, "status": "gap", "support": None}); continue
        terms = key_terms(a)
        if not terms:
            results.append({**it, "status": "supported", "support": 1.0}); continue
        tstems = [stem_of(t) for t in terms]
        w = {t: math.log(1 + n / (1 + df.get(t, 0))) for t in tstems}  # rare words count more
        best, bi = 0.0, -1
        for i, s in enumerate(pstems):
            got = sum(w[t] for t in tstems if t in s) / sum(w.values())
            if got > best:
                best, bi = got, i
        # numbers and names must appear somewhere in the material, not just "similar" words
        hard = [t for t in terms if t[0].isdigit()]
        missing_hard = [t for t in hard if not any(t in p for p in ptext)]
        status = "supported" if best >= 0.6 and not missing_hard else "weak" if best >= 0.35 else "unsupported"
        r = {**it, "status": status, "support": round(best, 2)}
        if status != "supported":
            r["missing"] = [t for t, ts in zip(terms, tstems) if bi < 0 or ts not in pstems[bi]][:8]
            r["evidence"] = (ps[bi][0] + ": " + ps[bi][1][:300]) if bi >= 0 else ""
            if missing_hard:
                r["numbers_not_in_material"] = missing_hard
        results.append(r)
    c = Counter(r["status"] for r in results)
    rep = {"stem": stem, "answers": len(results), "supported": c["supported"], "weak": c["weak"],
           "unsupported": c["unsupported"], "gaps": c["gap"],
           "flagged": [r for r in results if r["status"] in ("weak", "unsupported")]}
    if save:
        (OUT / f"{stem}-qc.json").write_text(json.dumps(rep, indent=2, ensure_ascii=False), encoding="utf-8")
    return rep


def audit_problems(audit_path: Path) -> list[str]:
    """The problems an audit really names: its list entries, or (if it left the lists empty) the
    sentences of its notes, minus anything the auditor itself called supported or fine."""
    import audit_json
    a = audit_json.clean(audit_path.read_text(encoding="utf-8-sig", errors="replace"))
    entries = [str(e) for k in audit_json.LISTS if k != "extra_questions" for e in a.get(k, [])]
    if not entries and a.get("notes"):
        entries = [s for s in re.split(r"(?<=[.;])\s+(?=[A-Z0-9(])", str(a["notes"]))
                   if len(s) > 30 and not audit_json.CLEARED.search(s)
                   and re.search(r"not (explicitly )?(stated|supported|in the source|mentioned)|unsupported|incomplete|"
                                 r"missing|outside knowledge|omit|leaves? out|inferr|wrong|incorrect|changed|ai[- ]sounding", s, re.I)]
    return entries


def mark_audit(stem: str, audit_path: Path, draft_in: Path, draft_out: Path, hints_out: Path) -> int:
    """Answers the auditor named as wrong become gaps, so fill_gaps.py rewrites just those from their
    passages (the auditor's comment goes along as a hint, the old answer is kept if no passage-backed
    answer comes back). Everything else in the draft stays as it is. Returns how many were marked."""
    entries = audit_problems(audit_path)
    guide = (ROOT / "guides" / f"{stem}.md").read_text(encoding="utf-8-sig")
    heading, head_of = "", {}
    for line in guide.splitlines():
        if line.startswith("## "):
            heading = line[3:]
        head_of.setdefault(line.strip(), heading)
    text = draft_in.read_text(encoding="utf-8-sig")
    qs = grade.parse_guide(guide)
    answers, _, _ = grade.split_answers(text, qs, guide)
    words = lambda s: set(re.findall(r"[a-z]{4,}", s.lower()))
    hints, n = {}, 0
    for e in entries:
        ew = words(e)
        best, score = None, 0.0
        for q in qs:
            qw = words(q) - {"what", "which", "were", "this", "that", "they", "with", "have", "explain", "describe"}
            sc = len((qw | words(head_of.get(q.strip(), ""))) & ew) / max(1, len(qw))
            if sc > score:
                best, score = q, sc
        ans = (answers.get(best) or "").strip() if best else ""
        if score < 0.5 or not ans or GAP in ans.lower() or best in hints or text.count(ans) != 1:
            continue
        text = text.replace(ans, "Not covered in the materials", 1)
        hints[best] = {"issue": e[:600], "original": ans}
        n += 1
    draft_out.write_text(text, encoding="utf-8")
    hints_out.write_text(json.dumps(hints, ensure_ascii=False, indent=1), encoding="utf-8")
    return n


def mark_gaps(stem: str, draft_in: Path, draft_out: Path) -> int:
    """Copy a draft with every unsupported answer replaced by the gap note, so fill_gaps.py takes a
    second look at it with the passages that best match its question. Returns how many were marked."""
    rep = check(stem, draft_in, save=False)
    text = draft_in.read_text(encoding="utf-8-sig")
    n = 0
    for f in rep.get("flagged", []):
        a = f["answer"].strip()
        if f["status"] != "unsupported" or not a or text.count(a) != 1:
            continue
        text = text.replace(a, "Not covered in the materials", 1)
        n += 1
    draft_out.write_text(text, encoding="utf-8")
    return n


def line(rep: dict) -> str:
    if rep.get("error"):
        return f"{rep['stem']}: QC skipped ({rep['error']})"
    return (f"{rep['stem']}: QC {rep['supported']}/{rep['answers']} answers backed by the material, "
            f"{rep['weak']} weak, {rep['unsupported']} unsupported, {rep['gaps']} not covered")


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__); return 0
    sys.stdout.reconfigure(encoding="utf-8")
    if argv[0] == "--check-draft":  # qc.py --check-draft <stem> <draft>  (pipeline; nothing saved)
        r = check(argv[1], Path(argv[2]), save=False)
        print(f"unsupported={r.get('unsupported', 0)} weak={r.get('weak', 0)} answers={r.get('answers', 0)}")
        return 0
    if argv[0] == "--audit-problems":  # qc.py --audit-problems <audit_file>
        ps = audit_problems(Path(argv[1]))
        print(f"problems={len(ps)}")
        for x in ps[:10]:
            print("  - " + x[:200])
        return 0
    if argv[0] == "--mark-audit":  # qc.py --mark-audit <stem> <audit> <draft_in> <draft_out> <hints_out>
        n = mark_audit(argv[1], Path(argv[2]), Path(argv[3]), Path(argv[4]), Path(argv[5]))
        print(f"answers the auditor flagged, sent for a targeted fix: {n}")
        return 0
    if argv[0] == "--mark-gaps":  # qc.py --mark-gaps <stem> <draft_in> <draft_out>
        print(f"unsupported answers sent for a second look: {mark_gaps(argv[1], Path(argv[2]), Path(argv[3]))}")
        return 0
    stems = sorted(p.name[:-9] for p in OUT.glob("*-draft.md")) if argv[0] == "--all" else [argv[0]]
    for st in stems:
        rep = check(st)
        if "--json" in argv:
            print(json.dumps(rep, ensure_ascii=False)); continue
        print(line(rep))
        for f in rep.get("flagged", [])[:12]:
            print(f"  [{f['status']}] {f['item'][:70]}")
            print(f"      answer: {f['answer'][:140]}")
            if f.get("missing"):
                print(f"      not found in the best passage: {', '.join(f['missing'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
