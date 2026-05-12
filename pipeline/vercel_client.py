"""
Stage 5 — Vercel Client.
Uploads all files from the build directory and polls until the deployment is READY.
"""
import hashlib
import os
import time

import requests
from loguru import logger

import config

_API = "https://api.vercel.com"


class VercelClient:
    def __init__(self):
        self.token = config.VERCEL_TOKEN
        self.headers = {"Authorization": f"Bearer {self.token}"}
        self._team_query = f"?teamId={config.VERCEL_TEAM_ID}" if config.VERCEL_TEAM_ID else ""

    # ── File upload ────────────────────────────────────────────────────────────

    def _upload_file(self, content_bytes: bytes) -> str:
        """Upload a file to Vercel's content-addressed store. Returns SHA1."""
        sha1 = hashlib.sha1(content_bytes).hexdigest()
        resp = requests.post(
            f"{_API}/v2/files{self._team_query}",
            headers={
                **self.headers,
                "Content-Type": "application/octet-stream",
                "x-vercel-digest": sha1,
                "Content-Length": str(len(content_bytes)),
            },
            data=content_bytes,
        )
        # 200 = already exists, 201 = newly uploaded — both are fine
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"File upload failed ({resp.status_code}): {resp.text[:200]}")
        return sha1

    def _collect_files(self, directory: str) -> list:
        """
        Walk directory, upload every file, return Vercel file descriptors.
        Skips .git, node_modules, and test/config files not needed at runtime.
        """
        SKIP_DIRS  = {".git", "node_modules", ".github", "__pycache__"}
        SKIP_FILES = {"app.test.js", "jest.config.js", "test-results.txt",
                      "claude_raw.txt", ".env"}

        descriptors = []
        for root, dirs, files in os.walk(directory):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for fname in files:
                if fname in SKIP_FILES:
                    continue
                abs_path = os.path.join(root, fname)
                rel_path = os.path.relpath(abs_path, directory).replace("\\", "/")
                with open(abs_path, "rb") as fh:
                    content_bytes = fh.read()
                sha1 = self._upload_file(content_bytes)
                descriptors.append({
                    "file": rel_path,
                    "sha":  sha1,
                    "size": len(content_bytes),
                })
                logger.debug(f"  uploaded {rel_path} ({len(content_bytes)} bytes)")
        return descriptors

    # ── Deployment ─────────────────────────────────────────────────────────────

    def deploy(self, output_dir: str, story_key: str) -> str:
        """
        Upload all files and create a Vercel deployment.
        Polls until READY and returns the live URL.
        """
        project_name = f"{config.VERCEL_PROJECT_NAME}-{story_key.lower().replace('_','-')}"
        logger.info(f"[VERCEL] Uploading files from {output_dir}…")
        file_descriptors = self._collect_files(output_dir)
        logger.info(f"[VERCEL] {len(file_descriptors)} files uploaded")

        # Detect framework from package.json / index.html presence
        framework_hint = _detect_framework(output_dir)
        logger.info(f"[VERCEL] Detected framework: {framework_hint or 'static'}")

        payload: dict = {
            "name": project_name,
            "files": file_descriptors,
            "target": "production",
            # Always supply projectSettings — required for new projects
            "projectSettings": {
                "framework": framework_hint if framework_hint else None,
                "buildCommand": None,
                "outputDirectory": None,
                "installCommand": None,
                "devCommand": None,
            },
        }

        team_q = f"?teamId={config.VERCEL_TEAM_ID}" if config.VERCEL_TEAM_ID else "?skipAutoDetectionConfirmation=1"
        resp = requests.post(
            f"{_API}/v13/deployments{team_q}",
            headers={**self.headers, "Content-Type": "application/json"},
            json=payload,
        )
        if resp.status_code not in (200, 201):
            raise RuntimeError(
                f"Vercel deployment creation failed ({resp.status_code}): {resp.text[:400]}"
            )

        deploy_data = resp.json()
        deploy_id  = deploy_data["id"]
        deploy_url = deploy_data.get("url", "")
        logger.info(f"[VERCEL] Deployment created: {deploy_id} → https://{deploy_url}")

        self._disable_protection(project_name)

        # ── Poll until READY ───────────────────────────────────────────────────
        return self._poll_until_ready(deploy_id, deploy_url)

    def _disable_protection(self, project_name: str):
        """Remove Vercel deployment protection so automated QA can access the URL."""
        team_q = f"?teamId={config.VERCEL_TEAM_ID}" if config.VERCEL_TEAM_ID else ""
        resp = requests.patch(
            f"{_API}/v9/projects/{project_name}{team_q}",
            headers={**self.headers, "Content-Type": "application/json"},
            json={"ssoProtection": None, "passwordProtection": None},
        )
        if resp.status_code in (200, 201):
            logger.info(f"[VERCEL] Deployment protection disabled for {project_name}")
        else:
            logger.warning(f"[VERCEL] Could not disable protection ({resp.status_code}): {resp.text[:200]}")

    def _poll_until_ready(self, deploy_id: str, deploy_url: str,
                          max_wait: int = 300, interval: int = 10) -> str:
        logger.info(f"[VERCEL] Polling for deployment {deploy_id}…")
        elapsed = 0
        while elapsed < max_wait:
            time.sleep(interval)
            elapsed += interval
            resp = requests.get(
                f"{_API}/v13/deployments/{deploy_id}{self._team_query}",
                headers=self.headers,
            )
            if resp.status_code != 200:
                logger.warning(f"[VERCEL] Poll returned {resp.status_code}")
                continue

            data   = resp.json()
            state  = data.get("readyState") or data.get("state") or "UNKNOWN"
            logger.info(f"[VERCEL] {elapsed}s — state: {state}")

            if state == "READY":
                url = data.get("url") or deploy_url
                final_url = f"https://{url}" if not url.startswith("http") else url
                logger.success(f"[VERCEL] ✅ Live at {final_url}")
                # Health-check
                self._health_check(final_url)
                return final_url

            if state in ("ERROR", "CANCELED"):
                raise RuntimeError(f"Vercel deployment ended with state: {state}")

        raise TimeoutError(f"Vercel deployment did not become READY within {max_wait}s")

    def _health_check(self, url: str):
        """Confirm the deployed URL returns HTTP 200."""
        try:
            resp = requests.get(url, timeout=15)
            if resp.status_code == 200:
                logger.success(f"[VERCEL] Health check OK ({url})")
            else:
                logger.warning(f"[VERCEL] Health check returned {resp.status_code} for {url}")
        except requests.RequestException as exc:
            logger.warning(f"[VERCEL] Health check exception: {exc}")


# ── Helpers ────────────────────────────────────────────────────────────────────

def _detect_framework(output_dir: str) -> str | None:
    """Guess Vercel framework key from build output contents."""
    pkg_path = os.path.join(output_dir, "package.json")
    if not os.path.exists(pkg_path):
        return None
    try:
        import json
        with open(pkg_path) as f:
            pkg = json.load(f)
        deps = {**pkg.get("dependencies", {}), **pkg.get("devDependencies", {})}
        if "next" in deps:
            return "nextjs"
        if "react" in deps:
            return "create-react-app"
        if "vue" in deps:
            return "vue"
        if "@vitejs/plugin-react" in deps:
            return "vite"
    except Exception:
        pass
    return None
