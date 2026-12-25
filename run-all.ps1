# run-all.ps1 - process every guide in guides\ with its matching source in sources\
# Modes:
#   .\run-all.ps1                      sequential, all guides (default)
#   .\run-all.ps1 -Guide guide_01      process only one guide
#   .\run-parallel.ps1                 parallel, all guides (see run-parallel.ps1)
# Logging: every model call, response, and verdict is written to logs/run/<stem>-<timestamp>.log
[CmdletBinding()]
param(
    [string]$Dir = "",
    [string]$OutDir = "out",
    [string]$Guide = ""
)
$ErrorActionPreference = "Stop"
# Reasoning models spend part of max_tokens on hidden reasoning; 2048 truncated M8 drafts.
$MAXTOKENS = 8192
$AUDITOR_MAXTOKENS = 12288
$MAX_RETRY_TOKENS = 16384
if (-not $Dir) {
    if ($PSScriptRoot) { $Dir = $PSScriptRoot }
    elseif ($MyInvocation.MyCommand.Path) { $Dir = Split-Path -Parent $MyInvocation.MyCommand.Path }
    else { $Dir = (Get-Location).Path }
}
$Dir = [System.IO.Path]::GetFullPath($Dir)
Set-Location -LiteralPath $Dir
$OutAbs = if ([System.IO.Path]::IsPathRooted($OutDir)) { $OutDir } else { Join-Path $Dir $OutDir }
$OutAbs = [System.IO.Path]::GetFullPath($OutAbs)
if (-not (Test-Path -LiteralPath $OutAbs)) { New-Item -ItemType Directory -Path $OutAbs -Force | Out-Null }

