# Real tools only

- Use only real tool calls. If an MCP server or tool is missing, fails, times out, or looks
  mocked (for example a server whose command is `echo`), STOP and report it. Never simulate,
  guess, or reconstruct what a tool would have returned.
- Never present an old file (modules_list.txt, source.md, an earlier draft) as fresh output.
  If you reuse a file, say which file and how old it is.
- Study-guide answers are produced by `run-all.ps1` (OmniRoute writer + auditor). Do not
  write or edit answers in `out/*-draft.md` yourself, and do not bypass the pipeline.
- Course source goes in `sources/<guide>.md` and must come from the matching Canvas module.
  Never fill a guide from another module's material.
- Do not create project-local MCP configs (`.cursor/mcp.json`, `.cline/`, `settings/`).
  They shadow the real global configs.
