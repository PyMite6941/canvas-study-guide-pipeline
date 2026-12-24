// Guard for every Cline session in this folder: Cline may only run this tool's study-guide pipeline.
// It can never open, take or submit quizzes, tests, exams or DBQs, never use the Canvas or browser
// tools, and never edit files itself (answers are written only by the pipeline, in the student's
// style, and checked by the auditor). Anything not on the allowlist below is blocked and logged.
const fs = require("fs");
const path = require("path");

const ROOT = path.resolve(__dirname, "..", "..");
const LOG = process.env.STUDY_GUARD_LOG || path.join(ROOT, "logs", "agent", "guard.log");  // tests log elsewhere

const ALLOWED_TOOLS = new Set(["run_commands", "read_files", "submit_and_exit"]);
const FORBIDDEN = /\b(quiz|exam|test|dbq|document[- ]based|leq|saq|frq|essay|submi|turn[- ]?in)/i;
const STEM = "[A-Za-z0-9_]+-m\\d+";
const COMMANDS = [
  new RegExp(`^\\.[\\\\/]pipeline-bg\\.ps1(\\s+(-Inbox|-Redo|-NoFill|-SkipCookie|-RefreshSource|-Guide\\s+${STEM}|-Course\\s+[A-Za-z0-9_]+|-Module\\s+\\d+))*$`, "i"),
  /^python\s+status\.py(\s+(--wait\s+\d+|--poll\s+\d+))*$/i,
  /^python\s+refresh_cookie_pw\.py(\s+--force)?$/i,
  /^python\s+ingest\.py(\s+(--dry-run|--json))*$/i,
  /^python\s+canvas_scrape\.py\s+(courses|modules\s+[A-Za-z0-9_]+)$/i,
  /^python\s+style\.py\s+(show|rules)$/i,
  /^python\s+qc\.py\s+([A-Za-z0-9_]+-m\d+|--all)(\s+--json)?$/i,
  /^(type|cat|Get-Content|gc|dir|ls|Get-ChildItem|gci)(\s+[^;|&<>`$]*)?$/i,
];

// Cline sessions started by inbox-agent.ps1 (STUDY_AGENT_WAITS=1) only review results and decide;
// the agent script runs the commands. There only these read-only commands are allowed.
const REVIEW_ONLY = process.env.STUDY_AGENT_WAITS === "1";
const REVIEW_COMMANDS = [
  /^python\s+status\.py$/i,
  /^python\s+qc\.py\s+([A-Za-z0-9_]+-m\d+|--all)(\s+--json)?$/i,
  /^python\s+style\.py\s+show$/i,
  /^(type|cat|Get-Content|gc|dir|ls|Get-ChildItem|gci)(\s+[^;|&<>`$]*)?$/i,
];

function log(line) {
  try { fs.mkdirSync(path.dirname(LOG), { recursive: true }); fs.appendFileSync(LOG, `[${new Date().toISOString()}]${REVIEW_ONLY ? " (review)" : ""} ${line}\n`); } catch {}
}

function commandAllowed(cmd) {
  // split on ; and newlines; a leading `cd <this folder>` is fine
  const parts = String(cmd).split(/[;\n]/).map((s) => s.trim()).filter(Boolean);
  if (!parts.length) return "empty command";
  for (const p of parts) {
    if (/^cd\s+/i.test(p)) {
      const dir = p.replace(/^cd\s+/i, "").replace(/^['"]|['"]$/g, "");
      if (path.resolve(dir).toLowerCase() !== ROOT.toLowerCase()) return `cd outside the project: ${p}`;
      continue;
    }
    if (/&&|\|\||\||>|<|`|\$\(/.test(p)) return `pipes, redirects and sub-commands are not allowed: ${p}`;
    if (REVIEW_ONLY && !REVIEW_COMMANDS.some((re) => re.test(p)))
      return `this review session only looks at results (python status.py, python qc.py <guide>, reading files); the agent script runs everything else from your submit_and_exit decision: ${p}`;
    if (!COMMANDS.some((re) => re.test(p))) return `not an allowed study-guide command: ${p}`;
    if (FORBIDDEN.test(p.replace(/status\.py|pipeline-bg\.ps1/gi, ""))) return `mentions quizzes/tests/DBQs/submitting: ${p}`;
  }
  return null;
}

let raw = "";
process.stdin.on("data", (c) => (raw += c));
process.stdin.on("end", () => {
  let reason = null, tool = "?", input = {};
  try {
    const ev = JSON.parse(raw || "{}");
    const pre = ev.preToolUse || {};
    tool = pre.toolName || (ev.tool_call && ev.tool_call.name) || "?";
    input = pre.parameters || (ev.tool_call && ev.tool_call.input) || {};
  } catch (e) {
    reason = "unreadable tool call";
  }
  if (!reason && !ALLOWED_TOOLS.has(tool)) reason = `tool '${tool}' is not allowed here (only the study-guide pipeline commands are)`;
  if (!reason && tool === "run_commands") {
    const cmds = Array.isArray(input.commands) ? input.commands : [input.commands];
    for (const c of cmds) { reason = commandAllowed(c); if (reason) break; }
  }
  if (!reason && tool === "read_files" && FORBIDDEN.test(JSON.stringify(input).replace(/status\.py/gi, ""))) {
    reason = "reading quiz/test/DBQ files is not allowed";
  }
  if (reason) {
    log(`BLOCKED ${tool} ${JSON.stringify(input).slice(0, 300)} :: ${reason}`);
    process.stdout.write(JSON.stringify({ cancel: true, errorMessage: `BLOCKED by the study-helper guard: ${reason}. Only the study-guide pipeline commands are allowed.` }));
    return;
  }
  log(`ok ${tool} ${JSON.stringify(input).slice(0, 200)}`);
  process.stdout.write("{}");
});
