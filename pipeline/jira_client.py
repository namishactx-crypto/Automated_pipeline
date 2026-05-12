"""Jira REST API v3 client."""
import requests
from requests.auth import HTTPBasicAuth
from loguru import logger

import config


class JiraClient:
    def __init__(self):
        self.base = config.JIRA_BASE_URL.rstrip("/")
        self.auth = HTTPBasicAuth(config.JIRA_EMAIL, config.JIRA_API_TOKEN)
        self.headers = {"Accept": "application/json", "Content-Type": "application/json"}

    # ── Queries ────────────────────────────────────────────────────────────────

    def search_stories(self) -> list:
        """Return all issues matching the ai-ready JQL (handles new isLast-based pagination)."""
        url = f"{self.base}/rest/api/3/search/jql"
        params = {"jql": config.JIRA_JQL, "fields": "summary,status,attachment,labels", "maxResults": 50}
        resp = requests.get(url, auth=self.auth, headers=self.headers, params=params)
        resp.raise_for_status()
        issues = resp.json().get("issues", [])
        logger.info(f"[JIRA] Found {len(issues)} story/stories matching filter")
        return issues

    def get_issue(self, issue_key: str) -> dict:
        url = f"{self.base}/rest/api/3/issue/{issue_key}"
        resp = requests.get(url, auth=self.auth, headers=self.headers)
        resp.raise_for_status()
        return resp.json()

    # ── Attachments ────────────────────────────────────────────────────────────

    def download_requirements(self, issue: dict) -> str | None:
        """Download the first requirements.md attachment and return its text."""
        attachments = issue.get("fields", {}).get("attachment", [])
        for att in attachments:
            if att.get("filename", "").lower() == "requirements.md":
                logger.info(f"[JIRA] Downloading {att['filename']} (id={att['id']})")
                url = f"{self.base}/rest/api/3/attachment/content/{att['id']}"
                resp = requests.get(url, auth=self.auth)
                resp.raise_for_status()
                return resp.text
        logger.warning("[JIRA] No requirements.md attachment found")
        return None

    # ── Transitions ────────────────────────────────────────────────────────────

    def get_transitions(self, issue_key: str) -> list:
        url = f"{self.base}/rest/api/3/issue/{issue_key}/transitions"
        resp = requests.get(url, auth=self.auth, headers=self.headers)
        resp.raise_for_status()
        return resp.json().get("transitions", [])

    def transition_issue(self, issue_key: str, target_status: str) -> bool:
        """Transition an issue to target_status by matching name (case-insensitive)."""
        transitions = self.get_transitions(issue_key)
        match = next(
            (t for t in transitions if t["to"]["name"].lower() == target_status.lower()),
            None,
        )
        if not match:
            # Try partial match
            match = next(
                (t for t in transitions if target_status.lower() in t["to"]["name"].lower()),
                None,
            )
        if not match:
            available = [t["to"]["name"] for t in transitions]
            logger.warning(
                f"[JIRA] No transition to '{target_status}' found for {issue_key}. "
                f"Available: {available}"
            )
            return False

        url = f"{self.base}/rest/api/3/issue/{issue_key}/transitions"
        payload = {"transition": {"id": match["id"]}}
        resp = requests.post(url, auth=self.auth, headers=self.headers, json=payload)
        if resp.status_code in (200, 204):
            logger.info(f"[JIRA] {issue_key} → '{match['to']['name']}'")
            return True
        logger.error(f"[JIRA] Transition failed: {resp.status_code} {resp.text}")
        return False

    # ── Comments ───────────────────────────────────────────────────────────────

    def add_comment(self, issue_key: str, text: str) -> bool:
        """Add a plain-text comment to an issue."""
        url = f"{self.base}/rest/api/3/issue/{issue_key}/comment"
        payload = {
            "body": {
                "type": "doc",
                "version": 1,
                "content": [
                    {
                        "type": "paragraph",
                        "content": [{"type": "text", "text": text}],
                    }
                ],
            }
        }
        resp = requests.post(url, auth=self.auth, headers=self.headers, json=payload)
        if resp.status_code in (200, 201):
            logger.info(f"[JIRA] Comment added to {issue_key}")
            return True
        logger.error(f"[JIRA] Comment failed: {resp.status_code} {resp.text}")
        return False

    # ── High-level helpers ─────────────────────────────────────────────────────

    def mark_done(self, issue_key: str, deployment_url: str, summary: str):
        self.transition_issue(issue_key, "Done")
        self.add_comment(
            issue_key,
            f"✅ Pipeline complete.\n\nDeployment: {deployment_url}\n\n{summary}",
        )

    def mark_bug_reported(self, issue_key: str, bug_report: str):
        moved = self.transition_issue(issue_key, "Bug Reported")
        if not moved:
            self.transition_issue(issue_key, "In Review")
        self.add_comment(issue_key, f"🐛 QA found issues:\n\n{bug_report[:3000]}")

    def fail_story(self, issue_key: str, reason: str):
        """Move to Done with an error note so it never stays In Progress."""
        self.transition_issue(issue_key, "Done")
        self.add_comment(issue_key, f"❌ Pipeline failed: {reason}")
