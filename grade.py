"""Grade writer drafts: structure, grounding, voice match, AI-phrasing, sample leakage.

Usage:
  python grade.py                 grade every guide that has out/<stem>-draft.md
  python grade.py history1-m8     one guide
  python grade.py --profile       print the style profile the drafts are compared to
Writes out/<stem>-grade.json and prints a table. Exit code 1 if any guide < 85.

Scoring (100):
  structure 35  every question verbatim, in order, once; no extras; headings kept
  audit     25  auditor verdict PASS, minus unsupported/inferred claims
  voice     25  answer length / sentence count / register close to style_profile.json (style.py)
  clean     15  no banned AI phrasing, no citations, no labels, no copied sample text
"""
from __future__ import annotations

import json
import re
import statistics as st
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"

BANNED = [r"\bdelve", r"\bmoreover\b", r"\bfurthermore\b", r"^additionally\b", r"it'?s important to note",
          r"it'?s worth (noting|remembering)", r"\bin conclusion\b", r"in today'?s world", r"navigate the complexit",
          r"in the realm of", r"a testament to", r"not only .{1,60} but also", r"\bunderscore[sd]?\b",
          r"\bpivotal\b", r"\btapestry\b", r"\bmultifaceted\b", r"\bshowcas", r"\bplayed a (crucial|key|vital) role",
          r"\bseamless", r"\bfoster(ed|ing)?\b", r"\bnuanced?\b", r"\boverall,", r"\bin summary\b"]
CITES = [r"\[S\d+\]", r"according to the (source|text|material|reading)", r"the source (says|states|mentions)",
         r"^\s*(A|Answer)\s*:", r"\*\*"]
NOT_COVERED = "Not covered in the materials"


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]", " ", s.lower())).strip()


