"""Bounty Radar — the OpenMinion agent.

Wraps the pure fetch functions from tools.py in OpenMinion @tool
definitions and runs them through an Agent with a durable session.

Requires the `openminion` package (0.1.x) and a configured provider. The
provider is selected by agent id from a project config file
(./.openminion/agents.json); see README.md for the setup command. The
default agent id is "bounty-radar" and the submission config uses a custom
OpenAI-compatible endpoint (e.g. qwen4-max via a local DashScope-compatible
proxy). Any configured provider works — pass --agent / --config to use a
different one.

This module is intentionally the ONLY file that imports openminion, so the
data layer (tools.py) stays independently testable.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from openminion import Agent, ProviderError, TurnTimeoutError, tool

from bounty_radar.tools import (
    fetch_dorahacks,
    fetch_makefun,
    fetch_superteam,
)


def _skipped_result(source: str, exc: Exception) -> dict:
    """把单个数据源的抓取失败包装成 skipped 结果，与 Superteam 的降级格式一致。

    这样某个源宕机/WAF 返回 HTML 时，agent 仍能产出干净的报告并在
    "Skipped" 一节说明原因，而不是整轮运行被工具错误拖垮、报告不保存。
    """
    skipped = {
        "source": source,
        "skipped": True,
        "reason": f"{source} fetch failed ({type(exc).__name__}): {exc}",
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
    }
    return {
        "content": json.dumps(skipped, ensure_ascii=False),
        "retrieved_at": skipped["retrieved_at"],
        "items": skipped,
    }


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
    # 抓取失败时优雅降级为 skipped（与 Superteam 一致），不拖垮整轮扫描。
    try:
        items = fetch_makefun(max_items=max_items)
    except Exception as exc:  # noqa: BLE001 - 工具层降级，原因写入报告
        return _skipped_result("make.fun", exc)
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
    # 抓取失败时优雅降级为 skipped（与 Superteam 一致），不拖垮整轮扫描。
    try:
        items = fetch_dorahacks(max_events=max_events)
    except Exception as exc:  # noqa: BLE001 - 工具层降级，原因写入报告
        return _skipped_result("dorahacks", exc)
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
3. "Already seen / entered" — the seen ids, one line, so the user can confirm.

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


# 用于识别 OpenMinion 未验证、澄清失败、全源抓取失败或泄漏内部控制标签的特征片段。
_INVALID_REPORT_MARKERS = (
    "i could not safely update the task conditions",
    "closure judgment unavailable",
    "turn marked unverified",
    "live scan failed",
    "<session_work_summary>",
    "<confident_complete>",
)


def _validate_run_result(result: object) -> str:
    """Validate an OpenMinion AgentRunResult and return clean report text.

    Raises RuntimeError if the run did not complete cleanly or returned an
    unverified/error message, so failed runs never overwrite reports or
    pollute seen.json.
    """
    # 1. 检查运行状态：若 SDK 返回了非空 run_state，必须为 completed。
    run_state = getattr(result, "run_state", None)
    if run_state is not None:
        normalized_state = str(run_state).strip().lower()
        if normalized_state and normalized_state != "completed":
            raise RuntimeError(
                f"agent run did not complete cleanly (run_state={run_state})"
            )

    # 2. 检查原始结果字典中是否明确标记了错误字段或错误状态。
    raw = getattr(result, "raw", None)
    if isinstance(raw, dict):
        if raw.get("error"):
            raise RuntimeError(f"agent run reported error: {raw.get('error')}")
        raw_status = str(raw.get("status") or "").strip().lower()
        if raw_status in {"error", "failed", "unverified", "cancelled"}:
            raise RuntimeError(f"agent run ended with status={raw_status}")

    # 3. 检查返回正文：拒绝空文本以及已知的 clarify/closure judge/全源失败或内部标签泄漏文本。
    text = str(getattr(result, "text", None) or "").strip()
    if not text:
        raise RuntimeError("agent returned an empty report")

    lowered = text.lower()
    for marker in _INVALID_REPORT_MARKERS:
        if marker in lowered:
            raise RuntimeError(
                f"agent returned an invalid or unverified response (matched {marker!r})"
            )

    return text


def run_scan(
    seen_ids: list[str],
    config_path: str | None = None,
    agent_id: str = "bounty-radar",
    session_id: str = "bounty-radar-daily",
) -> tuple[str, str]:
    """Run one scan through the OpenMinion Agent.

    Returns (report_text, session_id). Raises RuntimeError when the model
    backend fails, times out, or returns an unverified/failed run result.
    """
    # 构造包含已见过/已参加 ID 列表的任务提示词。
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
        # 将底层模型提供商异常统一转换为 RuntimeError 上抛给 CLI。
        raise RuntimeError(f"provider failed: {exc.code}: {exc.message}") from exc
    except TurnTimeoutError as exc:
        # 捕获 OpenMinion 单轮超时异常，避免未处理异常直接崩溃或误写状态。
        raise RuntimeError(f"agent turn timed out: {exc}") from exc
    except RuntimeError:
        raise
    except Exception as exc:
        # 兜底捕获其他运行时异常，确保失败不会绕过外层保护。
        raise RuntimeError(f"agent run failed ({type(exc).__name__}): {exc}") from exc

    # 校验 run_state 与输出正文，防止未验证/失败输出被写入报告和 seen.json。
    report_text = _validate_run_result(result)
    resolved_session = getattr(result, "session_id", None) or session_id
    return report_text, resolved_session
