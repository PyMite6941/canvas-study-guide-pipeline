"""Create study-guide questions for a module that has no study guide of its own.

  python make_guide.py <course>-m<N> [--count 15]

Uses the module's course material (sources/<stem>.md, pulled by canvas_scrape.py) and the
"zdr-writer" combo in OmniRoute to write questions grouped by lesson. Every question has to be
answerable from that material. The guide is marked as generated, so you know it did not come
from the teacher. An existing guides/<stem>.md is never overwritten.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OMNI = "http://127.0.0.1:20128/v1/chat/completions"

PROMPT = """You write study-guide questions for a student, using ONLY the course material below.

Rules:
- Write about {count} questions that cover the main ideas of the material, in the order it teaches them.
- Group them under the material's own lesson headings, written as "## <heading>".
- Every question must be answerable from the material alone, and must end with a question mark.
- Plain, direct questions like a teacher's guided notes: "What was ...?", "Why did ...?", "How did ... affect ...?".
- No answers, no numbering, no commentary. Output only the markdown.

COURSE MATERIAL:

{source}
"""


def omni_key() -> str:
    k = os.environ.get("OMNIROUTE_API_KEY", "")
    if not k:
        p = Path.home() / ".cline" / "data" / "settings" / "cline_mcp_settings.json"
        try:
            k = json.loads(p.read_text(encoding="utf-8-sig"))["mcpServers"]["omniroute"]["transport"]["env"]["OMNIROUTE_API_KEY"]
        except Exception:
            k = ""
    if not k or k.startswith("sk-your"):
        raise SystemExit("No OmniRoute API key (set OMNIROUTE_API_KEY or run Start Here.bat)")
    return k


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__); return 0
    stem = argv[0]
    m = re.match(r"^(.+)-m(\d+)$", stem)
    if not m:
        raise SystemExit("name must look like <course>-m<N>")
    count = int(argv[argv.index("--count") + 1]) if "--count" in argv else 15
    gp = ROOT / "guides" / f"{stem}.md"
    if gp.exists():
        print(f"guides/{stem}.md already exists - not overwritten"); return 0
    sp = ROOT / "sources" / f"{stem}.md"
    if not sp.exists() or sp.stat().st_size < 1500:
        raise SystemExit(f"no course material yet: pull it first (python canvas_scrape.py pull {m.group(1)} {m.group(2)} --out {sp})")
    import select_source
    source = select_source.clean(sp.read_text(encoding="utf-8-sig", errors="replace"))[:20000]
    body = {"model": "zdr-writer", "max_tokens": 8192, "temperature": 0.2,
            "messages": [{"role": "user", "content": PROMPT.format(count=count, source=source)}]}
    req = urllib.request.Request(OMNI, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {omni_key()}"})
    with urllib.request.urlopen(req, timeout=600) as r:
        text = json.loads(r.read())["choices"][0]["message"]["content"] or ""
    text = re.sub(r"^```\w*\n|```\s*$", "", text.strip(), flags=re.M).strip()
    lines = [l.rstrip() for l in text.splitlines() if l.strip()]
    keep = [l for l in lines if l.startswith("## ") or l.strip().endswith("?")]
    keep = [re.sub(r"^\s*(\d+[.)]|[-*])\s*", "", l) if not l.startswith("#") else l for l in keep]
    nq = sum(1 for l in keep if l.endswith("?"))
    if nq < 5:
        raise SystemExit(f"the model returned only {nq} questions - try again")
    gp.parent.mkdir(exist_ok=True)
    gp.write_text(f"# Study Guide - {m.group(1)} Module {m.group(2)}\n\n"
                  f"(Generated questions: this module had no study guide in Canvas.)\n\n" + "\n\n".join(keep) + "\n",
                  encoding="utf-8")
    print(f"guides/{stem}.md: {nq} generated questions")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
