"""
Wrapper around the local Claude Code binary.
No API key required — uses the same auth as the running Claude Code session.
"""
import json
import subprocess

from loguru import logger

CLAUDE_BIN = (
    "/home/ct-20032/.vscode/extensions/"
    "anthropic.claude-code-2.1.138-linux-x64/resources/native-binary/claude"
)

# Hard ceiling — we never give up before this
def ask(prompt: str, timeout: int = 120) -> str:
    """One-shot prompt with no tools — pure text response."""
    return _run(
        [CLAUDE_BIN, "-p", "--output-format", "json", "--tools", ""],
        prompt=prompt,
        timeout=timeout,
    )


def ask_with_tools(prompt: str, tools: str = "Write,Read,Bash",
                   timeout: int = None) -> str:
    """
    One-shot prompt where Claude can use file/shell tools.
    timeout=None means wait forever — the pipeline never interrupts Claude mid-task.
    """
    cmd = [
        CLAUDE_BIN, "-p",
        "--output-format", "json",
        "--allowedTools", tools,
        "--dangerously-skip-permissions",
    ]
    return _run(cmd, prompt=prompt, timeout=timeout)


def ask_with_recovery(prompt: str, tools: str = "Write,Read,Bash",
                      timeout: int = None, recovery_timeout: int = 90) -> str:
    """
    Like ask_with_tools, but on failure re-prompts Claude with the error so it
    can diagnose what was blocked and fix its own approach.
    """
    try:
        return ask_with_tools(prompt, tools=tools, timeout=timeout)
    except RuntimeError as exc:
        blocked_msg = str(exc)
        logger.warning(f"[CLAUDE] Blocked — {blocked_msg[:120]} — sending recovery prompt")
        recovery = (
            f"Your previous attempt was blocked with this error:\n\n{blocked_msg}\n\n"
            f"Diagnose the problem, fix your approach, and complete the original task:\n\n{prompt}"
        )
        return ask_with_tools(recovery, tools=tools, timeout=recovery_timeout)


def _run(cmd: list, prompt: str, timeout) -> str:
    """Run claude CLI and return result text. Raises RuntimeError on any failure."""
    label = "no timeout" if timeout is None else f"timeout={timeout}s"
    logger.debug(f"[CLAUDE] Starting ({label}): {' '.join(cmd[1:3])}")

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    try:
        stdout, stderr = proc.communicate(input=prompt, timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise RuntimeError(
            f"Claude CLI timed out after {timeout}s"
        )

    if proc.returncode != 0:
        raise RuntimeError(
            f"Claude CLI exited {proc.returncode}: {(stderr or stdout)[:600]}"
        )

    try:
        data = json.loads(stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Claude CLI non-JSON output: {stdout[:300]}") from exc

    if data.get("is_error"):
        raise RuntimeError(f"Claude error: {data.get('result', '?')}")

    result = data.get("result", "")
    cost   = data.get("total_cost_usd", 0)
    logger.debug(f"[CLAUDE] Done — {len(result)} chars  cost=${cost:.4f}")
    return result
