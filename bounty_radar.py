"""Bounty Radar — command-line entry point.

Usage:
  python bounty_radar.py check [--agent bounty-radar] [--config .openminion/agents.json]
      Run one scan through the OpenMinion Agent, print the Markdown report,
      save it to reports/<timestamp>.md, and record the reported bounty ids
      in seen.json so they are not re-reported next time.

  python bounty_radar.py check --fetch-only
      Run the three data fetchers WITHOUT a model (no OpenMinion import).
      Prints the raw lists. Useful to verify the data layer and to demo the
      pipeline when no model backend is configured.

  python bounty_radar.py seen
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

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from bounty_radar.tools import (  # noqa: E402
    fetch_dorahacks,
    fetch_makefun,
    fetch_superteam,
)

SEEN_PATH = ROOT / "seen.json"
REPORTS_DIR = ROOT / "reports"

# Bounties the user already entered (from the make.fun daily watch), so the
# agent never re-reports them. Kept here as the initial seed for seen.json.
SEEDED_SEEN = [
    "token-radar-01",  # Token Radar, submitted 2026-11-29
    "rubiks-cube-solver-01-run-20261129",  # Rubik's v2, submitted 2026-11-30
    "tiny-spreadsheet-01-run-20261201",  # Tiny Spreadsheet, entered 2026-12-02
]


def load_seen() -> list[str]:
    if SEEN_PATH.exists():
        try:
            data = json.loads(SEEN_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [str(x) for x in data]
        except (json.JSONDecodeError, OSError):
            pass
    return list(SEEDED_SEEN)


def save_seen(ids: list[str]) -> None:
    merged = sorted(set(load_seen()) | {str(i) for i in ids if i})
    SEEN_PATH.write_text(json.dumps(merged, indent=2), encoding="utf-8")


def collect_ids(report_text: str, fetched: list[dict]) -> list[str]:
    """Ids to mark as seen: every bounty id the fetchers returned that the
    report mentions, plus the ones already seen. Conservative: mark all
    fetched ids, so a re-run only surfaces genuinely new arrivals."""
    return [str(it.get("id")) for it in fetched if it.get("id")]


def cmd_fetch_only() -> int:
    """Run the fetchers without a model and print the raw lists."""
    print("== make.fun (open + free) ==")
    try:
        mf = fetch_makefun()
        print(f"  {len(mf)} items")
        for it in mf:
            print(f"  - {it['title']} | ${it['prize_usd']} | {it['deadline']} | {it['url']}")
    except Exception as exc:  # noqa: BLE001 - CLI reports, never crashes
        print(f"  FAILED: {exc}")

    print("== dorahacks (open, featured) ==")
    try:
        dh = fetch_dorahacks()
        print(f"  {len(dh)} items")
        for it in dh:
            print(f"  - {it['title']} | {it['prize_usd']} {it['prize_token']} | {it['deadline']} | {it['url']}")
    except Exception as exc:  # noqa: BLE001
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
    return 0


def cmd_check(agent_id: str, config_path: str | None, fetch_only: bool) -> int:
    if fetch_only:
        return cmd_fetch_only()

    # Imported here (not at module top) so --fetch-only never needs the SDK.
    from bounty_radar.agent import run_scan

    seen = load_seen()
    # Fetch once here so the seen-store can be updated even if the model
    # call fails after the tools ran; the agent itself re-fetches via tools.
    fetched: list[dict] = []
    for fn in (fetch_makefun, fetch_dorahacks):
        try:
            fetched.extend(fn())
        except Exception:  # noqa: BLE001 - best effort; the agent reports it
            pass
    st = fetch_superteam()
    if isinstance(st, list):
        fetched.extend(st)

    try:
        report, session_id = run_scan(
            seen_ids=seen,
            config_path=config_path,
            agent_id=agent_id,
        )
    except RuntimeError as exc:
        print(f"scan failed: {exc}", file=sys.stderr)
        print("Tip: run `python bounty_radar.py check --fetch-only` to verify "
              "the data layer, and check the provider config (README.md).",
              file=sys.stderr)
        return 1

    print(report)
    print(f"\n(session: {session_id})")

    REPORTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d-%H%M")
    (REPORTS_DIR / f"{stamp}.md").write_text(report, encoding="utf-8")
    save_seen(collect_ids(report, fetched))
    print(f"\nsaved: reports/{stamp}.md  |  seen.json updated ({len(load_seen())} ids)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    check = sub.add_parser("check", help="Run one bounty scan.")
    check.add_argument("--agent", default="bounty-radar",
                       help="Configured agent id (default: bounty-radar).")
    check.add_argument("--config", default=None,
                       help="Path to agents.json (default: project .openminion/agents.json).")
    check.add_argument("--fetch-only", action="store_true",
                       help="Run the fetchers without a model (no OpenMinion needed).")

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
