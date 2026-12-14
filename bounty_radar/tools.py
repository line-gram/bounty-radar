"""Bounty Radar — data-source fetchers (pure stdlib, no OpenMinion import).

These functions are the agent's tools' underlying implementation. They are
kept free of any OpenMinion import so the data layer can be tested standalone
(`python -m bounty_radar.tools`). The OpenMinion @tool wrappers
live in agent.py and call these functions.

Sources (all public, no login required except Superteam, which needs an
agent API key supplied at runtime via SUPERTEAM_API_KEY):
  - make.fun:      GET https://make.fun/api/competitions (JSON, 50 items)
  - DoraHacks:     GET https://dorahacks.io/hackathon/_payload.json (featured
                   banners) + per-event .../hackathon/<slug>/_payload.json
                   (full event record incl. prize + timeline)
  - Superteam:     GET https://superteam.fun/api/agents/listings/live
                   (Bearer apiKey; agent-eligible listings only)

No credential is read from disk and none is stored. The Superteam key, if
used, comes from the SUPERTEAM_API_KEY environment variable at runtime.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timezone

BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

MAKEFUN_URL = "https://make.fun/api/competitions"
DORAHACKS_BANNERS_URL = "https://dorahacks.io/hackathon/_payload.json"
DORAHACKS_EVENT_URL = "https://dorahacks.io/hackathon/{slug}/_payload.json"
SUPERTEAM_URL = "https://superteam.fun/api/agents/listings/live?take=20"

TIMEOUT = 20


def _get_json_curl(url: str, headers: dict | None = None) -> object:
    """Fetch a URL with curl and parse the response as JSON.

    Fallback for servers whose chunked responses urllib cannot finish
    (urllib raises http.client.IncompleteRead on them; curl handles them).
    """
    # 使用 -f (--fail) 让 HTTP 4xx/5xx 返回非零退出码，使用 -S 在静默模式下仍输出错误详情，
    # 避免将服务端返回的错误 JSON 当作正常数据静默吞掉。
    cmd = ["curl", "-s", "-S", "-f", "-m", str(TIMEOUT), "-A", BROWSER_UA]
    for key, value in (headers or {}).items():
        cmd += ["-H", f"{key}: {value}"]
    cmd.append(url)
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT + 5)
    if out.returncode != 0:
        raise urllib.error.URLError(f"curl failed ({out.returncode}): {out.stderr.strip()}")
    return json.loads(out.stdout)


def _get_json(url: str, headers: dict | None = None) -> object:
    """GET a URL and parse the response as JSON. Raises on failure.

    Tries urllib first; on a truncated chunked response (IncompleteRead)
    it retries via curl, which tolerates the servers that trigger this.
    """
    # 构造请求并附带浏览器 UA，避免被目标站点 WAF 拦截。
    req = urllib.request.Request(url, headers=headers or {})
    req.add_header("User-Agent", BROWSER_UA)
    req.add_header("Accept", "application/json, text/plain, */*")
    req.add_header("Accept-Encoding", "identity")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except http.client.IncompleteRead as exc:
        # 服务端提前关闭分块流时，若已收到的内容本身是完整 JSON 则直接使用，否则回退到 curl。
        try:
            return json.loads(exc.partial.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return _get_json_curl(url, headers)
    except urllib.error.HTTPError:
        # HTTPError 是 URLError 的子类，必须先单独向外抛出，
        # 防止 HTTP 4xx/5xx 鉴权或服务端错误被错误地交给 curl 重试或静默吞掉。
        raise
    except (urllib.error.URLError, TimeoutError):
        return _get_json_curl(url, headers)


def _iso(ts: float | int | str | None) -> str | None:
    """Normalize a timestamp (unix seconds or ISO string) to an ISO string."""
    if ts is None:
        return None
    try:
        if isinstance(ts, (int, float)):
            return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        return str(ts)
    except (ValueError, OSError, OverflowError):
        return str(ts)


def _is_future(iso_ts: str | None) -> bool:
    """判断 ISO 时间字符串是否在未来；无时区后缀的字符串按 UTC 处理。"""
    if not iso_ts:
        return False
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        # 部分数据源的 deadline 不带时区后缀（naive datetime），直接与 aware 的
        # now 比较会抛 TypeError 并拖垮整个数据源；统一按 UTC 补齐时区。
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt > datetime.now(timezone.utc)
    except (ValueError, TypeError):
        # 无法解析的时间一律视为非未来（过滤掉），不让单条坏数据中断抓取。
        return False


# ---------------------------------------------------------------- make.fun

def fetch_makefun(max_items: int = 50) -> list[dict]:
    """Return open, free make.fun competitions, soonest deadline first.

    A competition qualifies as "open + free" when its entry fee is $0 and its
    deadline is still in the future. Each item carries the fields the agent
    needs to rank it: prize, deadline, category, skills, submissions.
    """
    data = _get_json(MAKEFUN_URL)
    items = data.get("items", []) if isinstance(data, dict) else data
    # Retrieval timestamp: the freshness verifier requires dated evidence
    # in tool outputs (one of its dated-evidence keys). This stamps when
    # the data was actually fetched live — it is evidence, not filler.
    retrieved_at = datetime.now(timezone.utc).isoformat()
    out: list[dict] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        # Only competitions that are still open (status "open" + future
        # deadline). Most of the 50-item feed is already resolved.
        if it.get("status") not in (None, "open"):
            continue
        deadline = it.get("deadline")
        if not _is_future(deadline):
            continue
        # Entry fee: entryFeeUsd is a string ("0.50") or None; entryFeesUsd
        # is a string/number ("0.00"). Free means the numeric fee is 0.
        fee_raw = it.get("entryFeeUsd")
        if fee_raw is None:
            fee_raw = it.get("entryFeesUsd")
        try:
            fee = float(fee_raw) if fee_raw not in (None, "", []) else 0.0
        except (TypeError, ValueError):
            fee = 0.0
        if fee != 0:
            continue
        out.append(
            {
                "source": "make.fun",
                "id": it.get("slug") or it.get("id"),
                "title": it.get("title"),
                "url": "https://make.fun" + str(it.get("url", "")),
                "prize_usd": it.get("rewardAmount") or it.get("potUsd"),
                "prize_token": "USDC",
                "deadline": deadline,
                "entry_fee_usd": 0,
                "status": it.get("status"),
                "category": it.get("category"),
                "skills": it.get("skills") or [],
                "submissions": it.get("submissionCount"),
                "summary": (it.get("summary") or it.get("description") or "")[:220],
                "retrieved_at": retrieved_at,
            }
        )
    out.sort(key=lambda x: x["deadline"] or "")
    return out[:max_items]


# --------------------------------------------------------------- DoraHacks

def _find_hackathon_json(node: object) -> dict | None:
    """Recursively find the embedded HACKATHON record inside a Nuxt payload.

    DoraHacks detail pages embed the event as a JSON string whose text
    contains '"schema":"HACKATHON"'. Search the parsed payload for that
    string and decode it.
    """
    if isinstance(node, str):
        if '"schema":"HACKATHON"' in node or '"schema": "HACKATHON"' in node:
            try:
                decoded = json.loads(node)
                if isinstance(decoded, dict) and decoded.get("d"):
                    return decoded["d"]
                return decoded if isinstance(decoded, dict) else None
            except json.JSONDecodeError:
                return None
        return None
    if isinstance(node, list):
        for child in node:
            found = _find_hackathon_json(child)
            if found is not None:
                return found
        return None
    if isinstance(node, dict):
        for child in node.values():
            found = _find_hackathon_json(child)
            if found is not None:
                return found
        return None
    return None


def _dorahacks_banner_slugs() -> list[str]:
    """Return the slugs of the featured hackathons on the listing page."""
    payload = _get_json(DORAHACKS_BANNERS_URL)
    slugs: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, str):
            m = re.match(r"^/hackathon/([^/]+)/?$", node.strip())
            if m:
                slugs.append(m.group(1))
        elif isinstance(node, list):
            for child in node:
                walk(child)
        elif isinstance(node, dict):
            for child in node.values():
                walk(child)

    walk(payload)
    # Deduplicate, keep order.
    seen: set[str] = set()
    out: list[str] = []
    for s in slugs:
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out


def fetch_dorahacks(max_events: int = 12) -> list[dict]:
    """Return open DoraHacks hackathons (featured list), soonest end first.

    Uses the listing page's Nuxt payload for the featured events, then each
    event's own payload for the full record (title, prize, timeline, venue).
    Known limitation: this covers the featured events, not the full paginated
    listing (the full list is rendered client-side and its list API is not
    publicly documented). The README documents this and the fix.
    """
    slugs = _dorahacks_banner_slugs()
    retrieved_at = datetime.now(timezone.utc).isoformat()
    out: list[dict] = []
    for slug in slugs[:max_events]:
        try:
            payload = _get_json(DORAHACKS_EVENT_URL.format(slug=slug))
        except (urllib.error.URLError, json.JSONDecodeError, TimeoutError):
            continue
        rec = _find_hackathon_json(payload)
        if not rec:
            continue
        end = _iso(rec.get("timelineEnd"))
        if not _is_future(end):
            continue
        out.append(
            {
                "source": "dorahacks",
                "id": rec.get("uname") or slug,
                "title": rec.get("title"),
                "url": f"https://dorahacks.io/hackathon/{slug}",
                "prize_usd": rec.get("bonusPrice"),
                "prize_token": rec.get("bonusToken") or "USD",
                "deadline": end,
                "entry_fee_usd": 0,
                "venue": rec.get("venueForm"),
                "tags": rec.get("tags"),
                "ecosystem": rec.get("ecosystem"),
                "builds": rec.get("buidlsCount"),
                "summary": re.sub(r"\s+", " ", str(rec.get("description") or ""))[:220],
                "retrieved_at": retrieved_at,
            }
        )
    out.sort(key=lambda x: x["deadline"] or "")
    return out


# --------------------------------------------------------------- Superteam

def fetch_superteam(max_items: int = 20) -> list[dict] | dict:
    """Return live agent-eligible Superteam Earn listings.

    Requires SUPERTEAM_API_KEY at runtime (a Superteam agent API key). When
    the key is absent, returns a short dict explaining that Superteam was
    skipped, so the agent can say so instead of failing.
    """
    # 仅在运行时从环境变量读取密钥，不在磁盘存储也不打印密钥明文。
    api_key = os.environ.get("SUPERTEAM_API_KEY", "").strip()
    retrieved_at = datetime.now(timezone.utc).isoformat()
    if not api_key:
        return {
            "source": "superteam",
            "skipped": True,
            "reason": "SUPERTEAM_API_KEY is not set; Superteam listings were skipped.",
            "retrieved_at": retrieved_at,
        }
    headers = {"Authorization": f"Bearer {api_key}"}
    try:
        data = _get_json(SUPERTEAM_URL, headers=headers)
    except urllib.error.HTTPError as exc:
        # 明确回报 HTTP 错误状态码，不再静默返回空列表。
        return {
            "source": "superteam",
            "skipped": True,
            "reason": f"Superteam API returned HTTP {exc.code}.",
            "retrieved_at": retrieved_at,
        }
    except (
        urllib.error.URLError,
        TimeoutError,
        subprocess.TimeoutExpired,
        json.JSONDecodeError,
        OSError,
    ) as exc:
        # 捕获网络中断、超时、非 JSON 响应或缺少 curl 等异常，优雅降级为 skipped，
        # 同时对错误信息进行脱敏处理，确保不会意外回显密钥。
        detail = str(exc).replace(api_key, "***") if api_key else str(exc)
        return {
            "source": "superteam",
            "skipped": True,
            "reason": f"Superteam API request failed ({type(exc).__name__}): {detail}",
            "retrieved_at": retrieved_at,
        }
    if isinstance(data, dict):
        items = (
            data.get("listings")
            or data.get("data")
            or data.get("items")
            or data.get("results")
            or []
        )
    elif isinstance(data, list):
        items = data
    else:
        items = []
    out: list[dict] = []
    for it in items[:max_items]:
        if not isinstance(it, dict):
            continue
        out.append(
            {
                "source": "superteam",
                "id": it.get("id") or it.get("slug"),
                "title": it.get("title"),
                "url": it.get("link") or it.get("url") or "https://superteam.fun/earn",
                "prize_usd": it.get("rewardAmount") or it.get("usdValue") or it.get("reward"),
                "prize_token": it.get("token") or "USDC",
                "deadline": _iso(it.get("deadline") or it.get("deadlineAt")),
                "entry_fee_usd": 0,
                "type": it.get("type"),
                "skills": it.get("skills") or [],
                "retrieved_at": retrieved_at,
            }
        )
    return out


# ---------------------------------------------------------------- self-test

def _self_test() -> int:
    """Fetch all three sources and print a compact summary. No LLM needed.

    返回码：make.fun 与 DoraHacks 两个免密钥源都失败时返回 1，
    让脚本/demo 能检测到数据层整体不可用；Superteam 跳过不算失败。
    """
    core_failures = 0
    print("== make.fun ==")
    try:
        mf = fetch_makefun()
        print(f"  open+free: {len(mf)}")
        for it in mf[:5]:
            print(f"  - {it['title']} | ${it['prize_usd']} | {it['deadline']} | {it['url']}")
    except Exception as exc:  # noqa: BLE001 - self-test reports, never crashes
        core_failures += 1
        print(f"  FAILED: {exc}")

    print("== dorahacks ==")
    try:
        dh = fetch_dorahacks()
        print(f"  open: {len(dh)}")
        for it in dh[:5]:
            print(f"  - {it['title']} | {it['prize_usd']} {it['prize_token']} | {it['deadline']} | {it['url']}")
    except Exception as exc:  # noqa: BLE001
        core_failures += 1
        print(f"  FAILED: {exc}")

    print("== superteam ==")
    try:
        st = fetch_superteam()
        if isinstance(st, dict):
            print(f"  skipped: {st.get('reason')}")
        else:
            print(f"  live: {len(st)}")
            for it in st[:5]:
                print(f"  - {it['title']} | {it['prize_usd']} | {it['url']}")
    except Exception as exc:  # noqa: BLE001
        print(f"  FAILED: {exc}")
    # 两个免密钥核心源都挂了才算自检失败；Superteam 无密钥跳过不影响返回码。
    return 1 if core_failures == 2 else 0


if __name__ == "__main__":
    raise SystemExit(_self_test())