def words(s: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9']+", s)


def sentences(s: str) -> list[str]:
    return [x for x in re.split(r"(?<=[.!?])\s+", s.strip()) if words(x)]


# ------------------------------------------------------------------ samples --
def load_samples() -> list[tuple[str, str]]:
    pairs = []
    for line in (ROOT / "samples.txt").read_text(encoding="utf-8-sig").splitlines():
        if line.lstrip().startswith("#"):
            continue
        m = re.match(r"\s*Q:\s*(.*?)\s+A:\s*(.+)$", line)
        if m:
            pairs.append((m.group(1), m.group(2)))
    return pairs


def target_profile() -> tuple[dict, list[tuple[str, str]]]:
    """The style to grade against: style_profile.json (style.py) if present, else samples.txt."""
    p = ROOT / "style_profile.json"
    samples = load_samples() if (ROOT / "samples.txt").exists() else []
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8")), samples
    if samples:
        return profile([a for _, a in samples]), samples
    return {"n": 0, "words_median": 18, "words_p90": 30, "sentences_mean": 1.2, "contractions_per_100w": 1.0}, []


def profile(answers: list[str]) -> dict:
    wc = [len(words(a)) for a in answers]
    sc = [max(1, len(sentences(a))) for a in answers]
    contractions = sum(len(re.findall(r"\b\w+'(t|s|re|ve|ll|d)\b", a)) for a in answers)
    total_words = sum(wc) or 1
    # fragment = answer that does not contain an obvious finite verb near the start
    fragment = sum(1 for a in answers if re.match(r"^(A|An|The)?\s*[A-Z]?[a-z]+(,| and| of| from| that|\s[a-z]+ing)", a)
                   and not re.search(r"\b(is|was|were|are|had|has|did|made|showed|gave)\b", " ".join(words(a)[:5])))
    return {"n": len(answers), "words_median": st.median(wc) if wc else 0,
            "words_p90": sorted(wc)[int(0.9 * (len(wc) - 1))] if wc else 0,
            "sentences_mean": round(st.mean(sc), 2) if sc else 0,
            "contractions_per_100w": round(100 * contractions / total_words, 2),
            "fragment_rate": round(fragment / max(1, len(answers)), 2)}


# ------------------------------------------------------------------ drafts ---
PROMPT = re.compile(r"^(explain|describe|list|identify|compare|contrast|analy[sz]e|summari[sz]e|define|name|give|"
                    r"discuss|evaluate|outline|record|what|why|how|who|when|where|which)\b", re.I)


def parse_guide(text: str) -> list[str]:
    """The guide's questions and prompts ("Explain how...", "List the..."), without test/quiz/DBQ/essay
    parts (guard.py: those are never answered). A prompt right before a chart introduces the chart:
    the chart's cells are the answers, not the prompt line."""
    import guard
    text, _ = guard.strip(text)
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    qs = []
    for i, l in enumerate(lines):
        if l.startswith(("#", "|")):
            continue
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if l.endswith("?"):
            qs.append(l)
        elif (PROMPT.match(l) and len(l.split()) >= 4 and not nxt.startswith("|")
              and not re.search(r"\(optional\)", l, re.I)):
            qs.append(l)
    return qs


def split_answers(draft: str, questions: list[str], guide: str = "") -> tuple[dict[str, str], list[str], list[str]]:
    """Map question -> answer text; also report missing and out-of-order questions.
    Chart rows and lines copied from the guide (instructions) are never part of an answer."""
    lines = draft.splitlines()
    copied = {norm(l) for l in guide.splitlines() if l.strip()} - {norm(q) for q in questions}
    nq = {norm(q): q for q in questions}
    found: list[tuple[int, str]] = []
    for i, l in enumerate(lines):
        key = norm(l)
        if key in nq and all(key != norm(q) for _, q in found):
            found.append((i, nq[key]))
    answers = {}
    for k, (i, q) in enumerate(found):
        end = found[k + 1][0] if k + 1 < len(found) else len(lines)
        body = [l for l in lines[i + 1:end] if l.strip() and not l.lstrip().startswith(("#", "|"))
                and norm(l) not in copied]
        answers[q] = " ".join(x.strip() for x in body).strip()
    missing = [q for q in questions if q not in answers]
    order = [q for _, q in found]
    expected = [q for q in questions if q in answers]
    out_of_order = [q for a, q in zip(order, expected) if a != q]
    return answers, missing, out_of_order


def ngram_overlap(a: str, b: str, n: int = 7) -> bool:
    wa, wb = norm(a).split(), norm(b).split()
    grams = {tuple(wa[i:i + n]) for i in range(len(wa) - n + 1)}
    return any(tuple(wb[i:i + n]) in grams for i in range(len(wb) - n + 1))


LATEST = False


def pick(stem: str, kind: str) -> Path:
    """kind: 'draft' or 'audit'. With --latest, the newest archived run (committed or not)."""
    ext = "md" if kind == "draft" else "json"
    if LATEST:
        hist = sorted((OUT / "history").glob(f"{stem}-*-{kind}.{ext}"))
        hist = [h for h in hist if "TRUNCATED" not in h.name]
        if hist:
            return hist[-1]
    return OUT / f"{stem}-{kind}.{ext}"


def grade(stem: str, prof: dict, samples: list[tuple[str, str]]) -> dict:
    guide = (ROOT / "guides" / f"{stem}.md").read_text(encoding="utf-8-sig")
    draft_p = pick(stem, "draft")
    if not draft_p.exists():
        return {"stem": stem, "score": 0, "error": "no draft"}
    draft = draft_p.read_text(encoding="utf-8-sig")
    questions = parse_guide(guide)
    answers, missing, out_of_order = split_answers(draft, questions, guide)
    issues: list[str] = []

    # structure (35)
    extra = [l.strip() for l in draft.splitlines() if l.strip().endswith("?") and norm(l) not in {norm(q) for q in questions}
             and not l.lstrip().startswith("#") and len(words(l)) < 30]
    headings = [l.strip() for l in guide.splitlines() if l.lstrip().startswith("#")]
    lost_head = [h for h in headings if norm(h) not in {norm(l) for l in draft.splitlines()}]
    empty = [q for q, a in answers.items() if not a]
    s_struct = 35.0
    s_struct -= 35 * len(missing) / max(1, len(questions))
    s_struct -= 3 * len(out_of_order) + 3 * len(extra) + 1 * len(lost_head) + 3 * len(empty)
    for q in missing: issues.append(f"missing question: {q}")
    for q in extra: issues.append(f"extra/reworded question: {q}")
    for h in lost_head: issues.append(f"heading changed/missing: {h}")
    for q in empty: issues.append(f"empty answer: {q}")

    # audit (25)
    s_audit = 0.0
    audit = {}
    ap = pick(stem, "audit")
    if ap.exists():
        try:
            audit = json.loads(ap.read_text(encoding="utf-8-sig"))
        except Exception:
            issues.append("audit unparseable")
    if audit.get("verdict") == "PASS":
        s_audit = 25 - 4 * len(audit.get("unsupported_claims") or []) - 1.5 * len(audit.get("inferred_claims") or [])
    elif audit:
        s_audit = max(0, 10 - 3 * len(audit.get("unsupported_claims") or []))
        issues.append(f"audit verdict {audit.get('verdict')}")
    for c in (audit.get("unsupported_claims") or []): issues.append(f"unsupported: {str(c)[:160]}")

    # voice (25) - compare answered (non-gap) answers to the sample profile
    real = [a for a in answers.values() if a and not a.startswith(NOT_COVERED)]
    dp = profile(real) if real else None
    s_voice = 25.0
    if dp:
        target = prof["words_median"]
        ratio = dp["words_median"] / max(1, target)
        if ratio > 1.35: s_voice -= min(12, 12 * (ratio - 1.35) / 1.0)
        if ratio < 0.6: s_voice -= 6
        long = [a for a in real if len(words(a)) > max(prof["words_p90"] * 1.4, 45)]
        s_voice -= min(6, 1.5 * len(long))
        if dp["sentences_mean"] > prof["sentences_mean"] + 0.8: s_voice -= min(5, 3 * (dp["sentences_mean"] - prof["sentences_mean"] - 0.8) + 2)
        if dp["contractions_per_100w"] > prof["contractions_per_100w"] + 2.5: s_voice -= 2
        if ratio > 1.35: issues.append(f"answers too long: median {dp['words_median']} words vs your {target}")
        for a in long[:4]: issues.append(f"long answer ({len(words(a))}w): {a[:90]}...")
    else:
        s_voice = 10.0

    # clean (15)
    s_clean = 15.0
    text_answers = "\n".join(answers.values())
    src_p = ROOT / "sources" / f"{stem}.md"
    source_text = src_p.read_text(encoding="utf-8-sig", errors="replace") if src_p.exists() else ""
    for pat in BANNED:
        for m in re.finditer(pat, text_answers, re.I | re.M):
            if re.search(pat, source_text, re.I | re.M):
                issues.append(f"note: '{m.group(0)}' is the source's own wording (no deduction)")
            else:
                s_clean -= 2; issues.append(f"AI phrasing: '{m.group(0)}'")
    for pat in CITES:
        if re.search(pat, text_answers, re.I | re.M):
            s_clean -= 3; issues.append(f"citation/label artifact: /{pat}/")
    gaps_bad = [a for a in answers.values() if "not covered" in a.lower() and not a.startswith(NOT_COVERED)]
    s_clean -= 2 * len(gaps_bad)
    for a in gaps_bad: issues.append(f"gap not in exact format: {a[:80]}")
    copied = []
    for q, a in answers.items():
        for sq, sa in samples:
            if ngram_overlap(a, sa):
                copied.append(q); break
    s_clean -= 3 * len(copied)
    for q in copied: issues.append(f"copied wording from the style samples: {q}")

    parts = {"structure": max(0, s_struct), "audit": max(0, s_audit), "voice": max(0, s_voice), "clean": max(0, s_clean)}
    score = round(sum(parts.values()), 1)
    res = {"stem": stem, "score": score, "parts": {k: round(v, 1) for k, v in parts.items()},
           "questions": len(questions), "answered": len(real),
           "not_covered": sum(1 for a in answers.values() if a.startswith(NOT_COVERED)),
           "draft_profile": dp, "sample_profile": prof, "issues": issues,
           "audit_verdict": audit.get("verdict"), "graded_file": draft_p.name}
    (OUT / f"{stem}-grade.json").write_text(json.dumps(res, indent=2), encoding="utf-8")
    return res


def main(argv: list[str]) -> int:
    global LATEST
    LATEST = "--latest" in argv
    prof, samples = target_profile()
    if "--profile" in argv:
        print(json.dumps(prof, indent=2)); return 0
    stems = [a for a in argv if not a.startswith("-")] or \
        sorted(p.stem for p in (ROOT / "guides").glob("*.md") if (OUT / f"{p.stem}-draft.md").exists())
    worst = 100.0
    print(f"{'guide':<16}{'score':>7}  struct audit voice clean  gaps  issues")
    for s in stems:
        r = grade(s, prof, samples)
        worst = min(worst, r["score"])
        p = r.get("parts", {})
        print(f"{s:<16}{r['score']:>7}  {p.get('structure', 0):>6}{p.get('audit', 0):>6}{p.get('voice', 0):>6}{p.get('clean', 0):>6}"
              f"{r.get('not_covered', 0):>6}  {len(r.get('issues', []))}")
        for i in r.get("issues", [])[:12]:
            print(f"    - {i}")
    return 0 if worst >= 85 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
