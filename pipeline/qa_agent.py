"""
Stage 6 — QA Agent.
Claude Code generates a Playwright script; we run it against the live URL.
"""
import json
import os
import re
import subprocess
import textwrap
from dataclasses import dataclass, field
from datetime import datetime, timezone

from loguru import logger

from pipeline.claude_cli import ask, ask_with_tools


@dataclass
class QAResult:
    overall: str = "FAIL"
    results: list = field(default_factory=list)
    console_errors: list = field(default_factory=list)
    screenshots: list = field(default_factory=list)
    bug_report: str = ""
    passed: bool = False
    error: str = ""


_PLAN_PROMPT = textwrap.dedent("""
    You are a QA engineer. Write a Playwright (Python sync API) test script.

    RULES:
    1. Use `from playwright.sync_api import sync_playwright`.
    2. Run headlessly.
    3. For each acceptance criterion, perform the action and assert the outcome.
    4. Take a screenshot per test named `screenshot-NN-description.png` in SCREENSHOTS_DIR.
    5. Collect console errors via `page.on("console", ...)`.
    6. Write a JSON summary to `qa_results.json` in the working directory:
       {"results": [{"criterion": "...", "result": "PASS|FAIL", "notes": "..."}],
        "console_errors": ["..."]}
    7. Wrap each test in try/except — the script must never crash unhandled.
    8. Return ONLY the Python script, no prose, no markdown fences.
""").strip()


def run_qa(url, requirements, acceptance_criteria, story_key, output_dir) -> QAResult:
    screenshots_dir = os.path.abspath(os.path.join(output_dir, "screenshots"))
    os.makedirs(screenshots_dir, exist_ok=True)

    logger.info("[QA] Running live QA against deployed site…")
    criteria_text = "\n".join(f"- {c}" for c in acceptance_criteria) or requirements[:1000]
    try:
        script_text = ask(
            f"{_PLAN_PROMPT}\n\n"
            f"URL: {url}\n\n"
            f"Acceptance criteria:\n{criteria_text}\n\n"
            f"SCREENSHOTS_DIR = {repr(screenshots_dir)}\n\n"
            "Write the complete Python Playwright script."
        )
    except RuntimeError as exc:
        return QAResult(error=str(exc))

    # Strip markdown fences if Claude wrapped the script
    script_text = re.sub(r"^```(?:python)?\s*", "", script_text.strip())
    script_text = re.sub(r"\s*```$", "", script_text.strip())

    script_path = os.path.abspath(os.path.join(output_dir, "qa_script.py"))
    with open(script_path, "w") as f:
        f.write(script_text)
    logger.info(f"[QA] Script written → {script_path}")

    # ── Run the script ─────────────────────────────────────────────────────────
    proc = subprocess.run(
        ["python3", script_path],
        cwd=os.path.abspath(output_dir),
        capture_output=True, text=True, timeout=180,
    )
    logger.info(f"[QA] Script exit code: {proc.returncode}")
    if proc.stdout:
        logger.info(f"[QA] stdout:\n{proc.stdout[:2000]}")
    if proc.stderr:
        logger.warning(f"[QA] stderr:\n{proc.stderr[:1000]}")

    # ── Parse results ──────────────────────────────────────────────────────────
    results_path = os.path.join(output_dir, "qa_results.json")
    qa_data: dict = {}
    if os.path.exists(results_path):
        try:
            with open(results_path) as f:
                qa_data = json.load(f)
        except json.JSONDecodeError:
            logger.warning("[QA] Could not parse qa_results.json")

    if not qa_data:
        qa_data = {
            "results": [{"criterion": c, "result": "FAIL", "notes": "Script did not complete"}
                        for c in acceptance_criteria],
            "console_errors": [],
        }

    results     = qa_data.get("results", [])
    cons_errors = qa_data.get("console_errors", [])
    screenshots = sorted([
        os.path.join(screenshots_dir, f)
        for f in os.listdir(screenshots_dir) if f.endswith(".png")
    ])

    passed_count = sum(1 for r in results if r.get("result") == "PASS")
    total        = max(len(results), 1)
    overall      = "PASS" if passed_count == total else ("PARTIAL" if passed_count > 0 else "FAIL")
    passed       = overall == "PASS"

    # ── Build bug-report.md ────────────────────────────────────────────────────
    now  = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    rows = "\n".join(
        f"| {r.get('criterion','?')} | "
        f"{'✅ PASS' if r.get('result')=='PASS' else '❌ FAIL'} | "
        f"{r.get('notes','')} |"
        for r in results
    )
    shot_list  = "\n".join(f"- {os.path.basename(s)}" for s in screenshots) or "- None taken"
    error_list = "\n".join(f"- {e}" for e in cons_errors) or "- None"
    failing    = [r for r in results if r.get("result") != "PASS"]
    summary    = (
        "All acceptance criteria passed. The app is ready for production."
        if not failing else
        f"{len(failing)} of {total} criteria failed:\n" +
        "\n".join(f"  • {r.get('criterion','?')}: {r.get('notes','')}" for r in failing)
    )

    bug_report = (
        f"# QA Report — {story_key}\n"
        f"**Deployment URL:** {url}\n"
        f"**Tested at:** {now}\n"
        f"**Overall status:** {overall}\n\n"
        f"## Test Results\n"
        f"| Acceptance Criterion | Result | Notes |\n"
        f"|----------------------|--------|-------|\n"
        f"{rows}\n\n"
        f"## Console Errors\n{error_list}\n\n"
        f"## Screenshots\n{shot_list}\n\n"
        f"## Summary\n{summary}\n"
    )

    with open(os.path.join(output_dir, "bug-report.md"), "w") as f:
        f.write(bug_report)
    logger.info(f"[QA] Bug report written ({overall})")

    icon = "✅" if passed else ("⚠️" if overall == "PARTIAL" else "❌")
    logger.info(f"[QA] {icon} {overall} — {passed_count}/{total} criteria passed")

    return QAResult(
        overall=overall, results=results, console_errors=cons_errors,
        screenshots=screenshots, bug_report=bug_report, passed=passed,
    )
