"""Pick up study guides you downloaded from Canvas and get them ready for the pipeline.

  python ingest.py            move new study guides from Downloads into inbox/ and make guides/*.md
  python ingest.py --dry-run  show what would happen
  python ingest.py --json     machine-readable result (used by the dashboard / run-pipeline)

A file counts as a study guide when its name says so ("Study Guide", "Guided Notes", ...) and it is
.docx, .pdf, .md or .txt. The course is found from the file name (pipeline.config.json "courses"
-> "match", or your Canvas course codes), the module from "M4" / "Module 4" / "Unit 4".

Blank guides are MOVED to inbox/originals (so Downloads stays clean and the filled copy can be
made from the original). Guides you already filled in yourself are left where they are.
Existing guides/<name>.md files are never overwritten.
"""
from __future__ import annotations

import json
import re

import guard
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
INBOX = ROOT / "inbox"
ORIG = INBOX / "originals"
INDEX = INBOX / "index.json"
GUIDE_NAME = re.compile(r"study\s*-?\s*guide|guided\s*notes|review\s*sheet|note\s*sheet", re.I)
EXTS = {".docx", ".pdf", ".md", ".txt"}


def cfg() -> dict:
    p = ROOT / "pipeline.config.json"
    return json.loads(p.read_text(encoding="utf-8-sig")) if p.exists() else {}


def downloads_dir() -> Path:
    c = cfg().get("downloads_dir")
    if c:
        return Path(c).expanduser()
    try:  # the real Downloads folder, even if it was moved
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders") as k:
            return Path(winreg.QueryValueEx(k, "{374DE290-123F-4565-9164-39C4925E467B}")[0])
    except Exception:
        return Path.home() / "Downloads"


def squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def courses() -> dict[str, dict]:
    out = {}
    for name, v in (cfg().get("courses") or {}).items():
        v = v if isinstance(v, dict) else {"id": v}
        out[name] = {"id": v.get("id"), "match": [squash(m) for m in v.get("match", [])]}
    return out


def canvas_codes() -> dict[str, str]:
    """course id -> squashed course-code root (e.g. APHIST-062-300-002 -> aphist062), best effort."""
    try:
        import canvas_scrape
        res = {}
        for c in canvas_scrape.get("/api/v1/courses?per_page=100&enrollment_state=active"):
            code = c.get("course_code") or ""
            parts = re.split(r"[-\s_]+", code)
            root = squash("".join(parts[:2])) if len(parts) >= 2 else squash(code)
            if root:
                res[str(c["id"])] = root
        return res
    except BaseException:
        return {}


def match_course(fname: str, cs: dict, codes: dict) -> str | None:
    f = squash(fname)
    for name, c in cs.items():
        if any(m and m in f for m in c["match"]):
            return name
    for name, c in cs.items():
        root = codes.get(str(c["id"]))
        if root and root in f:
            return name
    return None


def module_of(fname: str) -> str | None:
    m = re.search(r"(?:module|mod|unit|week|chapter|ch|m|u)\s*[-_ ]?\s*0*(\d{1,2})(?!\d)", fname, re.I)
    return m.group(1) if m else None


def _cells(row: str) -> list[str]:
    return [c.strip() for c in row.strip().strip("|").split("|")]


def _chart(rows: list[str]) -> str:
    """A Word chart as a standard Markdown table, so the writer keeps its shape: the chart's own
    header row (column titles above empty cells) gets a separator; a chart without one gets a
    plain header row first."""
    cells = [_cells(r) for r in rows]
    width = max(len(c) for c in cells)
    first = cells[0]
    has_header = len(cells) > 1 and any(first[1:]) and not any(c[1:] and any(c[1:]) for c in cells[1:])
    if has_header:
        out = [rows[0], "|" + "---|" * width] + rows[1:]
    else:
        head = ["Item"] + ["Your notes"] * (width - 1)
        out = ["| " + " | ".join(head) + " |", "|" + "---|" * width] + rows
    return "\n".join(out)


def _blocks(kept: list[str]) -> list[str]:
    """Paragraphs one by one; consecutive chart rows become one table."""
    out, rows = [], []
    for l in kept + [""]:
        if l.lstrip().startswith("|"):
            rows.append(l.strip()); continue
        if rows:
            out.append(_chart(rows)); rows = []
        if l:
            out.append(l)
    return out


def guide_markdown(path: Path, title: str) -> tuple[str, int, int]:
    """(markdown, questions, already_answered) for a downloaded guide."""
    import canvas_scrape
    import style
    ext = path.suffix.lower()
    if ext == ".docx":
        import docx
        text = canvas_scrape.docx_text(docx.Document(str(path)))
        answered = len(style.units_from_docx(path))
    elif ext == ".pdf":
        text = canvas_scrape.file_text(path.name, path.read_bytes())
        answered = len(style.units_from_text(text))
    else:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        answered = len(style.units_from_text(text))
    lines = [l.rstrip() for l in text.splitlines()]
    body = "\n\n".join(_blocks([l for l in lines if l.strip()]))
    md = f"# {title}\n\n{body}\n"
    import grade
    # questions/prompts, plus chart rows with an empty cell to fill
    blank_rows = sum(1 for l in lines if l.strip().startswith("|") and re.search(r"\|\s*\|", l.strip()))
    qs = len(grade.parse_guide(md)) + blank_rows
    return md, qs, answered


