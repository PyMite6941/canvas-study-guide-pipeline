# Canvas Study Helper - how to run it

**Hard limits (enforced by `.clinerules/hooks/PreToolUse.js`, which blocks and logs anything else and
ends the session):** in this folder you only download study guides and fill them in through the
pipeline, which writes in the student's own style. You never open, take, answer or submit quizzes,
tests, exams or DBQs, never use the Canvas or browser tools, never edit files yourself, and only run
the commands in the table below. The pipeline also leaves DBQ/HIPP, essay, thesis and test parts of a
study guide blank (`guard.py`).

**Quality check:** every run checks each answer against the module's own material (`qc.py`, no AI
involved). Answers the material does not back up are re-answered from the best matching passages
before the auditor sees the draft, and `python status.py` shows a QC line per guide. If a guide
still shows 2 or more unsupported answers, retry it once (`.\pipeline-bg.ps1 -Guide <guide> -Redo`).
To see which answers were flagged and the passage that came closest: `python qc.py <guide>`.

This folder is a tool that fills in Canvas course study guides from that course's own material.
When the user asks you to work on study guides, use these commands (PowerShell, from this folder).
This is Windows PowerShell 5.1: never use `&&`, use `;`. Pipeline runs take minutes and your commands
time out, so start them with `.\pipeline-bg.ps1 <args>` and then run `python status.py --wait 20 --poll 1`, then each next command it prints (the --poll number goes up; Cline stops a session after 5 identical commands)
until it prints `pipeline: idle`.
Do not write study-guide answers yourself: the pipeline does that, with an accuracy check.

| Want | Command |
|---|---|
| Process study guides just downloaded from Canvas | `.\pipeline-bg.ps1 -Inbox` |
| One guide (pulls the module from Canvas if needed) | `.\pipeline-bg.ps1 -Guide <course>-m<N>` |
| Redo a guide with fresh course material | `.\pipeline-bg.ps1 -Guide <course>-m<N> -RefreshSource -Redo` |
| Progress / results | `python status.py --wait 20 --poll 1` |
| See courses / modules | `python canvas_scrape.py courses` / `python canvas_scrape.py modules <course>` |
| Fix the Canvas sign-in | `python refresh_cookie_pw.py --force` (the user must be signed in to Canvas in Chrome) |
| What the style profile says | `python style.py show` |

- Guides live in `guides/<course>-m<N>.md`; course material in `sources/`; results in `out/`;
  filled Word copies in the user's `Downloads\Completed Study Guides`.
- Course short names and ids are in `pipeline.config.json`.
- Never pass the Canvas login (cookie) through chat or into files other than the configs the scripts use.
- Never open or answer quizzes or tests, and never submit anything to Canvas.
- Report results honestly: the verdict, grade and "Not covered" count from `out/<stem>-status.json`.
