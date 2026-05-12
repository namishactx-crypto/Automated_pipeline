"""
Stage 2 — Build Agent.
Ask Claude for file contents as plain text output (no tools, no agent overhead).
Parse the response and write files ourselves — fast and reliable.
"""
import json
import os
import re
import time
from dataclasses import dataclass, field

from loguru import logger

from pipeline.claude_cli import ask, ask_with_recovery

REQUIRED_FILES = {"index.html", "app.js", "style.css", "package.json"}
MAX_BUILD_ATTEMPTS = 3


@dataclass
class BuildResult:
    framework: str = "vanilla"
    description: str = ""
    acceptance_criteria: list = field(default_factory=list)
    files: list = field(default_factory=list)
    output_dir: str = ""
    success: bool = False
    error: str = ""


# ── File parsing ───────────────────────────────────────────────────────────────

def _parse_files(text: str) -> dict:
    """
    Extract files from Claude's response.
    Expected format:
        <<<FILE:index.html>>>
        ...content...
        <<<END>>>
    Returns {filename: content}
    """
    pattern = re.compile(
        r'<<<FILE:([^>]+)>>>\n(.*?)<<<END>>>',
        re.DOTALL
    )
    files = {}
    for match in pattern.finditer(text):
        filename = match.group(1).strip()
        content  = match.group(2)
        # Remove exactly one leading newline if present
        if content.startswith("\n"):
            content = content[1:]
        files[filename] = content
    return files


# ── Build ──────────────────────────────────────────────────────────────────────

def build_web_app(requirements: str, story_key: str, output_dir: str) -> BuildResult:
    os.makedirs(output_dir, exist_ok=True)
    logger.info(f"[BUILD] Building app for {story_key}…")

    for attempt in range(1, MAX_BUILD_ATTEMPTS + 1):
        # Clear partial files from a previous attempt
        for f in os.listdir(output_dir):
            if f != "requirements.md":
                p = os.path.join(output_dir, f)
                if os.path.isfile(p):
                    os.remove(p)

        result = _run_build(requirements, story_key, output_dir)
        if result.success:
            return result

        logger.warning(f"[BUILD] Attempt {attempt} failed: {result.error}")
        if attempt < MAX_BUILD_ATTEMPTS:
            time.sleep(3)

    return BuildResult(
        success=False,
        error=f"Build failed after {MAX_BUILD_ATTEMPTS} attempts. Last: {result.error}",
    )


def _run_build(requirements: str, story_key: str, output_dir: str) -> BuildResult:
    prompt = f"""You are an expert web developer. Generate a complete web application.

REQUIREMENTS:
{requirements}

Output each file using EXACTLY this format (no deviations):

<<<FILE:index.html>>>
(complete file content here)
<<<END>>>

<<<FILE:style.css>>>
(complete file content here)
<<<END>>>

<<<FILE:app.js>>>
(complete file content here)
At the very bottom add: module.exports = {{ fn1, fn2, ... }} exporting every pure function
<<<END>>>

<<<FILE:package.json>>>
{{"name":"app","version":"1.0.0","scripts":{{"test":"jest --testEnvironment jsdom --forceExit"}},"devDependencies":{{"jest":"^26.6.3","jest-environment-jsdom":"^26.6.3"}}}}
<<<END>>>

<<<FILE:architecture.md>>>
(architecture description + Mermaid diagram)
<<<END>>>

<<<FILE:README.md>>>
# <app name>

One paragraph describing what the app does and who it is for.

## Features
- bullet list of every implemented feature / acceptance criterion

## Usage
Short instructions on how to run or open the app.

## Tech Stack
List the technologies used.
<<<END>>>

Rules:
- Use vanilla HTML/CSS/JS unless requirements explicitly require a framework
- Implement every acceptance criterion from the requirements
- Every file must be complete — no placeholders, no TODOs
- Output ONLY the files in the format above, nothing else"""

    try:
        raw = ask(prompt, timeout=600)
    except RuntimeError as exc:
        blocked_msg = str(exc)
        logger.warning(f"[BUILD] Blocked: {blocked_msg[:120]} — sending recovery prompt")
        recovery_prompt = (
            f"Your previous attempt was blocked with this error:\n\n{blocked_msg}\n\n"
            f"Fix the issue and complete the original task:\n\n{prompt}"
        )
        try:
            raw = ask(recovery_prompt, timeout=600)
        except RuntimeError as exc2:
            return BuildResult(success=False, error=str(exc2))

    files = _parse_files(raw)

    if not files:
        # Save raw for debugging
        with open(os.path.join(output_dir, "claude_raw.txt"), "w") as f:
            f.write(raw)
        return BuildResult(
            success=False,
            error=f"Could not parse any files from Claude response ({len(raw)} chars). Saved to claude_raw.txt",
        )

    missing = REQUIRED_FILES - set(files.keys())
    if missing:
        return BuildResult(
            success=False,
            error=f"Missing required files in response: {missing}. Got: {list(files.keys())}",
        )

    # Write all files to disk
    for filename, content in files.items():
        path = os.path.join(output_dir, filename)
        os.makedirs(os.path.dirname(path) or output_dir, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)

    written = list(files.keys())
    logger.success(f"[BUILD] ✅ Complete — {len(written)} files: {written}")

    # Lightweight metadata
    try:
        meta_raw = ask(
            'Reply with ONLY valid JSON, no prose:\n'
            '{"framework":"vanilla","description":"one-line summary",'
            '"acceptance_criteria":["criterion 1","criterion 2"]}\n\n'
            f"Requirements:\n{requirements}",
            timeout=60,
        )
        meta_raw = re.sub(r"^```(?:json)?\s*", "", meta_raw.strip())
        meta_raw = re.sub(r"\s*```$",           "", meta_raw.strip())
        meta = json.loads(meta_raw)
    except Exception:
        meta = {"framework": "vanilla", "description": story_key, "acceptance_criteria": []}

    files_list = [{"path": k, "content": v} for k, v in files.items()]

    return BuildResult(
        framework=meta.get("framework", "vanilla"),
        description=meta.get("description", story_key),
        acceptance_criteria=meta.get("acceptance_criteria", []),
        files=files_list,
        output_dir=output_dir,
        success=True,
    )
