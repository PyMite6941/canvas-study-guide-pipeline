"""Learn a student's writing style from samples of their text, keep only the style, drop the text.

  python style.py build FILE [FILE ...]   learn from .docx / .pdf / .txt / .md files
  python style.py build --stdin           learn from pasted text
      add --discard to move the input files to the Recycle Bin afterwards
      add --merge to combine with the existing profile instead of replacing it
  python style.py auto [--list]           learn from study guides you already filled in (in Downloads)
  python style.py show                    print the current profile
  python style.py rules                   rewrite the rule files from the saved profile

What is kept (style_profile.json): numbers only - answer and sentence length, how often you use
contractions, connectors ("because", "so"), fragments, commas, reading level, how you start
sentences - plus a few sentence *patterns* with every topic word blanked out ("The ___ was a ___
because ___"). No facts, names or full sentences are stored, so nothing from old assignments can
leak into new ones.

Outputs (all git-ignored):
  style_profile.json              the profile
  style_rules.txt                 the style block the writer model gets
  .clinerules/02-write-like-me.md the same rules for Cline
"""
from __future__ import annotations

import json
import re
import statistics as st
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROFILE = ROOT / "style_profile.json"
RULES = ROOT / "style_rules.txt"
CLINE_RULES = ROOT / ".clinerules" / "02-write-like-me.md"

# function words survive masking; everything else (the content) becomes ___
FUNCTION = set("""a an the and or but so because since as if then than that which who whom whose what when where why how
this these those there here it its it's they them their theirs he him his she her we us our you your i me my
is was were are be been being am has had have having do does did done can could will would shall should may might must
not no nor also too very just only even still more most less least much many some any all each every both either neither
of in on at by for with without from to into onto over under about after before during until while through between against
up down out off again further once like such own same other another few lot lots kind sort way thing things something
isn't wasn't weren't aren't don't doesn't didn't can't couldn't won't wouldn't shouldn't hasn't haven't hadn't
mostly really pretty well yes ok""".split())
CONNECTORS = ["because", "so", "and", "but", "which", "that", "since", "while", "although", "however",
              "also", "then", "as well as", "such as", "like", "this", "led to", "caused", "showed"]
INSTRUCTION = re.compile(r"^(these notes|complete|please|fill|use the|using the|write|describe|answer|directions|"
                         r"instructions|read|list|explain|identify|compare|name|define|in the (chart|table)|note:|"
                         r"record|analy[sz]e|summari[sz]e|discuss|evaluate|outline|give|take a look|look at|now that|"
                         r"remember|(lesson|module|unit|part|chapter) \d+\b)|\(optional\)\.?$", re.I)


