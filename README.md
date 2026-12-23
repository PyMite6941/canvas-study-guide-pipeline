# Canvas Study Helper

A Windows tool that makes Canvas courses easier to manage. It collects a module's pages and
study-guide questions in one place, then builds a **study guide drafted only from that course
material**: short, plain answers, with every gap clearly marked.

> **New here? Read [QUICKSTART.md](QUICKSTART.md).** It's two double-clicks, with no coding needed.

- **Grounded in your course.** Answers come only from the module text you provide or pull from
  Canvas. A second AI pass checks every claim against that text. Anything the material doesn't
  cover comes back as `Not covered in the materials - ...` instead of a guess.
- **Easy to read.** You choose the style by giving a few examples of how you like answers written
  (short and plain by default). Filler phrases are filtered out.
- **Checked every time.** Each guide gets a 0–100 score for completeness, accuracy against the
  source, style and wording. Bad or cut-off runs never replace a good one.
- **Simple to run.** Use `Start Here.bat` for setup and `Study Helper.bat` for a menu. There's an
  optional private dashboard you can open from your phone over Tailscale.

## Using it responsibly

Use this to organize and review course material. Read and check every guide before you rely on it.
Follow your school's and your teachers' rules on AI tools, and don't submit generated text as your
own work where that isn't allowed. The tool only uses material you can already see in Canvas, and
your Canvas login stays on your computer.

## How it works

```
Downloads/*Study Guide*.docx ─► inbox ─► guides/<course>-m<N>.md ─┐
Canvas module (pages, linked files, readings) ─► sources/ ─────────┼─► writer ─► checker ─► grade
style profile (numbers only, from your writing) ───────────────────┘   (AI via OmniRoute)
                                     ─► out/<guide>-draft.md + Downloads/Completed Study Guides/*.docx
```

1. **Pick up:** a study guide you download from Canvas is picked up from Downloads within 5
   minutes. You can also pick a course and module in the dashboard; it then downloads the study
   guide from Canvas itself. If a module has no study guide, questions are generated from its
   material and labelled as generated.
2. **Course material:** read straight from the Canvas API. That covers every page in the module,
   the course files those pages link to (textbook chapters, transcripts, text versions of
   interactives), and optionally public readings from sites you allow. Quizzes are never opened.
3. **Write and check:** the most relevant passages go to the writer, and a second pass checks
   every answer against them.
4. **Deliver:** the answers are written into a copy of the original Word file.

| Piece | What it does |
|---|---|
| `Start Here.bat` / `setup.ps1` | Guided setup: installs tools, asks for your Canvas address, courses, style samples and AI key |
| `Study Helper.bat` / `study.ps1` | Everyday menu: new guide, make guide, open result, check everything, fix Canvas login |
| `run-all.ps1` | Writer, then checker, then grader, for one guide or all of them |
| `run-pipeline.ps1` | Optional automation: pulls module pages from Canvas with Cline, optionally exports to Google Docs |
| `canvas_scrape.py` | Reads a module's real material from Canvas (any course) |
| `ingest.py` | Picks up study guides from Downloads; leaves guides you filled in yourself alone |
| `style.py` | Learns your writing style from your own past work and keeps **only numbers and blanked patterns**, never your text |
| `select_source.py` | Fits big modules (textbook chapters) to the model by keeping the passages that matter |
| `make_guide.py` | Writes questions for modules that have no study guide |
| `fill_docx.py` | Puts the answers into a copy of the original Word study guide |
| `grade.py` | The 0–100 quality check (also has unit tests) |
| `refresh_cookie_pw.py` | Keeps your Canvas sign-in working by reading it from your own Chrome. The login is never sent to an AI |
| `dashboard/` | Optional private web dashboard (Tailscale + Caddy) |

### The grade

| Part | Points | What it checks |
|---|---|---|
| Questions | 35 | Every question kept word for word, in order, answered once |
| Accuracy | 25 | The checker found every claim in the course material |
| Style | 25 | Answer length and tone close to your samples |
| Wording | 15 | No filler or "AI-sounding" phrases, no citation clutter, no copied sample text |

## Requirements

Windows 10/11, Google Chrome, and an AI provider you can use through
[OmniRoute](https://www.npmjs.com/package/omniroute) (several offer free tiers). Setup installs
Node.js, Python and the command-line tools it needs.

Some schools let students create Canvas API tokens (Canvas → Account → Settings). If yours does,
you can set `CANVAS_API_TOKEN` instead of using the browser sign-in.

## For technical users

```powershell
.\setup.ps1 -Dashboard                 # setup plus the private dashboard
.\run-all.ps1 -Guide history1-m9       # one guide from the command line
.\run-pipeline.ps1 -Guide history1-m9.md -SkipDoc   # pull Canvas pages with Cline, then write
python grade.py --latest               # re-grade the newest runs
python -m unittest discover tests -v   # tests (also run in CI)
```

**Dashboard security:**
- Caddy listens only on your Tailscale address, with TLS from `tailscaled`.
- The dashboard listens on `127.0.0.1` and only accepts requests carrying Caddy's per-install
  secret.
- Each visitor's tailnet identity is checked with `tailscale whois` against
  `dashboard/config.json`.
- State-changing requests need a CSRF header plus a same-origin check, and the page runs under a
  strict CSP.
- Other devices on your tailnet need `dashboard\firewall.ps1` once (as Administrator).

**Privacy:** the `.gitignore` is an allowlist, so your samples, course material, guides, outputs,
configs and logs are never committed.

## Uninstalling

Double-click **Uninstall.bat** (or menu option **U**). It deletes nothing until you choose:

- **Programs only:** removes the background tasks, autostart, dashboard service, and any tools
  this setup installed. Keeps the folder and all your guides and data.
- **Everything:** the above, plus the data those tools stored, plus this whole folder. You have to
  type `DELETE` to confirm.

Tools that were already on your computer before setup are never removed. Setup records what it
installs in `.install-manifest.json`. Add `-WhatIf` to see what would happen without changing
anything.

## License

[MIT](LICENSE): free to use, change and share, including commercially, as long as the copyright
notice crediting **PyMite6941** stays in copies. If you build on it, a link back to this repo is
appreciated.
