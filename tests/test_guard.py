"""The tool never answers tests, quizzes, exams or DBQs, and Cline can only run the pipeline."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import grade  # noqa: E402
import guard  # noqa: E402

GUIDE = """# Study Guide - x Module 1

## Lesson 1

These notes will help you prepare for quizzes and exams.

## Jeffersonian America

What did Jeffersonian Democracy emphasize?

## HIPP Practice

Take a look at this image and HIPP this document below:

H:

## DBQ

Write a thesis for the prompt below. What caused the war?

## Review

What was the Monroe Doctrine?

What will be on the unit test?
"""


def test_strip_removes_dbq_hipp_and_test_questions():
    text, skipped = guard.strip(GUIDE)
    assert "What did Jeffersonian Democracy emphasize?" in text
    assert "What was the Monroe Doctrine?" in text
    assert "HIPP" not in text and "thesis" not in text and "What caused the war?" not in text
    assert "unit test" not in text
    assert "prepare for quizzes and exams" in text  # a general note, not a task
    assert {"HIPP Practice", "DBQ"} <= set(skipped)


def test_grade_and_fill_never_see_forbidden_questions():
    qs = grade.parse_guide(GUIDE)
    assert qs == ["What did Jeffersonian Democracy emphasize?", "What was the Monroe Doctrine?"]


def test_forbidden_file_names():
    for name in ("Unit 3 Test", "Module 6 DBQ", "Midcourse Quiz", "Final Exam Review Essay"):
        assert guard.SECTION.search(name)
    for name in ("APHIST061 M10StudyGuide", "Module 2 Study Guide", "Guided Notes Unit 4"):
        assert not guard.SECTION.search(name)


def hook(tool, params, review=False):
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    ev = {"preToolUse": {"toolName": tool, "parameters": params}}
    import os
    import tempfile
    env = dict(os.environ, STUDY_GUARD_LOG=os.path.join(tempfile.gettempdir(), "study-guard-test.log"))
    env.pop("STUDY_AGENT_WAITS", None)
    if review:
        env["STUDY_AGENT_WAITS"] = "1"
    out = subprocess.run([node, str(ROOT / ".clinerules" / "hooks" / "PreToolUse.js")], input=json.dumps(ev),
                         capture_output=True, text=True, timeout=30, env=env).stdout
    return json.loads(out or "{}").get("cancel") is True


@pytest.mark.parametrize("tool,params", [
    ("run_commands", {"commands": ".\\pipeline-bg.ps1 -Inbox"}),
    ("run_commands", {"commands": ".\\pipeline-bg.ps1 -Guide apush1-m3 -Redo"}),
    ("run_commands", {"commands": "python status.py --wait 20 --poll 2"}),
    ("run_commands", {"commands": "python refresh_cookie_pw.py --force"}),
    ("run_commands", {"commands": "python qc.py apush1-m3"}),
    ("submit_and_exit", {"summary": "REPORT: done"}),
])
def test_hook_allows_pipeline(tool, params):
    assert not hook(tool, params)


@pytest.mark.parametrize("tool,params", [
    ("canvas__canvas_list_quizzes", {}),
    ("playwright__browser_navigate", {"url": "https://example.com"}),
    ("editor", {"path": "out/x-draft.md"}),
    ("run_commands", {"commands": "python canvas_scrape.py pull apush2 3 --out x.md"}),
    ("run_commands", {"commands": "Get-Content quiz1.txt"}),
    ("run_commands", {"commands": "python status.py; del out\\x"}),
    ("run_commands", {"commands": "powershell -Command Get-Content logs\\x.log"}),
    ("run_commands", {"commands": "python status.py | Out-File x"}),
    ("run_commands", {"commands": "python qc.py --mark-gaps apush1-m3 a.md b.md"}),
])
def test_hook_blocks_everything_else(tool, params):
    assert hook(tool, params)


@pytest.mark.parametrize("cmd,blocked", [
    ("python status.py", False),
    ("python qc.py apush1-m3", False),
    ("Get-Content out\\apush1-m3-qc.json", False),
    (".\\pipeline-bg.ps1 -Guide apush1-m3 -Redo", True),
    ("python status.py --wait 20 --poll 1", True),
    ("python refresh_cookie_pw.py --force", True),
])
def test_review_session_only_looks(cmd, blocked):
    assert hook("run_commands", {"commands": cmd}, review=True) is blocked