def import_file(path: Path, stem: str, course: str, mod: str) -> dict:
    """Register a study guide file (e.g. downloaded from Canvas by canvas_scrape) as guides/<stem>.md."""
    if guard.SECTION.search(path.stem):
        raise SystemExit(f"{path.name} looks like a test, quiz, exam or DBQ - this tool only fills in study guides")
    ORIG.mkdir(parents=True, exist_ok=True)
    dest = ORIG / path.name
    if dest.resolve() != path.resolve():
        shutil.copy2(path, dest)
    md, qs, _ = guide_markdown(dest, f"Study Guide - {course} Module {mod}")
    gp = ROOT / "guides" / f"{stem}.md"
    if not gp.exists():
        gp.parent.mkdir(exist_ok=True)
        gp.write_text(md, encoding="utf-8")
    idx = load_index()
    idx[stem] = {"original": str(dest.relative_to(ROOT)), "course": course, "module": mod,
                 "ingested_at": time.strftime("%Y-%m-%d %H:%M"), "from": "canvas"}
    INDEX.write_text(json.dumps(idx, indent=2), encoding="utf-8")
    return {"stem": stem, "questions": qs, "file": dest.name}


def load_index() -> dict:
    return json.loads(INDEX.read_text(encoding="utf-8")) if INDEX.exists() else {}


def run(dry: bool = False) -> dict:
    dl = downloads_dir()
    cs, codes = courses(), None
    idx = load_index()
    res = {"downloads": str(dl), "new": [], "existing": [], "left_alone": [], "unknown": []}
    files = sorted((p for p in dl.iterdir() if p.is_file() and p.suffix.lower() in EXTS and GUIDE_NAME.search(p.stem)
                    and not guard.SECTION.search(p.stem)),  # never tests, quizzes, exams or DBQs
                   key=lambda p: p.stat().st_mtime, reverse=True) if dl.exists() else []
    seen: set[str] = set()
    for p in files:
        name = match_course(p.name, cs, {})
        if not name and cs:
            codes = canvas_codes() if codes is None else codes
            name = match_course(p.name, cs, codes)
        mod = module_of(re.sub(r"\(\d+\)", "", p.stem.replace(name or "~", "")))
        if not name or not mod:
            res["unknown"].append({"file": p.name, "why": "course not recognised" if not name else "no module number in name"})
            continue
        stem = f"{name}-m{mod}"
        md, qs, answered = guide_markdown(p, f"Study Guide - {name} Module {mod}")
        entry = {"file": p.name, "stem": stem, "questions": qs}
        if answered >= max(4, qs // 2):  # the student's own filled-in work: never move or touch it
            res["left_alone"].append({**entry, "why": f"already filled in ({answered} answers)"})
            continue
        if stem in seen:  # older duplicate download ("... (1).docx") of a guide we just handled
            res["left_alone"].append({**entry, "why": "older duplicate"})
            continue
        seen.add(stem)
        gp = ROOT / "guides" / f"{stem}.md"
        exists = gp.exists()
        if not dry:
            ORIG.mkdir(parents=True, exist_ok=True)
            dest = ORIG / p.name
            if dest.exists():
                dest = ORIG / f"{p.stem}-{time.strftime('%Y%m%d-%H%M%S')}{p.suffix}"
            shutil.move(str(p), dest)
            idx[stem] = {"original": str(dest.relative_to(ROOT)), "course": name, "module": mod,
                         "ingested_at": time.strftime("%Y-%m-%d %H:%M")}
            if not exists:
                gp.parent.mkdir(exist_ok=True)
                gp.write_text(md, encoding="utf-8")
        (res["existing"] if exists else res["new"]).append(entry)
    if not dry:
        INBOX.mkdir(exist_ok=True)
        INDEX.write_text(json.dumps(idx, indent=2), encoding="utf-8")
    return res


def main(argv: list[str]) -> int:
    if "-h" in argv or "--help" in argv:
        print(__doc__); return 0
    if "--file" in argv:  # python ingest.py --file PATH --as <course>-m<N>
        path, stem = Path(argv[argv.index("--file") + 1]), argv[argv.index("--as") + 1]
        m = re.match(r"^(.+)-m(\d+)$", stem)
        if not m:
            raise SystemExit("--as must look like <course>-m<N>")
        r = import_file(path, stem, m.group(1), m.group(2))
        print(f"guides/{stem}.md from {r['file']} ({r['questions']} questions)")
        return 0
    r = run(dry="--dry-run" in argv)
    if "--json" in argv:
        print(json.dumps(r)); return 0
    verb = "would move" if "--dry-run" in argv else "moved"
    print(f"Downloads: {r['downloads']}")
    for e in r["new"]:
        print(f"  NEW   {e['file']} -> guides/{e['stem']}.md ({e['questions']} questions; original {verb} to inbox)")
    for e in r["existing"]:
        print(f"  have  {e['file']} -> guides/{e['stem']}.md already exists (original {verb} to inbox)")
    for e in r["left_alone"]:
        print(f"  skip  {e['file']}: {e['why']}")
    for e in r["unknown"]:
        print(f"  ?     {e['file']}: {e['why']} - add a \"match\" for it in pipeline.config.json")
    if not any(r[k] for k in ("new", "existing", "left_alone", "unknown")):
        print("  no study guides found")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