# --- Logging setup ---
$logDir = Join-Path $Dir "logs\run"
if (-not (Test-Path -LiteralPath $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
$runStamp = Get-Date -Format "yyyyMMdd-HHmmss"
$runLog = Join-Path $logDir "run-$runStamp.log"
function Write-RunLog($m) {
    $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $m"
    Add-Content -Path $runLog -Value $line
    Write-Host $line
}
function Write-ModelLog($guide, $model, $role, $content) {
    $ml = Join-Path $logDir "$($guide)-$runStamp-$model.log"
    $entry = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] ROLE=$role`n`n$content`n`n---END---`n"
    Add-Content -Path $ml -Value $entry
}

Write-RunLog ""
Write-RunLog "  Working dir: $Dir"
Write-RunLog "  Output dir : $OutAbs"
Write-RunLog "  Run stamp  : $runStamp"
Write-RunLog "  Log dir    : $logDir"

# Pre-flight
# OmniRoute key: env var, else Cline's MCP config, else Cursor's
$key = [string]$env:OMNIROUTE_API_KEY
foreach ($cfgFile in @((Join-Path $env:USERPROFILE ".cline\data\settings\cline_mcp_settings.json"), (Join-Path $env:USERPROFILE ".cursor\mcp.json"))) {
    if ($key -or -not (Test-Path -LiteralPath $cfgFile)) { continue }
    try {
        $o = (Get-Content -LiteralPath $cfgFile -Raw | ConvertFrom-Json).mcpServers.omniroute
        $key = [string]$(if ($o.transport) { $o.transport.env.OMNIROUTE_API_KEY } else { $o.env.OMNIROUTE_API_KEY })
    } catch { }
}
if (-not $key -or $key -like "sk-your*") { throw "No OmniRoute API key - run setup (Start Here.bat) or set OMNIROUTE_API_KEY" }
$base = "http://127.0.0.1:20128/v1"
try {
    # /api/health is instant; /v1/models lists ~1000 models and can take 25s+
    $null = Invoke-WebRequest -Uri "http://127.0.0.1:20128/api/health" -UseBasicParsing -TimeoutSec 30
    Write-RunLog "  OmniRoute  : HTTP 200"
} catch {
    Write-RunLog "  OmniRoute  : NOT RUNNING - start with: omniroute --no-open"
    exit 1
}

function To-Ascii([string]$s) {
    if (-not $s) { return "" }
    $s = $s -replace [char]0x2014,'-' -replace [char]0x2013,'-' -replace [char]0x2018,"'" -replace [char]0x2019,"'"
    $s = $s -replace [char]0x201C,'"' -replace [char]0x201D,'"' -replace [char]0x2026,'...' -replace [char]0x00A0,' '
    # strip accents (Genêt -> Genet) instead of blanking them
    $s = [regex]::Replace($s.Normalize([Text.NormalizationForm]::FormD), '\p{Mn}', '')
    return [regex]::Replace($s, '[^\x09\x0A\x0D\x20-\x7E]', ' ')
}
function Read-T($p) {
    if (-not (Test-Path -LiteralPath $p)) { return "" }
    return (To-Ascii (Get-Content -LiteralPath $p -Raw -Encoding UTF8))
}
function Strip-F($t) {
    $t = ([string]$t).Trim(); $f = ([string][char]96) * 3
    $m = [regex]::Match($t, "(?s)$f(?:markdown|json)?\s*\r?\n(.*?)$f")
    if ($m.Success) { return $m.Groups[1].Value.Trim() }
    return $t
}
function Chat($model, $system, $user, [int]$max = 4096, $guideTag = "run") {
    $obj = @{ model=$model; messages=@(@{role='system';content=$system},@{role='user';content=$user}); max_tokens=$max; temperature=0.2 }
    $json = $obj | ConvertTo-Json -Depth 6 -Compress
    $bytes = [Text.Encoding]::UTF8.GetBytes($json)
    $start = Get-Date
    $last = ""
    $tries = 3
    for ($i=1; $i -le $tries; $i++) {
        try {
            $resp = Invoke-RestMethod -Uri "$base/chat/completions" -Method Post `
                -Headers @{Authorization="Bearer $key"} -ContentType "application/json; charset=utf-8" `
                -Body $bytes -TimeoutSec 600
            $elapsed = ((Get-Date) - $start).TotalSeconds
            $content = [string]$resp.choices[0].message.content
            $finish = [string]$resp.choices[0].finish_reason
            Write-RunLog ("    [$model] max $max tokens, {0:N1}s, response $($content.Length) chars, finish=$finish" -f $elapsed)
            # Log the full exchange for thinking/eval review
            $logEntry = "===== MODEL CALL ====="
            $logEntry += "`nMODEL=$model"
            $logEntry += "`nMAX_TOKENS=$max"
            $logEntry += "`nELAPSED_SECONDS=$elapsed"
            $logEntry += "`nATTEMPT=$i"
            $logEntry += "`n===== SYSTEM ====="
            $logEntry += "`n$system"
            $logEntry += "`n===== USER ====="
            $logEntry += "`n$user"
            $logEntry += "`n===== RESPONSE ====="
            $logEntry += "`n$content"
            $logEntry += "`n===== END MODEL CALL ====="
            Add-Content -Path (Join-Path $logDir "$guideTag-$runStamp-$model.log") -Value ($logEntry + "`n")
            return $resp
        } catch {
            $last = $_.Exception.Message
            try { $r = New-Object IO.StreamReader($_.Exception.Response.GetResponseStream()); $t=$r.ReadToEnd(); if ($t) { $last=$t } } catch {}
            Write-RunLog "    retry $i/$($tries): $($last.Substring(0,[Math]::Min(140,$last.Length)))" -ForegroundColor Yellow
            if ($last -match "truncated|finish_reason: length|token limit|timed out") {
                # the model ran out of room (or time) while reasoning: switch its thinking off so it
                # answers directly (a bigger budget rarely helped and cost minutes per try)
                if (-not $obj.ContainsKey("chat_template_kwargs")) {
                    $obj.chat_template_kwargs = @{ enable_thinking = $false }
                    Write-RunLog "    next try without the model's thinking step"
                } else {
                    $max = [Math]::Min(24576, [int]($max * 1.6))
                    $obj.max_tokens = $max
                    Write-RunLog "    next try with max $max tokens"
                }
                $bytes = [Text.Encoding]::UTF8.GetBytes(($obj | ConvertTo-Json -Depth 6 -Compress))
            }
            # OmniRoute itself busy or rate-limited (all providers skipped, combo timeout): wait it out
            # with growing pauses (up to ~20 min in all) instead of failing the guide
            if ($last -match "temporarily unavailable|COMBO_TIMEOUT|rate.?limit|429|503|Unable to connect|actively refused") {
                if ($tries -lt 8) { $tries = 8 }
                $pause = [Math]::Min(300, 30 * $i)
                Write-RunLog "    OmniRoute busy - waiting $pause s"
                if ($i -lt $tries) { Start-Sleep -Seconds $pause }
            } elseif ($i -lt $tries) { Start-Sleep -Seconds 15 }
        }
    }
    throw "call failed: $last"
}

