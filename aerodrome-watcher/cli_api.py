"""The scoreboard: what this agent has earned from paid calls and what its hosting has cost, read
from CLI's API with a read-only key. Set CLI_API_KEY (scope: read), CLI_PROJECT_ID and CLI_SERVICE_ID
(the template fills the last two in)."""
from __future__ import annotations

import os

import requests

EARNED = {"Paid API calls", "MCP tool calls", "Prepaid streams"}
MICRO = 1_000_000


def configured() -> bool:
    return bool(os.environ.get("CLI_API_KEY") and os.environ.get("CLI_PROJECT_ID"))


def _get(path: str) -> dict:
    base = (os.environ.get("CLI_API_URL") or "https://api.clicloud.app").rstrip("/")
    r = requests.get(f"{base}{path}", headers={"authorization": f"Bearer {os.environ['CLI_API_KEY']}"}, timeout=15)
    r.raise_for_status()
    return r.json()


def scoreboard(days: int = 30) -> dict:
    project = os.environ["CLI_PROJECT_ID"]
    flows = _get(f"/v1/projects/{project}/flows?days={days}")
    burn = _get(f"/v1/projects/{project}/burn")
    return summarize(flows, burn, recent_calls())


def recent_calls() -> list[dict]:
    service = os.environ.get("CLI_SERVICE_ID")
    if not service:
        return []
    try:
        return _get(f"/v1/services/{service}/paywall").get("earnings", {}).get("recent", [])[:10]
    except requests.RequestException:
        return []


def summarize(flows: dict, burn: dict, recent: list[dict] | None = None) -> dict:
    """Plain numbers for the page: dollars earned, dollars spent on hosting, cover and runway."""
    earned = sum(f["amount"] for f in flows.get("inflows", []) if f["label"] in EARNED) / MICRO
    hosting = sum(f["amount"] for f in flows.get("outflows", []) if f["label"] == "Compute") / MICRO
    runway = burn.get("runwayHours")
    return {
        "days": flows.get("days", 30),
        "earned": earned,
        "hosting": hosting,
        "cover": (earned / hosting) if hosting > 0 else None,
        "balance": flows.get("balance", 0) / MICRO,
        "perHour": (burn.get("perHour") or 0) / MICRO,
        "runwayDays": None if runway is None else runway / 24,
        "recent": [{"payer": c.get("payer", ""), "amount": c.get("amount", 0) / MICRO, "path": c.get("path", ""), "at": c.get("at")} for c in (recent or [])],
    }
