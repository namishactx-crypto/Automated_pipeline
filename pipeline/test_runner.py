"""
Stage 3 — Test Runner.
Claude writes tests, we run Jest, Claude fixes failures.
Never stops the pipeline — keeps retrying until tests pass or MAX_RETRIES exhausted.
"""
import json
import os
import subprocess
import textwrap
import time
from dataclasses import dataclass

from loguru import logger

import config
from pipeline.claude_cli import ask_with_tools, ask, ask_with_recovery

MAX_WRITE_ATTEMPTS = 3    # attempts to get Claude to write app.test.js
MAX_FIX_ITERATIONS = 3    # Jest fix-loop iterations


@dataclass
class TestResult:
    passed: bool = False
    output: str = ""
    iterations: int = 0
    error: str = ""


# ── Jest helpers ───────────────────────────────────────────────────────────────

def _run_jest(output_dir: str) -> tuple:
    if not os.path.isdir(os.path.join(output_dir, "node_modules")):
        logger.info("[TEST] Installing jest@26…")
        proc = subprocess.run(
            ["npm", "install", "--save-dev", "jest@26", "jest-environment-jsdom@26"],
            cwd=output_dir, capture_output=True, text=True, timeout=180,
        )
        if proc.returncode != 0:
            return False, f"npm install failed:\n{proc.stderr}"

    pkg_path = os.path.join(output_dir, "package.json")
    pkg = {}
    if os.path.exists(pkg_path):
        with open(pkg_path) as f:
            pkg = json.load(f)
    pkg.setdefault("scripts", {})["test"] = "jest --testEnvironment jsdom --forceExit"
    pkg.setdefault("jest", {})["testEnvironment"] = "jsdom"
    with open(pkg_path, "w") as f:
        json.dump(pkg, f, indent=2)

    proc = subprocess.run(
        ["npx", "jest", "--testEnvironment", "jsdom", "--forceExit", "--no-coverage"],
        cwd=output_dir, capture_output=True, text=True, timeout=120,
    )
    combined = proc.stdout + "\n" + proc.stderr
    logger.info(f"[TEST] Jest exit code: {proc.returncode}")
    return proc.returncode == 0, combined


def _read_sources(output_dir: str) -> str:
    skip = {"app.test.js", "jest.config.js", "test-results.txt", "claude_raw.txt"}
    parts = []
    for fname in sorted(os.listdir(output_dir)):
        if fname in skip:
            continue
        if fname.endswith((".html", ".css", ".js", ".json")):
            path = os.path.join(output_dir, fname)
            if os.path.isfile(path):
                with open(path, encoding="utf-8", errors="ignore") as f:
                    parts.append(f"=== {fname} ===\n{f.read()}")
    return "\n\n".join(parts)


# ── Stage entry point ──────────────────────────────────────────────────────────

def run_tests(output_dir: str, story_key: str) -> TestResult:
    """
    Write tests → run Jest → fix on failure.
    Retries writing if Claude doesn't produce the file.
    Retries fixing up to MAX_FIX_ITERATIONS times.
    Returns TestResult — caller decides whether to stop or continue.
    """

    logger.info("[TEST] Writing and running unit tests…")

    # ── Step 1: Write test file (retry until Claude actually creates it) ───────
    test_path = os.path.join(output_dir, "app.test.js")

    for write_attempt in range(1, MAX_WRITE_ATTEMPTS + 1):
        source = _read_sources(output_dir)

        write_prompt = textwrap.dedent(f"""
            You are a senior JavaScript testing engineer.
            Write Jest unit tests for this web app.

            SOURCE FILES:
            {source}

            MANDATORY — you MUST write BOTH of these files:

            1. {output_dir}/app.test.js
               - At least 5 meaningful tests
               - Use require() (CommonJS, no ES imports)
               - Test pure functions only (not DOM)

            2. If app.js does NOT already have `module.exports`, also update:
               {output_dir}/app.js
               — append `module.exports = {{ fn1, fn2, ... }}` at the very end

            Do NOT return any text — just write the files using your Write tool.
        """).strip()

        try:
            ask_with_recovery(write_prompt, tools="Write,Read",
                              timeout=180, recovery_timeout=120)
        except RuntimeError as exc:
            logger.warning(f"[TEST] Write attempt {write_attempt} blocked: {exc}")
            time.sleep(3)
            continue

        if os.path.exists(test_path):
            break

        time.sleep(3)
    else:
        # All write attempts failed — record but don't crash the pipeline
        err = f"Claude failed to write app.test.js after {MAX_WRITE_ATTEMPTS} attempts"
        logger.error(f"[TEST] {err}")
        return TestResult(passed=False, error=err, iterations=0)

    # ── Step 2: Run → fix loop ────────────────────────────────────────────────
    for iteration in range(1, MAX_FIX_ITERATIONS + 1):
        logger.info(f"[TEST] Jest run #{iteration}/{MAX_FIX_ITERATIONS}…")
        passed, output = _run_jest(output_dir)

        with open(os.path.join(output_dir, "test-results.txt"), "w") as f:
            f.write(f"Iteration {iteration}\n{'='*60}\n{output}\n")

        if passed:
            logger.success(f"[TEST] ✅ All tests passed on iteration {iteration}")
            return TestResult(passed=True, output=output, iterations=iteration)

        if iteration == MAX_FIX_ITERATIONS:
            logger.error(f"[TEST] Exhausted {MAX_FIX_ITERATIONS} fix attempts — moving on")
            return TestResult(passed=False, output=output, iterations=iteration,
                              error=f"Tests still failing after {MAX_FIX_ITERATIONS} attempts")

        # Ask Claude to fix the source code
        current_source = _read_sources(output_dir)
        test_content = open(test_path).read() if os.path.exists(test_path) else ""

        fix_prompt = textwrap.dedent(f"""
            Jest tests are failing. Fix the SOURCE CODE so ALL tests pass.
            Do NOT change test assertions — only fix the implementation.

            FAILED OUTPUT (last 2000 chars):
            {output[-2000:]}

            CURRENT SOURCE:
            {current_source}

            TEST FILE (assertions must stay unchanged):
            {test_content}

            Fix app.js (and any other file that needs it) and write them to disk now.
        """).strip()

        try:
            ask_with_recovery(fix_prompt, tools="Write,Read",
                              timeout=120, recovery_timeout=90)
        except RuntimeError as exc:
            logger.warning(f"[TEST] Fix iteration {iteration} blocked: {exc}")

    return TestResult(passed=False, iterations=MAX_FIX_ITERATIONS,
                      error="All fix iterations exhausted")
