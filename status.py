"""Pipeline status for people and agents.

  python status.py              is a run in progress? + every guide's verdict/grade/gaps/filled copy
  python status.py --wait 20 --poll 1   wait (at most 20 s) while a run is in progress, then report
Always returns within Cline's 30 s command limit. While a run is in progress it prints the next
poll command with --poll counted up, so an agent never repeats an identical command (Cline stops
a session after 5 identical commands in a row).
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def running() -> int | None:
    lock = ROOT / "out" / ".pipeline.lock"
    if not lock.exists():
        return None
    try:
        pid = int(lock.read_text().split()[0])
    except Exception:
        return None
    out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True).stdout
    return pid if str(pid) in out else None


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    def arg(name: str) -> int:
        try:
            return int(argv[argv.index(name) + 1]) if name in argv else 0
        except (IndexError, ValueError):
            return 0
    wait = min(arg("--wait"), 20)
    poll = arg("--poll")
    end = time.time() + wait
    while wait and running() and time.time() < end:
        time.sleep(min(4, max(0.5, end - time.time())))
    pid = running()
    log = ROOT / "logs" / "pipeline-last.log"
    if pid:
        print(f"pipeline: RUNNING (pid {pid}). Next run exactly: python status.py --wait 20 --poll {poll + 1}")
        if log.exists():
            tail = [l for l in log.read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()][-6:]
            print("latest output:\n  " + "\n  ".join(tail))
        return 0
    print("pipeline: idle")
    if log.exists():
        text = log.read_text(encoding="utf-8", errors="replace")
        m = text.rfind("=== Summary ===")
        if m >= 0:
            print("last run summary:\n" + text[m + 16:].rstrip())
        for line in text.splitlines():
            if re.search(r"not recognised|expired|could not|ERROR|Usage:", line):
                print("note: " + line.strip())
    lr = ROOT / "out" / "last-run.json"
    last = json.loads(lr.read_text(encoding="utf-8-sig")).get("guides", []) if lr.exists() else []
    if isinstance(last, str):
        last = [last]
    print("\nguides in the last run (act only on these): " + (", ".join(last) if last else "none"))
    for g in last:  # QC: answers checked against the module's own material (qc.py)
        qp = ROOT / "out" / f"{g}-qc.json"
        if not qp.exists():
            continue
        q = json.loads(qp.read_text(encoding="utf-8"))
        print(f"  QC {g}: {q.get('supported', 0)}/{q.get('answers', 0)} answers backed by the material, "
              f"{q.get('weak', 0)} weak, {q.get('unsupported', 0)} unsupported, {q.get('gaps', 0)} not covered")
        for f in [f for f in q.get("flagged", []) if f["status"] == "unsupported"][:5]:
            print(f"    unsupported: {f['item'][:60]} -> {f['answer'][:90]}")
    idx = json.loads((ROOT / "inbox" / "index.json").read_text(encoding="utf-8")) if (ROOT / "inbox" / "index.json").exists() else {}
    print("\nall guides (for reference only):")
    print("guide            verdict     grade  gaps  QC (backed/answers)  filled copy")
    for g in sorted((ROOT / "guides").glob("*.md")):
        st = ROOT / "out" / f"{g.stem}-status.json"
        s = json.loads(st.read_text(encoding="utf-8-sig")) if st.exists() else {}
        filled = "-"
        if g.stem in idx:
            try:
                import fill_docx
                fp = fill_docx.output_dir() / fill_docx.filled_name(Path(idx[g.stem]['original']).stem)
                filled = str(fp) if fp.exists() else "not yet"
            except Exception:
                pass
        qp = ROOT / "out" / f"{g.stem}-qc.json"
        qc = "-"
        if qp.exists():
            q = json.loads(qp.read_text(encoding="utf-8"))
            qc = f"{q.get('supported', 0)}/{q.get('answers', 0)}" + (f" ({q['unsupported']} unsupp.)" if q.get("unsupported") else "")
        print(f"{g.stem:<16} {s.get('verdict', 'not run'):<11} {str(s.get('grade', '-')):<6} {str(s.get('not_covered', '-')):<5} {qc:<20} {filled}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
