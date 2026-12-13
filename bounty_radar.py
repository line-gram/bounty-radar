"""Bounty Radar — thin top-level CLI wrapper.

Delegates to `bounty_radar.cli` so both `python bounty_radar.py ...` and the
installed console script `bounty-radar ...` execute the exact same entry point.
"""

from __future__ import annotations

import sys
from pathlib import Path

# 保持直接以脚本方式运行 `python bounty_radar.py` 时的模块搜索路径兼容。
ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 复用包内 CLI 模块的实现，避免顶层脚本与包入口发生命名冲突。
from bounty_radar.cli import (  # noqa: E402
    REPORTS_DIR,
    SEEDED_SEEN,
    SEEN_PATH,
    cmd_check,
    cmd_fetch_only,
    collect_ids,
    load_seen,
    main,
    save_seen,
)

__all__ = [
    "ROOT",
    "REPORTS_DIR",
    "SEEDED_SEEN",
    "SEEN_PATH",
    "cmd_check",
    "cmd_fetch_only",
    "collect_ids",
    "load_seen",
    "main",
    "save_seen",
]


if __name__ == "__main__":
    raise SystemExit(main())
