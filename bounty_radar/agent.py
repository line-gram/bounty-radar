"""Bounty Radar — the OpenMinion agent.

Wraps the pure fetch functions from tools.py in OpenMinion @tool
definitions and runs them through an Agent with a durable session.

Requires the `openminion` package (0.1.x) and a configured provider. The
provider is selected by agent id from a project config file
(./.openminion/agents.json); see README.md for the setup command. The
default agent id is "bounty-radar" and the default backend is a custom
OpenAI-compatible endpoint (the DeepSeek proxy). Any configured provider
works — pass --agent / --config to use a different one (for example a
Cortensor Portal profile).

This module is intentionally the ONLY file that imports openminion, so the
data layer (tools.py) stays independently testable.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from openminion import Agent, ProviderError, tool

from bounty_radar.tools import (
    fetch_dorahacks,
    fetch_makefun,
    fetch_superteam,
)


@tool(min_scope="READ_ONLY", idempotent=True)
def fetch_makefun_competitions(max_items: int = 50) -> dict:
    """Fetch open, free make.fun competitions (soonest deadline first).

    Returns a dict: "content" is the JSON list the model reads; "items" is
    the same list parsed; "retrieved_at" stamps the live fetch time (the
    OpenMinion freshness verifier requires a dated-evidence key in the
    tool outputs, and a bare JSON string does not carry one).
    Each item has: source, id, title, url, prize_usd, prize_token,
    deadline, entry_fee_usd, status, category, skills, submissions,
    summary, retrieved_at.
    """
    items = fetch_makefun(max_items=max_items)
    return {
        "content": json.dumps(items, ensure_ascii=False),
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "items": items,
    }


@tool(min_scope="READ_ONLY", idempotent=True)
def fetch_dorahacks_events(max_events: int = 12) -> dict:
    """Fetch open DoraHacks hackathons (featured list, soonest end first).

    Returns a dict: "content" is the JSON list the model reads; "items" is
    the same list parsed; "retrieved_at" stamps the live fetch time (the
    OpenMinion freshness verifier requires a dated-evidence key in the
    tool outputs, and a bare JSON string does not carry one).
    Each item has: source, id, title, url, prize_usd, prize_token,
    deadline, entry_fee_usd, venue, tags, ecosystem, builds, summary,
    retrieved_at. Covers the featured events; the full paginated listing
    is a known limitation (see README.md).
    """
    items = fetch_dorahacks(max_events=max_events)
    return {
        "content": json.dumps(items, ensure_ascii=False),
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "items": items,
    }


@tool(min_scope="READ_ONLY", idempotent=True)
def fetch_superteam_listings(max_items: int = 20) -> dict:
    """Fetch live agent-eligible Superteam Earn listings.

    Returns a dict: "content" is the JSON the model reads; "items" is the
    same data parsed (or the skip record); "retrieved_at" stamps the live
    fetch time (the OpenMinion freshness verifier requires a dated-evidence
    key in the tool outputs, and a bare JSON string does not carry one).
    Returns a JSON object {skipped: true, reason} when SUPERTEAM_API_KEY
    is not set. Each listing has: source, id, title, url, prize_usd,
    prize_token, deadline, entry_fee_usd, type, skills, retrieved_at.
    """
    result = fetch_superteam(max_items=max_items)
    return {
        "content": json.dumps(result, ensure_ascii=False),
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "items": result,
    }


AGENT_TOOLS = [
    fetch_makefun_competitions,
    fetch_dorahacks_events,
    fetch_superteam_listings,
]

INSTRUCTIONS = """You are Bounty Radar, a bounty-hunting assistant. Your job is to
find new FREE bounties and hackathons the user can enter, and rank them.

Rules:
- Only report bounties that are FREE to enter (entry fee $0) and still open
  (deadline in the future, at least 24 hours away).
- Only report bounties with a prize of at least $50 (or the equivalent).
- Only report bounties a single AI-assisted builder can realistically do
  (code, agents, or a small app). Skip anything that needs in-person
  attendance, a passport/ID, a phone verification the user must do, or the
  user's voice/face on camera.
- Do NOT re-report bounties the user already entered. A list of already-seen
  bounty ids is given in the task; treat those as already handled.
- Use the three fetch tools to get the current lists, then reason over them.

Output a Markdown report with exactly these sections:
1. "New and worth entering" — a ranked list (best first). Each item: title,
   prize, deadline, link, and one line on why it qualifies. Mark items the
   user has not seen before with NEW.
2. "Skipped" — one line per source that was skipped or returned nothing,
   with the reason.
3. "Already entered" — the seen ids, one line, so the user can confirm.

Be concrete and brief. Do not invent prizes, deadlines, or links; use only
what the tools returned.
"""


def build_prompt(seen_ids: list[str]) -> str:
    """Build the task prompt, including the already-seen bounty ids."""
    seen = ", ".join(seen_ids) if seen_ids else "(none)"
    return (
        "Check for new free bounties and hackathons across make.fun, "
        "DoraHacks, and Superteam Earn. Use all three fetch tools, then "
        "write the Markdown report described in your instructions.\n\n"
        f"Already entered / already seen (do not re-report): {seen}"
    )


def run_scan(
    seen_ids: list[str],
    config_path: str | None = None,
    agent_id: str = "bounty-radar",
    session_id: str = "bounty-radar-daily",
) -> tuple[str, str]:
    """Run one scan through the OpenMinion Agent.

    Returns (report_text, session_id). Raises ProviderError when the model
    backend fails.
    """
    prompt = build_prompt(seen_ids)
    try:
        with Agent(
            config_path=config_path,
            agent_id=agent_id,
            instructions=INSTRUCTIONS,
            tools=AGENT_TOOLS,
            forced_tools=[
                "fetch_makefun_competitions",
                "fetch_dorahacks_events",
                "fetch_superteam_listings",
            ],
            session_id=session_id,
        ) as agent:
            result = agent.run(prompt)
    except ProviderError as exc:
        raise RuntimeError(f"provider failed: {exc.code}: {exc.message}") from exc
    return result.text, result.session_id