$writerSys  = Read-T (Join-Path $Dir "writer_system.txt")
$auditorSys = Read-T (Join-Path $Dir "auditor_system.txt")
# Style: style_rules.txt (built by style.py from the student's writing - numbers and blanked
# patterns only, no old answers). Legacy samples.txt is used only if no profile exists yet.
$styleRules = Read-T (Join-Path $Dir "style_rules.txt")
$samples    = if ($styleRules.Trim()) { "" } else { ((Read-T (Join-Path $Dir "samples.txt")) -split "`n" | Where-Object { $_.Trim() -and $_ -notmatch '^\s*#' }) -join "`n" }
if (-not $styleRules.Trim() -and -not $samples.Trim()) { $styleRules = "STYLE: short, plain answers, usually one sentence of 10-25 words. Start straight with the content." }

$guideFolder  = Join-Path $Dir "guides"
$sourceFolder = Join-Path $Dir "sources"
$allGuides = @(Get-ChildItem -LiteralPath $guideFolder -Filter "*.md" -File | Sort-Object Name)

# Filter to a single guide if -Guide was specified
if ($Guide) {
    $guides = @($allGuides | Where-Object { $_.Name -eq $Guide -or $_.BaseName -eq $Guide -or $_.Name -eq ($Guide + ".md") })
    if ($guides.Count -eq 0) { throw "Guide '$Guide' not found in $guideFolder" }
    Write-RunLog "  Single-guide mode: $($guides[0].Name)"
} else {
    $guides = $allGuides
    if ($guides.Count -eq 0) { throw "No .md files in $guideFolder" }
}

# Second look at "Not covered in the materials" answers: each one gets its own best passages from the
# FULL material (the writer only saw a 20000-char selection). Returns the new draft + passages used.
# Auditor replies sometimes wrap, repeat or break their JSON, or list items they then call supported:
# audit_json.py recovers the readable audit and drops entries the auditor itself cleared.
function Clean-Audit($stem, [string]$reply) {
    $f = Join-Path $OutAbs "$stem-audit-raw.txt"
    [IO.File]::WriteAllText($f, $reply, [Text.Encoding]::UTF8)
    $c = & { $ErrorActionPreference = "Continue"; & python (Join-Path $Dir "audit_json.py") $f 2>&1 } | Out-String
    Remove-Item $f -ErrorAction SilentlyContinue
    if ($c.Trim().StartsWith("{")) { return $c.Trim() }
    return $reply
}

# True when an audit FAIL names no real problem and QC finds no unsupported answer in the draft.
function Test-UnfoundedFail($stem, [string]$auditText, [string]$draftText) {
    $fa = Join-Path $OutAbs "$stem-chk-audit.json"; $fd = Join-Path $OutAbs "$stem-chk-draft.md"
    [IO.File]::WriteAllText($fa, $auditText, [Text.Encoding]::UTF8)
    [IO.File]::WriteAllText($fd, $draftText, [Text.Encoding]::UTF8)
    $pr = & { $ErrorActionPreference = "Continue"; & python (Join-Path $Dir "qc.py") --audit-problems $fa 2>&1 } | Out-String
    $qj = & { $ErrorActionPreference = "Continue"; & python (Join-Path $Dir "qc.py") --check-draft $stem $fd 2>&1 } | Out-String
    Remove-Item $fa, $fd -ErrorAction SilentlyContinue
    return ($pr -match "problems=0\b") -and ($qj -match "unsupported=0\b")
}

