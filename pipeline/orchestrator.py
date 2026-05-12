"""
Pipeline Orchestrator — wires all stages together.
Guarantees every story ends in a terminal Jira state no matter what fails.
"""
import os
import traceback
from datetime import datetime

from loguru import logger
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

import config
from pipeline.build_agent  import build_web_app
from pipeline.email_client import send_qa_report
from pipeline.github_client import GitHubClient
from pipeline.jira_client  import JiraClient
from pipeline.qa_agent     import run_qa
from pipeline.test_runner  import run_tests
from pipeline.vercel_client import VercelClient

console = Console()


def _new_build_dir(story_key: str) -> str:
    """Return a new unique build directory: builds/SCRUM-2_1, _2, _3 …"""
    base = os.path.join(config.OUTPUT_BASE_DIR, story_key)
    if not os.path.exists(base):
        return base
    n = 1
    while True:
        candidate = f"{base}_{n}"
        if not os.path.exists(candidate):
            return candidate
        n += 1


def _banner(text: str, style: str = "bold cyan"):
    console.print(Panel(text, style=style, expand=False))


def _stage(n: int, name: str):
    console.rule(f"[bold yellow]Stage {n}: {name}[/bold yellow]")


class Orchestrator:
    def __init__(self):
        self.jira    = JiraClient()
        self.github  = GitHubClient()
        self.vercel  = VercelClient()

    # ── Main entry point ───────────────────────────────────────────────────────

    def run(self, story_key: str, requirements: str, issue: dict):
        start = datetime.utcnow()
        _banner(f"🚀  PIPELINE START — {story_key}", style="bold green")

        output_dir = _new_build_dir(story_key)
        os.makedirs(output_dir, exist_ok=True)

        # Save requirements for reference
        with open(os.path.join(output_dir, "requirements.md"), "w") as f:
            f.write(requirements)

        try:
            self._run_stages(story_key, requirements, issue, output_dir)
        except Exception as exc:
            tb = traceback.format_exc()
            logger.error(f"[{story_key}] Unhandled pipeline error:\n{tb}")
            self.jira.fail_story(story_key, f"Unhandled error: {exc}\n\n{tb[:1000]}")

        elapsed = (datetime.utcnow() - start).total_seconds()
        _banner(f"⏱  Pipeline finished in {elapsed:.0f}s — {story_key}", style="bold blue")

    def _run_stages(self, story_key, requirements, issue, output_dir):

        # ── Stage 2: Build ─────────────────────────────────────────────────────
        _stage(2, "Build")
        build = build_web_app(requirements, story_key, output_dir)
        if not build.success:
            logger.error(f"[{story_key}] Build failed: {build.error}")
            self.jira.fail_story(story_key, f"Build stage failed: {build.error}")
            return

        logger.success(f"[{story_key}] Build OK — {build.framework} app, {len(build.files)} files")
        self._log_build_table(build)

        # ── Stage 3: Tests ─────────────────────────────────────────────────────
        _stage(3, "Unit Tests")
        test_result = run_tests(output_dir, story_key)
        if test_result.passed:
            logger.success(f"[{story_key}] Tests ✅ passed after {test_result.iterations} iteration(s)")
        else:
            # Log the failure but CONTINUE — QA + deploy will reveal the real state
            logger.warning(
                f"[{story_key}] ⚠ Tests did not fully pass after {test_result.iterations} "
                "iteration(s) — continuing to deploy and running live QA anyway"
            )

        # ── Stage 4: GitHub ─────────────────────────────────────────────────────
        _stage(4, "Push to GitHub")
        try:
            gh_info = self.github.push_and_open_pr(
                output_dir, story_key, build.description or story_key
            )
            logger.success(f"[{story_key}] PR: {gh_info['pr_url']}")
        except Exception as exc:
            logger.error(f"[{story_key}] GitHub push failed: {exc}")
            self.jira.fail_story(story_key, f"GitHub stage failed: {exc}")
            return

        # ── Stage 5: Vercel Deploy ─────────────────────────────────────────────
        _stage(5, "Deploy to Vercel")
        try:
            deploy_url = self.vercel.deploy(output_dir, story_key)
            logger.success(f"[{story_key}] Live at: {deploy_url}")
        except Exception as exc:
            logger.error(f"[{story_key}] Vercel deploy failed: {exc}")
            self.jira.fail_story(story_key, f"Vercel deploy failed: {exc}")
            return

        # ── Stage 6: QA ────────────────────────────────────────────────────────
        _stage(6, "QA — Playwright")
        qa_result = run_qa(
            url=deploy_url,
            requirements=requirements,
            acceptance_criteria=build.acceptance_criteria,
            story_key=story_key,
            output_dir=output_dir,
        )

        # ── Stage 7: Email ─────────────────────────────────────────────────────
        _stage(7, "Email Report")
        try:
            send_qa_report(
                story_key=story_key,
                bug_report=qa_result.bug_report,
                screenshots=qa_result.screenshots,
                overall=qa_result.overall,
            )
        except Exception as exc:
            logger.warning(f"[{story_key}] Email failed (non-fatal): {exc}")

        # ── Stage 8: Close Jira loop ───────────────────────────────────────────
        _stage(8, "Close Jira Loop")
        test_summary = (
            f"Unit tests: ✅ passed ({test_result.iterations} iteration(s))"
            if test_result.passed
            else f"Unit tests: ⚠ did not fully pass ({test_result.iterations} iteration(s)) — {test_result.error or 'see test-results.txt'}"
        )

        if qa_result.passed:
            if gh_info.get("pr_number"):
                try:
                    self.github.merge_pr(
                        gh_info["owner"], gh_info["repo"],
                        gh_info["pr_number"], story_key,
                        build.description or story_key,
                    )
                except Exception as exc:
                    logger.warning(f"[{story_key}] PR merge failed (non-fatal): {exc}")

            self.jira.mark_done(
                story_key,
                deploy_url,
                f"All {len(qa_result.results)} QA criteria passed.\n"
                f"{test_summary}\n"
                f"PR: {gh_info['pr_url']}",
            )
            _banner(f"✅  {story_key} → DONE", style="bold green")
        else:
            self.jira.mark_bug_reported(
                story_key,
                f"{test_summary}\n\n{qa_result.bug_report}"
            )
            _banner(f"🐛  {story_key} → BUG REPORTED ({qa_result.overall})", style="bold red")

    # ── Logging helpers ────────────────────────────────────────────────────────

    @staticmethod
    def _log_build_table(build):
        t = Table(title="Generated Files", show_header=True, header_style="bold magenta")
        t.add_column("File", style="cyan")
        t.add_column("Size", justify="right")
        for f in build.files:
            t.add_row(f["path"], f"{len(f['content'])} bytes")
        console.print(t)

        if build.acceptance_criteria:
            console.print("\n[bold]Acceptance Criteria:[/bold]")
            for i, c in enumerate(build.acceptance_criteria, 1):
                console.print(f"  {i}. {c}")