# ------------------------------------------------------------------ text units
def words(s: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9']+", s.replace("\u2019", "'"))


def sentences(s: str) -> list[str]:
    return [x for x in re.split(r"(?<=[.!?])\s+", s.strip()) if words(x)]


def units_from_text(text: str) -> list[str]:
    """Split raw text into answer-sized units; Q:/A: lines keep only the answer."""
    out = []
    qa = re.findall(r"^\s*Q:.*?\sA:\s*(.+)$", text, re.M)
    if qa:
        return [a.strip() for a in qa if words(a)]
    for para in re.split(r"\n\s*\n|\r?\n", text):
        u = answer_part(para)
        if u:
            out.append(u)
    return out


def answer_part(line: str) -> str:
    """The student's part of a line: text after a question, never the question or instructions."""
    t = " ".join(line.split()).strip(" |")
    if not t or t.startswith("#"):
        return ""
    if "?" in t:
        t = t[t.rfind("?") + 1:].strip()
    if len(words(t)) < 3 or INSTRUCTION.match(t) or t.endswith(":"):
        return ""
    return t


def units_from_docx(path: Path) -> list[str]:
    import docx
    d = docx.Document(str(path))
    out = []
    for p in d.paragraphs:
        if p.style.name.lower().startswith(("heading", "title")):
            continue
        u = answer_part(p.text)
        if u:
            out.append(u)
    for tbl in d.tables:
        header = {" ".join(c.text.split()) for c in tbl.rows[0].cells} if tbl.rows else set()
        for row in list(tbl.rows)[1:]:
            seen = set()
            for c in row.cells:
                t = " ".join(c.text.split())
                if t in seen or t in header:
                    continue
                seen.add(t)
                if len(words(t)) >= 4 and not t.endswith("?"):  # labels are short; answers are not
                    out.append(t)
    return out


def units_from_file(path: Path) -> list[str]:
    ext = path.suffix.lower()
    if ext == ".docx":
        return units_from_docx(path)
    if ext == ".pdf":
        from pypdf import PdfReader
        return units_from_text("\n".join((pg.extract_text() or "") for pg in PdfReader(str(path)).pages))
    return units_from_text(path.read_text(encoding="utf-8-sig", errors="replace"))


# ------------------------------------------------------------------ the profile
def measure(units: list[str]) -> dict:
    """Style numbers for a list of answers. Also used by grade.py to measure drafts."""
    units = [u for u in units if words(u)]
    if not units:
        return {"n": 0}
    wc = [len(words(u)) for u in units]
    sents = [s for u in units for s in sentences(u)]
    sw = [len(words(s)) for s in sents] or [0]
    allw = [w for u in units for w in words(u)]
    lw = [w.lower() for w in allw]
    total = max(1, len(allw))
    syl = sum(max(1, len(re.findall(r"[aeiouy]+", w.lower()))) for w in allw)
    fk = 0.39 * (total / max(1, len(sents))) + 11.8 * (syl / total) - 15.59
    starts = Counter(words(s)[0].lower() for s in sents if words(s))
    text = " ".join(units).lower()
    conn = {c: round(100 * len(re.findall(rf"\b{re.escape(c)}\b", text)) / total, 2) for c in CONNECTORS}
    return {
        "n": len(units),
        "words_total": len(allw),
        "words_median": st.median(wc),
        "words_p10": sorted(wc)[int(0.1 * (len(wc) - 1))],
        "words_p90": sorted(wc)[int(0.9 * (len(wc) - 1))],
        "sentences_mean": round(st.mean(max(1, len(sentences(u))) for u in units), 2),
        "sentence_words_median": st.median(sw),
        "contractions_per_100w": round(100 * sum(1 for w in allw if re.search(r"\w'(t|s|re|ve|ll|d|m)$", w.lower())) / total, 2),
        "commas_per_sentence": round(text.count(",") / max(1, len(sents)), 2),
        "no_final_period_rate": round(sum(1 for u in units if not u.rstrip().endswith((".", "!", "?"))) / len(units), 2),
        "lowercase_start_rate": round(sum(1 for u in units if u[:1].islower()) / len(units), 2),
        "fragment_rate": round(sum(1 for u in units if not re.search(
            r"\b(is|was|were|are|am|be|been|has|had|have|did|does|do|made|make|led|caused|showed|wanted|helped|"
            r"became|gave|went|took|said|meant|allowed|started|created|used|tried|got|\w+ed)\b", u.lower())) / len(units), 2),
        "first_person_per_100w": round(100 * sum(1 for w in lw if w in ("i", "my", "me", "i'm", "we", "our")) / total, 2),
        "semicolons": text.count(";"), "dashes": len(re.findall(r" - | -- |\u2014|\u2013", text)),
        "parentheses": text.count("("),
        "avg_word_len": round(sum(len(w) for w in allw) / total, 2),
        "reading_grade": round(fk, 1),
        "top_openers": [w for w, _ in starts.most_common(12) if w in FUNCTION][:6],
        "connectors_per_100w": {k: v for k, v in sorted(conn.items(), key=lambda kv: -kv[1]) if v > 0}[:10] if False else
                               dict(sorted(((k, v) for k, v in conn.items() if v > 0), key=lambda kv: -kv[1])[:10]),
    }


def skeleton(u: str) -> str:
    """Keep the shape of a sentence, blank every content word."""
    toks = re.findall(r"[A-Za-z0-9']+|[^\sA-Za-z0-9']", u.replace("\u2019", "'"))
    out = []
    for t in toks:
        if re.match(r"[A-Za-z0-9']+$", t):
            t = t if t.lower() in FUNCTION else "___"
            if t == "___" and out and out[-1] == "___":
                continue
        out.append(t)
    s = " ".join(out)
    return re.sub(r"\s+([,.;:!?)])", r"\1", re.sub(r"\(\s+", "(", s))


def build(units: list[str]) -> dict:
    prof = measure(units)
    med = prof.get("words_median", 0)
    near = sorted(units, key=lambda u: abs(len(words(u)) - med))[:40]
    sk, seen = [], set()
    for u in near:
        s = skeleton(u)
        if s not in seen and s.count("___") >= 2 and not re.search(r"[?\[\]]|^___:", s):
            seen.add(s); sk.append(s)
        if len(sk) >= 12:
            break
    prof["patterns"] = sk
    prof["built_at"] = time.strftime("%Y-%m-%d %H:%M")
    return prof


# ------------------------------------------------------------------ rules
BANNED_WORDS = ("delve, moreover, furthermore, additionally, overall, in summary, in conclusion, pivotal, foster, "
                "underscore, showcase, multifaceted, nuanced, tapestry, testament, seamless, crucial role, "
                "\"it's important to note\", \"not only X but also Y\"")


def rules_text(p: dict) -> str:
    lo = max(4, int(p["words_p10"] * 0.9))
    hi = max(lo + 6, int(p["words_p90"] * 1.1))
    sent = "one sentence" if p["sentences_mean"] < 1.35 else ("one or two sentences" if p["sentences_mean"] < 2.2 else "a few sentences")
    contr = ("Use contractions naturally." if p["contractions_per_100w"] >= 2
             else "Contractions sometimes (about %.1f per 100 words)." % p["contractions_per_100w"] if p["contractions_per_100w"] >= 0.6
             else "Almost never use contractions.")
    conn = ", ".join(f'"{k}"' for k in list(p.get("connectors_per_100w", {}))[:5])
    lines = [
        f"Length: {sent}, usually {lo}-{hi} words (median {p['words_median']:.0f}). Answer and stop.",
        f"Sentences average {p['sentence_words_median']:.0f} words and about {p['commas_per_sentence']:.1f} commas each.",
        f"Vocabulary: about grade {max(5, round(p['reading_grade']))} reading level, average word {p['avg_word_len']} letters - plain words, simple verbs.",
        contr,
    ]
    if p["fragment_rate"] >= 0.2:
        lines.append(f"Fragments are normal (~{int(100 * p['fragment_rate'])}% of answers): start straight with the content, no restating the question.")
    else:
        lines.append("Write full sentences, but start straight with the content - never restate the question.")
    if conn:
        lines.append(f"Link ideas the way the student does, mostly with {conn}.")
    if p.get("top_openers"):
        lines.append("Common ways sentences start: " + ", ".join(f'"{w.capitalize()}"' for w in p["top_openers"]) + ".")
    if p["semicolons"] == 0:
        lines.append("No semicolons.")
    if p["dashes"] == 0:
        lines.append("No dashes.")
    if p["first_person_per_100w"] < 0.3:
        lines.append("No \"I\" or \"we\" unless the question asks for an opinion.")
    lines.append("Lists go inline with commas, not bullets.")
    lines.append(f"Never use: {BANNED_WORDS}.")
    pats = "\n".join(f"  {s}" for s in p.get("patterns", []))
    return ("STYLE PROFILE (measured from %d of the student's own answers; match the style, the facts come only from the SOURCE):\n- "
            % p["n"]) + "\n- ".join(lines) + ("\nSentence patterns the student uses (topic words blanked):\n" + pats if pats else "")


def write_rules(p: dict):
    rt = rules_text(p)
    RULES.write_text(rt + "\n", encoding="utf-8")
    CLINE_RULES.parent.mkdir(exist_ok=True)
    CLINE_RULES.write_text(f"""# Write like the student

When you write anything in the student's voice (answers, short responses, notes), follow this
profile. It was measured from their own writing; only the style was kept, never their text.

{rt}

Facts come only from the material you were given. If it is not there, write
"Not covered in the materials - " and say what is missing. Never guess.
For full study guides use the pipeline (run-all.ps1): it applies this style plus an accuracy check.
""", encoding="utf-8")


def recycle(paths: list[Path]):
    """Send files to the Recycle Bin (recoverable), not a permanent delete."""
    import subprocess
    for p in paths:
        ps = ("Add-Type -AssemblyName Microsoft.VisualBasic; [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile("
              f"'{str(p).replace(chr(39), chr(39) * 2)}','OnlyErrorDialogs','SendToRecycleBin')")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True)
        print(f"  {'moved to Recycle Bin' if r.returncode == 0 else 'could not recycle'}: {p.name}")


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__); return 0
    if argv[0] == "show":
        print(json.dumps(json.loads(PROFILE.read_text(encoding="utf-8")), indent=2) if PROFILE.exists() else "no profile yet")
        return 0
    if argv[0] == "rules":
        write_rules(json.loads(PROFILE.read_text(encoding="utf-8"))); print(f"wrote {RULES.name} and {CLINE_RULES.name}"); return 0
    if argv[0] == "auto":
        import ingest
        dl = ingest.downloads_dir()
        found = []
        for f in sorted(dl.glob("*")) if dl.exists() else []:
            if f.is_file() and f.suffix.lower() in (".docx", ".pdf") and ingest.GUIDE_NAME.search(f.stem):
                try:
                    if len(units_from_file(f)) >= 8:
                        found.append(f)
                except Exception:
                    pass
        if not found:
            print("No filled-in study guides found in " + str(dl)); return 2
        if "--list" in argv:
            for f in found: print(f"  {f.name}")
            return 0
        argv = ["build", *map(str, found)]
    if argv[0] != "build":
        print(__doc__); return 1
    files = [Path(a) for a in argv[1:] if not a.startswith("--")]
    units: list[str] = []
    if "--stdin" in argv:
        units += units_from_text(sys.stdin.read())
    for f in files:
        try:
            u = units_from_file(f)
            print(f"  {f.name}: {len(u)} answer(s)")
            units += u
        except Exception as e:
            print(f"  skipped {f.name}: {e}")
    if "--merge" in argv and PROFILE.exists():
        print("  note: --merge re-measures only the new text plus the old profile's weight is not kept (text was discarded)")
    nwords = sum(len(words(u)) for u in units)
    if len(units) < 8 or nwords < 120:
        print(f"Only {len(units)} answers / {nwords} words found - need at least ~10 answers (150+ words) of the student's own writing.")
        return 2
    prof = build(units)
    PROFILE.write_text(json.dumps(prof, indent=2), encoding="utf-8")
    write_rules(prof)
    print(f"Learned style from {prof['n']} answers ({nwords} words): median {prof['words_median']:.0f} words, "
          f"{prof['sentences_mean']} sentences, grade {prof['reading_grade']} reading level.")
    print(f"Saved {PROFILE.name}, {RULES.name}, {CLINE_RULES.relative_to(ROOT)} - no original text was stored.")
    if "--discard" in argv and files:
        recycle(files)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