function Invoke-GapFill($stem, [string]$draftText, [string]$hints = "") {
    $in = Join-Path $OutAbs "$stem-gapfill-in.md"; $outF = Join-Path $OutAbs "$stem-gapfill-out.md"; $ex = Join-Path $OutAbs "$stem-gapfill-passages.md"
    [IO.File]::WriteAllText($in, $draftText, [Text.Encoding]::UTF8)
    # QC first: answers with almost no support in the material become gaps, so they get the same
    # second look (re-answered from the passages that best match their question)
    $qm = & { $ErrorActionPreference = "Continue"; & python (Join-Path $Dir "qc.py") --mark-gaps $stem $in $in 2>&1 } | Out-String
    if ($qm -match "second look: [1-9]") { Write-RunLog ("  QC: " + $qm.Trim()) }
    # stderr from a native command is a terminating error under "Stop" in PowerShell 5.1
    $msg = & { $ErrorActionPreference = "Continue"; & python (Join-Path $Dir "fill_gaps.py") $stem $in $outF $ex $(if ($hints) { $hints }) 2>&1 } | Out-String
    Write-RunLog ("  " + $msg.Trim())
    $res = @{ draft = $draftText; extra = "" }
    if ((Test-Path $outF) -and (Get-Item $outF).Length -gt 0) { $res.draft = To-Ascii (Read-T $outF) }
    if (Test-Path $ex) { $res.extra = Read-T $ex }
    Remove-Item $in, $outF, $ex -ErrorAction SilentlyContinue
    return $res
}

