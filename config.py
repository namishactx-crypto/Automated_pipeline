"""Centralised configuration loaded from environment / .env file."""
import os
from dotenv import load_dotenv

load_dotenv()

# ── Jira ───────────────────────────────────────────────────────────────────────
JIRA_BASE_URL   = os.getenv("JIRA_BASE_URL",   "https://clustox.atlassian.net")
JIRA_EMAIL      = os.getenv("JIRA_EMAIL",      "namisha.naseem@clustox.com")
JIRA_API_TOKEN  = os.getenv("JIRA_API_TOKEN",  "")
JIRA_PROJECT_KEY = os.getenv("JIRA_PROJECT_KEY", "SCRUM")
JIRA_JQL        = (
    f'project = {JIRA_PROJECT_KEY}'
    ' AND labels = ai-ready AND status = "To Do"'
)

# ── GitHub ─────────────────────────────────────────────────────────────────────
GITHUB_TOKEN     = os.getenv("GITHUB_TOKEN",     "")
GITHUB_REPO_NAME = os.getenv("GITHUB_REPO_NAME", "todo_app")

# ── Vercel ─────────────────────────────────────────────────────────────────────
VERCEL_TOKEN        = os.getenv("VERCEL_TOKEN",        "")
VERCEL_PROJECT_NAME = os.getenv("VERCEL_PROJECT_NAME", "todo-app")
VERCEL_TEAM_ID      = os.getenv("VERCEL_TEAM_ID",      "")

# ── Anthropic ──────────────────────────────────────────────────────────────────
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL   = os.getenv("ANTHROPIC_MODEL",   "claude-sonnet-4-6")

# ── Email ──────────────────────────────────────────────────────────────────────
EMAIL_TO       = os.getenv("EMAIL_TO",       "namisha.naseem@clustox.com")
EMAIL_FROM     = os.getenv("EMAIL_FROM",     "")
SMTP_HOST      = os.getenv("SMTP_HOST",      "smtp.gmail.com")
SMTP_PORT      = int(os.getenv("SMTP_PORT",  "587"))
SMTP_USER      = os.getenv("SMTP_USER",      "")
SMTP_PASSWORD  = os.getenv("SMTP_PASSWORD",  "")

# ── Pipeline ───────────────────────────────────────────────────────────────────
OUTPUT_BASE_DIR      = os.getenv("OUTPUT_BASE_DIR",      "./builds")
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "300"))
MAX_TEST_RETRIES      = int(os.getenv("MAX_TEST_RETRIES",      "5"))
