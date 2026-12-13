"""Bounty Radar — a bounty-tracking agent built with OpenMinion 0.1."""

# 从打包后的 CLI 模块导出 main 入口函数，确保 `pip install .` 后
# `bounty-radar` 命令以及 `from bounty_radar import main` 均能正常调用。
from bounty_radar.cli import main

__version__ = "0.1.0"
__all__ = ["__version__", "main"]