function Process-OneGuide {
    param(
        $g, $writerSys, $auditorSys, $samples, $sourceFolder, $Dir, $OutAbs, $MAXTOKENS, $base, $key, $logDir, $runStamp
    )
    $nn = ""
    $stem = $g.BaseName
    $guideTag = $stem

    # find matching source by same basename; fall back to source.md
    # No fallback to root source.md: answering one module's questions from another
    # module's material is exactly the failure this pipeline must never produce.
    $srcPath = Join-Path $sourceFolder "$stem.md"
    $source = Read-T $srcPath
    # Big modules (textbook chapters linked from the pages): keep lesson pages whole and add the
    # textbook passages most relevant to this guide's questions, so the model sees what matters.
    $maxSrc = 20000
    if ($source.Length -gt $maxSrc) {
        $env:PYTHONIOENCODING = "utf-8"
        $selF = Join-Path $OutAbs "$stem-selected.md"
        & { $ErrorActionPreference = "Continue"; & python (Join-Path $Dir "select_source.py") $stem --max $maxSrc --out $selF 2>$null } | Out-Null
        $sel = if (Test-Path $selF) { Read-T $selF } else { "" }
        Remove-Item $selF -ErrorAction SilentlyContinue
        if ($sel.Trim().Length -gt 1000) { Write-RunLog "  source $($source.Length) chars -> $($sel.Length) most relevant chars"; $source = $sel }
    }
    $srcName = if (Test-Path -LiteralPath $srcPath) { Split-Path -Leaf $srcPath } else { "(none)" }

    $result = [pscustomobject]@{
        N       = $nn
        Guide   = $g.Name
        Source  = $srcName
        Verdict = "ERROR"
        Chars   = 0
    }

    Write-RunLog ""
    Write-RunLog "=== $($g.Name)  [source: $srcName] ==="

    $guideText = Read-T $g.FullName
    # Never answered: tests, quizzes, exams, DBQ/HIPP, essay and thesis prompts (guard.py). Those parts
    # are removed before the writer sees the guide, so they stay blank in the filled copy.
    $guardErr = Join-Path $OutAbs "$stem-guard.txt"
    $guardF = Join-Path $OutAbs "$stem-guarded.md"
    & { $ErrorActionPreference = "Continue"; & python (Join-Path $Dir "guard.py") strip $g.FullName --out $guardF --skipped $guardErr 2>$null } | Out-Null
    $guarded = if (Test-Path $guardF) { Read-T $guardF } else { "" }
    Remove-Item $guardF -ErrorAction SilentlyContinue
    if (-not $guarded.Trim()) { throw "guard.py failed for $stem - not writing anything" }
    $guideText = $guarded
    if ((Test-Path $guardErr) -and (Get-Item $guardErr).Length -gt 0) { Get-Content $guardErr | ForEach-Object { Write-RunLog "  $_" } }
    Remove-Item $guardErr -ErrorAction SilentlyContinue
    $verdict = "ERROR"
    $draft = ""
    $truncated = $false
    $draftPath = Join-Path $OutAbs "$stem-draft.md"
    $auditPath = Join-Path $OutAbs "$stem-audit.json"
    $statusPath = Join-Path $OutAbs "$stem-status.json"
    $histDir = Join-Path $OutAbs "history"
    if (-not (Test-Path -LiteralPath $histDir)) { New-Item -ItemType Directory -Path $histDir -Force | Out-Null }
    $prevVerdict = ""
    $prevGrade = 0.0; $prevStamp = ""; $prevStatusRaw = ""
    $targeted = $false; $auditNote = ""
    if (Test-Path -LiteralPath $statusPath) {
        try {
            $prevStatusRaw = Get-Content -LiteralPath $statusPath -Raw
            $ps0 = $prevStatusRaw | ConvertFrom-Json
            $prevVerdict = [string]$ps0.verdict; $prevStamp = [string]$ps0.run_stamp
            if ($ps0.grade) { $prevGrade = [double]$ps0.grade }
        } catch {}
    }
    $committed = $false
    try {
        if ($source.Trim().Length -lt 200) {
            $verdict = "NO_SOURCE"
            throw "sources\$stem.md is missing or nearly empty - pull the Canvas module first (no fallback to another module's source)"
        }
        # Leak guard: drop any voice sample whose question is in THIS guide, otherwise the
        # writer copies the student's old answer instead of answering from the source.
        $normQ = { param($t) (($t -replace "[^A-Za-z0-9 ]", " ") -replace "\s+", " ").Trim().ToLower() }
        $guideQs = @{}
        foreach ($l in ($guideText -split "`n")) { if ($l.Trim().EndsWith("?")) { $guideQs[(& $normQ $l)] = $true } }
        $kept = @(); $dropped = 0
        foreach ($l in ($samples -split "`n")) {
            $m = [regex]::Match($l, "^\s*Q:\s*(.*?)\s+A:")
            $q2 = if ($m.Success) { $m.Groups[1].Value } else { ($l -replace "^\s*Q:\s*", "") }
            if ($guideQs.ContainsKey((& $normQ $q2))) { $dropped++ } else { $kept += $l }
        }
        if ($dropped -and -not $styleRules.Trim()) { Write-RunLog "  leak guard: withheld $dropped voice sample(s) that answer this guide's questions" }
        $samplesForGuide = $kept -join "`n"
        $styleBlock = if ($styleRules.Trim()) { $styleRules } else { "STYLE SAMPLES (match the writing style of the answers only - never use their facts):`n`n$samplesForGuide" }
        $writerUser = "$styleBlock`n`nSOURCE:`n`n$source`n`nGUIDE SECTION:`n`n$guideText"
        $est = [int](($writerSys.Length + $writerUser.Length) / 4)
        if ($est -gt 6500) { Write-RunLog "  WARN: writer prompt ~$est tokens (Groq TPM=8000) - trim source or split guide" }

        # --- writer, with truncation guard ---
        $tok = $MAXTOKENS
        $resp = Chat "zdr-writer" $writerSys $writerUser $tok $guideTag
        if ([string]$resp.choices[0].finish_reason -eq "length" -or -not [string]$resp.choices[0].message.content) {
            $tok = $MAX_RETRY_TOKENS
            Write-RunLog "  writer output truncated - retrying with max $tok tokens"
            $resp = Chat "zdr-writer" $writerSys $writerUser $tok $guideTag
        }
        $draft = To-Ascii (Strip-F ($resp.choices[0].message.content))
        if ([string]$resp.choices[0].finish_reason -eq "length" -or -not $draft) {
            $truncated = $true
            $verdict = "TRUNCATED"
            $bad = Join-Path $histDir "$stem-$runStamp-draft.TRUNCATED.md"
            [IO.File]::WriteAllText($bad, $draft, [Text.Encoding]::UTF8)
            throw "writer still truncated at $tok tokens - kept previous draft; partial saved to $bad"
        }
        Write-RunLog "  writer draft ($($draft.Length) chars)"
        [IO.File]::WriteAllText((Join-Path $histDir "$stem-$runStamp-draft.md"), $draft, [Text.Encoding]::UTF8)
        if ($draft) {
            $gf = Invoke-GapFill $stem $draft
            $draft = $gf.draft
            if ($gf.extra.Trim()) {
                $source = $source + "`n`n## More passages (second look at unanswered questions)`n`n" + $gf.extra
                $writerUser = "$styleBlock`n`nSOURCE:`n`n$source`n`nGUIDE SECTION:`n`n$guideText"
            }
        }

        # --- auditor ---
        $auditorUser = "SOURCE:`n`n$source`n`nORIGINAL_GUIDE:`n`n$guideText`n`nDRAFT:`n`n$draft"
        $ar = Chat "zdr-auditor" $auditorSys $auditorUser $AUDITOR_MAXTOKENS $guideTag
        $audit = Clean-Audit $stem (To-Ascii (Strip-F ($ar.choices[0].message.content)))
        try { $verdict = [string]($audit | ConvertFrom-Json).verdict } catch { $verdict = "UNPARSEABLE" }

        # A FAIL counts only if it names a real problem (qc.py --audit-problems reads the lists, or the
        # notes when the lists are empty, minus what the auditor itself called supported). A FAIL that
        # names none, on a draft QC finds no unsupported answer in, is audited once more; if that again
        # names no problem, the draft counts as PASS and the reason is logged and kept in the status.
        if ($verdict -eq "FAIL" -and (Test-UnfoundedFail $stem $audit $draft)) {
            Write-RunLog "  audit FAIL names no problem and QC finds no unsupported answers - auditing once more"
            $ar = Chat "zdr-auditor" $auditorSys $auditorUser $AUDITOR_MAXTOKENS $guideTag
            $audit = Clean-Audit $stem (To-Ascii (Strip-F ($ar.choices[0].message.content)))
            try { $verdict = [string]($audit | ConvertFrom-Json).verdict } catch { $verdict = "UNPARSEABLE" }
            Write-RunLog "  second audit: $verdict"
            if ($verdict -eq "FAIL" -and (Test-UnfoundedFail $stem $audit $draft)) {
                $verdict = "PASS"; $auditNote = "auditor said FAIL twice without naming a problem; QC found no unsupported answer"
                Write-RunLog "  second FAIL also names no problem - counted as PASS ($auditNote)"
            }
        }

        # Targeted fix first: only the answers the auditor named are rewritten from their passages
        # (evidence-checked, old answer kept if no backed fix), the rest of the draft stays. A full
        # writer retry only runs when no flagged answer could be matched to a question.
        if ($verdict -eq "FAIL") {
            $ta = Join-Path $OutAbs "$stem-fix-audit.json"; $ti = Join-Path $OutAbs "$stem-fix-in.md"; $th = Join-Path $OutAbs "$stem-fix-hints.json"
            [IO.File]::WriteAllText($ta, $audit, [Text.Encoding]::UTF8)
            [IO.File]::WriteAllText($ti, $draft, [Text.Encoding]::UTF8)
            $mk = & { $ErrorActionPreference = "Continue"; & python (Join-Path $Dir "qc.py") --mark-audit $stem $ta $ti $ti $th 2>&1 } | Out-String
            Write-RunLog ("  " + $mk.Trim())
            if ($mk -match "targeted fix: [1-9]") {
                $marked = Read-T $ti
                $gfx = Invoke-GapFill $stem $marked $th
                if ($gfx.draft -and $gfx.draft -ne $marked) {
                    if ($gfx.extra.Trim()) { $source = $source + "`n`n" + $gfx.extra }
                    $draft = $gfx.draft
                    $ar = Chat "zdr-auditor" $auditorSys "SOURCE:`n`n$source`n`nORIGINAL_GUIDE:`n`n$guideText`n`nDRAFT:`n`n$draft" $AUDITOR_MAXTOKENS $guideTag
                    $audit = Clean-Audit $stem (To-Ascii (Strip-F ($ar.choices[0].message.content)))
                    try { $verdict = [string]($audit | ConvertFrom-Json).verdict } catch { $verdict = "UNPARSEABLE" }
                    Write-RunLog "  audit after the targeted fix: $verdict"
                    if ($verdict -eq "FAIL" -and (Test-UnfoundedFail $stem $audit $draft)) {
                        $verdict = "PASS"; $auditNote = "after the targeted fix the auditor said FAIL without naming a problem; QC found no unsupported answer"
                        Write-RunLog "  that FAIL names no problem - counted as PASS"
                    }
                    $targeted = $true
                }
            }
            Remove-Item $ta, $ti, $th -ErrorAction SilentlyContinue
        }

        if ($verdict -eq "FAIL" -and -not $targeted) {
            Write-RunLog "  audit FAIL - retrying writer once..."
            $fb = ""
            try {
                $aj = $audit | ConvertFrom-Json
                $fb = (@($aj.unsupported_claims) + @($aj.missing_questions) + @($aj.wording_changes) + @($aj.ai_phrasing_flags) | Where-Object { $_ }) -join "; "
                # some auditor replies leave the lists empty and put the problems in "notes" only
                if (-not $fb -and $aj.notes) { $fb = [string]$aj.notes }
            } catch {}
            $writerUser2 = $writerUser + "`n`nThe previous draft failed audit. Fix these issues and nothing else:`n$fb`n`nOutput the COMPLETE guide again: every heading, question, chart row and answer, not only the parts you changed. Never write '...' in place of an answer."
            $resp2 = Chat "zdr-writer" $writerSys $writerUser2 $tok $guideTag
            $draft2 = To-Ascii (Strip-F ($resp2.choices[0].message.content))
            # a retry that came back partial (only the fixed part, or "..." cells) never replaces a full draft
            $hd = { param($t) @(([string]$t -split "`n") | Where-Object { $_ -match "^##? " }).Count }
            $partial = $draft2 -and ((& $hd $draft2) -lt (& $hd $draft) -or $draft2.Length -lt 0.6 * $draft.Length -or $draft2 -match "\|\s*\.\.\.\s*\|")
            if ($partial) { Write-RunLog "  retry draft is incomplete ($($draft2.Length) chars vs $($draft.Length)) - keeping the first draft" }
            if ([string]$resp2.choices[0].finish_reason -ne "length" -and $draft2 -and -not $partial) {
                if ($draft2) {
                    $gf2 = Invoke-GapFill $stem $draft2
                    $draft2 = $gf2.draft
                    if ($gf2.extra.Trim()) { $source = $source + "`n`n" + $gf2.extra }
                }
                $ar2 = Chat "zdr-auditor" $auditorSys "SOURCE:`n`n$source`n`nORIGINAL_GUIDE:`n`n$guideText`n`nDRAFT:`n`n$draft2" $AUDITOR_MAXTOKENS $guideTag
                $audit2 = Clean-Audit $stem (To-Ascii (Strip-F ($ar2.choices[0].message.content)))
                try { $verdict = [string]($audit2 | ConvertFrom-Json).verdict } catch { $verdict = "UNPARSEABLE" }
                $draft = $draft2; $audit = $audit2
            } else {
                Write-RunLog "  retry draft truncated - keeping first draft + FAIL audit"
            }
        }

        # Archive every complete run; only replace the live outputs if this run is
        # PASS or there was no previous PASS to protect.
        [IO.File]::WriteAllText((Join-Path $histDir "$stem-$runStamp-draft.md"), $draft, [Text.Encoding]::UTF8)
        [IO.File]::WriteAllText((Join-Path $histDir "$stem-$runStamp-audit.json"), $audit, [Text.Encoding]::UTF8)
        if ($verdict -eq "PASS" -or $prevVerdict -ne "PASS") {
            [IO.File]::WriteAllText($draftPath, $draft, [Text.Encoding]::UTF8)
            [IO.File]::WriteAllText($auditPath, $audit, [Text.Encoding]::UTF8)
            $committed = $true
            Write-RunLog "  wrote $stem-draft.md + $stem-audit.json"
        } else {
            Write-RunLog "  new verdict $verdict - kept previous PASS outputs; this run is in out\history"
        }
    } catch {
        Write-RunLog "  ERROR: $($_.Exception.Message)"
    }

    $notCovered = 0
    if ($draft) { $notCovered = ([regex]::Matches($draft, 'Not covered in the materials')).Count }
    $status = [ordered]@{
        guide = $g.Name; source = $srcName; verdict = $verdict; chars = $draft.Length
        not_covered = $notCovered; truncated = $truncated; run_stamp = $runStamp
        finished_at = (Get-Date).ToString("s"); committed = $committed
    }
    if ($auditNote) { $status.audit_note = $auditNote }
    if ($committed -or $prevVerdict -eq "") {
        [IO.File]::WriteAllText($statusPath, ($status | ConvertTo-Json), [Text.Encoding]::UTF8)
    }
    # Grade this run (structure, audit, voice match, AI phrasing, sample copying)
    try {
        $py = (Get-Command python -ErrorAction SilentlyContinue).Source
        if ($py -and $draft) {
            $env:PYTHONIOENCODING = "utf-8"
            $gout = & { $ErrorActionPreference = "Continue"; & $py (Join-Path $Dir "grade.py") --latest $stem 2>&1 } | Out-String
            $gj = Join-Path $OutAbs "$stem-grade.json"
            if (Test-Path -LiteralPath $gj) {
                $status.grade = [double]((Get-Content -LiteralPath $gj -Raw | ConvertFrom-Json).score)
                Write-RunLog "  grade: $($status.grade) / 100"
                if ($committed) { [IO.File]::WriteAllText($statusPath, ($status | ConvertTo-Json), [Text.Encoding]::UTF8) }
                Copy-Item -LiteralPath $gj -Destination (Join-Path $histDir "$stem-$runStamp-grade.json") -Force
            }
        }
    } catch { Write-RunLog "  grade failed: $($_.Exception.Message)" }
    # A non-passing run that graded lower than the previous non-passing run: put the previous back
    # (this run stays in out\history), so a retry never leaves a worse filled copy.
    if ($committed -and $verdict -ne "PASS" -and $prevVerdict -ne "PASS" -and $prevGrade -gt 0 -and $prevStamp -and
        $status.grade -ne $null -and [double]$status.grade -lt $prevGrade) {
        $pd = Join-Path $histDir "$stem-$prevStamp-draft.md"; $pa = Join-Path $histDir "$stem-$prevStamp-audit.json"
        if ((Test-Path $pd) -and (Test-Path $pa)) {
            Copy-Item $pd $draftPath -Force; Copy-Item $pa $auditPath -Force
            [IO.File]::WriteAllText($statusPath, $prevStatusRaw, [Text.Encoding]::UTF8)
            Write-RunLog "  grade $($status.grade) is below the previous run's $prevGrade - kept the previous draft"
            [void](& { $ErrorActionPreference = "Continue"; & $py (Join-Path $Dir "grade.py") $stem 2>&1 } | Out-String)
            $verdict = $prevVerdict
        }
    }
    # QC: is every answer backed by the module's own material? (qc.py, no AI model; out/<stem>-qc.json)
    if ($committed) {
        $qcOut = & { $ErrorActionPreference = "Continue"; & python (Join-Path $Dir "qc.py") $stem 2>&1 } | Out-String
        $qcLine = @($qcOut -split "`n" | Where-Object { $_ -match "QC " }) | Select-Object -First 1
        if ($qcLine) { Write-RunLog ("  " + $qcLine.Trim()) }
    }
    Add-Content -Path (Join-Path $histDir "runs.jsonl") -Value ($status | ConvertTo-Json -Compress)

    $result.Verdict = $verdict
    $result.Chars = if ($draft) { $draft.Length } else { 0 }
    Write-RunLog "  verdict: $verdict"
    return $result
}

$summary = @()
$n = 0
foreach ($g in $guides) {
    $n++
    $nn = "{0:D2}" -f $n
    $r = Process-OneGuide -g $g -writerSys $writerSys -auditorSys $auditorSys -samples $samples -sourceFolder $sourceFolder -Dir $Dir -OutAbs $OutAbs -MAXTOKENS $MAXTOKENS -base $base -key $key -logDir $logDir -runStamp $runStamp
    $r.N = $nn
    $summary += $r
}

Write-RunLog ""
Write-RunLog "=== SUMMARY ==="
$summary | Format-Table -AutoSize | Out-String | ForEach-Object { Write-RunLog $_ }

$pass = @($summary | Where-Object { $_.Verdict -eq "PASS" }).Count
Write-RunLog "  $pass / $($summary.Count) PASS"
Write-RunLog ""
Write-RunLog "Outputs in: $OutAbs"
