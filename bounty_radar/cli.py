"""Bounty Radar — command-line entry point (packaged module).

Usage:
  bounty-radar check [--agent bounty-radar] [--config .openminion/agents.json]
  python bounty_radar.py check [--agent bounty-radar] [--config .openminion/agents.json]
      Run one scan through the OpenMinion Agent, print the Markdown report,
      save it to reports/<timestamp>.md, and record fetched bounty ids in
      seen.json on a clean, verified run. Failed runs do not write reports
      or update seen.json.

  bounty-radar check --fetch-only
      Run the three data fetchers WITHOUT a model (no OpenMinion import).
      Prints the raw lists. Useful to verify the data layer and to demo the
      pipeline when no model backend is configured.

  bounty-radar seen
      Print the ids currently in seen.json.

The OpenMinion config is selected with --config (project file
.openminion/agents.json by default) and the agent profile with --agent.
See README.md for how to create the config with `openminion setup`.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from bounty_radar.tools import (
    fetch_dorahacks,
    fetch_makefun,
    fetch_superteam,
)


def _default_root() -> Path:
    """Resolve the working root directory for seen.json and reports/.

    When running from a source checkout (where top-level bounty_radar.py sits
    next to the bounty_radar/ package), use the repository root. When installed
    as a package via `pip install .`, use the current working directory.
    """
    # 若源码根目录下存在顶层入口脚本 bounty_radar.py，则优先使用仓库根目录；
    # 若通过 pip install 安装到 site-packages，则使用当前工作目录以存放 seen.json 和 reports/。
    repo_root = Path(__file__).resolve().parent.parent
    if (repo_root / "bounty_radar.py").is_file():
        return repo_root
    return Path.cwd()


ROOT = _default_root()
SEEN_PATH = ROOT / "seen.json"
REPORTS_DIR = ROOT / "reports"

# 初始种子列表：用户已参加的 make.fun 悬赏；后续成功扫描会把新抓取到的 ID 也合并进 seen.json。
SEEDED_SEEN = [
    "token-radar-01",  # Token Radar, submitted 2026-11-29
    "rubiks-cube-solver-01-run-20261129",  # Rubik's v2, submitted 2026-11-30
    "tiny-spreadsheet-01-run-20261201",  # Tiny Spreadsheet, entered 2026-12-02
]


def load_seen() -> list[str]:
    """Load the list of already-seen / entered bounty ids from seen.json."""
    # 若本地存在合法的 seen.json 则直接读取，否则回退到内置的初始种子列表。
    if SEEN_PATH.exists():
        try:
            data = json.loads(SEEN_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [str(x) for x in data]
        except (json.JSONDecodeError, OSError):
            pass
    return list(SEEDED_SEEN)


def save_seen(ids: list[str]) -> None:
    """Merge new bounty ids into seen.json and persist as sorted JSON."""
    # 将已有 ID 与新 ID 去重排序后写回 seen.json。
    merged = sorted(set(load_seen()) | {str(i) for i in ids if i})
    SEEN_PATH.write_text(json.dumps(merged, indent=2), encoding="utf-8")


def collect_ids(report_text: str, fetched: list[dict]) -> list[str]:
    """Return all non-empty bounty ids from the fetched lists.

    Conservatively marks every fetched id as seen after a successful scan so
    subsequent runs focus on genuinely new arrivals.
    """
    # 保守收集本次抓取返回的全部非空悬赏 ID（不依赖 report_text 的自由格式解析），
    # 调用方需确保仅在扫描成功后才写入 seen.json。
    _ = report_text
    return [str(it.get("id")) for it in fetched if it.get("id")]


def cmd_fetch_only() -> int:
    """Run the fetchers without a model and print the raw lists.

    返回码：make.fun 与 DoraHacks 两个免密钥源都失败时返回 1，
    让脚本/demo 能检测到数据层整体不可用；Superteam 跳过不算失败。
    """
    # 依次调用三个纯标准库抓取器并打印摘要，单个数据源失败不影响其他数据源输出。
    core_failures = 0
    print("== make.fun (open + free) ==")
    try:
        mf = fetch_makefun()
        print(f"  {len(mf)} items")
        for it in mf:
            print(f"  - {it['title']} | ${it['prize_usd']} | {it['deadline']} | {it['url']}")
    except Exception as exc:  # noqa: BLE001 - CLI reports, never crashes
        core_failures += 1
        print(f"  FAILED: {exc}")

    print("== dorahacks (open, featured) ==")
    try:
        dh = fetch_dorahacks()
        print(f"  {len(dh)} items")
        for it in dh:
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
            print(f"  {len(st)} items")
            for it in st:
                print(f"  - {it['title']} | {it['prize_usd']} | {it['url']}")
    except Exception as exc:  # noqa: BLE001
        print(f"  FAILED: {exc}")
    # 两个免密钥核心源都挂了才算失败；Superteam 无密钥跳过不影响返回码。
    return 1 if core_failures == 2 else 0


def cmd_check(agent_id: str, config_path: str | None, fetch_only: bool) -> int:
    """Execute one bounty scan and persist report/seen state only on success."""
    if fetch_only:
        return cmd_fetch_only()

    # 延迟导入 agent 模块，确保 --fetch-only 模式不依赖 OpenMinion SDK。
    from bounty_radar.agent import run_scan

    seen = load_seen()
    # 预先抓取各源列表，用于在扫描成功完成后更新 seen.json；
    # 所有三个抓取器均做异常保护，避免单个源网络异常阻断整体流程。
    fetched: list[dict] = []
    for fn in (fetch_makefun, fetch_dorahacks):
        try:
            fetched.extend(fn())
        except Exception:  # noqa: BLE001 - 尽力而为，由 Agent 工具层负责报告错误
            pass
    try:
        st = fetch_superteam()
        if isinstance(st, list):
            fetched.extend(st)
    except Exception:  # noqa: BLE001 - 对 fetch_superteam 同样加异常保护，避免提前崩溃
        pass

    try:
        report, session_id = run_scan(
            seen_ids=seen,
            config_path=config_path,
            agent_id=agent_id,
        )
    except RuntimeError as exc:
        # 扫描失败或结果未通过校验时直接返回非零状态，不写入 reports/ 也不更新 seen.json。
        print(f"scan failed: {exc}", file=sys.stderr)
        print(
            "Tip: run `python bounty_radar.py check --fetch-only` to verify "
            "the data layer, and check the provider config (README.md).",
            file=sys.stderr,
        )
        return 1

    print(report)
    print(f"\n(session: {session_id})")

    # 仅在 Agent 扫描成功并通过校验后，才写入报告并更新 seen.json。
    REPORTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M")
    (REPORTS_DIR / f"{stamp}.md").write_text(report, encoding="utf-8")
    save_seen(collect_ids(report, fetched))
    print(f"\nsaved: reports/{stamp}.md  |  seen.json updated ({len(load_seen())} ids)")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Parse CLI arguments and dispatch to the requested subcommand."""
    # 解析命令行参数并分发到 check 或 seen 子命令。
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="Run one bounty scan.")
    check.add_argument(
        "--agent",
        default="bounty-radar",
        help="Configured agent id (default: bounty-radar).",
    )
    check.add_argument(
        "--config",
        default=None,
        help="Path to agents.json (default: project .openminion/agents.json).",
    )
    check.add_argument(
        "--fetch-only",
        action="store_true",
        help="Run the fetchers without a model (no OpenMinion needed).",
    )

    sub.add_parser("seen", help="Print the ids in seen.json.")
    args = parser.parse_args(argv)

    if args.command == "seen":
        print("\n".join(load_seen()))
        return 0
    if args.command == "check":
        return cmd_check(args.agent, args.config, args.fetch_only)
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
