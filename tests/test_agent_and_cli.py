"""针对 Agent 失败保护、CLI 状态保护与包入口的离线单元测试。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from openminion import ProviderError, TurnTimeoutError

import bounty_radar
from bounty_radar import agent as agent_mod
from bounty_radar import cli


class _FakeAgent:
    """用于替代真实 OpenMinion Agent 的离线上下文管理器桩对象。"""

    def __init__(self, outcome: object) -> None:
        # outcome 可以是模拟返回对象，也可以是待抛出的异常实例。
        self._outcome = outcome

    def __enter__(self) -> _FakeAgent:
        # 进入 with 上下文直接返回自身。
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        # 不吞掉上下文内部抛出的异常。
        return False

    def run(self, prompt: str) -> object:
        # 根据预设结果抛出异常或返回伪造的 AgentRunResult。
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


def test_run_scan_rejects_non_completed_run_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证当 AgentRunResult.run_state 非 completed 时，run_scan 抛出 RuntimeError。"""
    fake_result = SimpleNamespace(
        text="# Normal looking text",
        session_id="bounty-radar-daily",
        run_state="failed",
        raw={},
    )
    monkeypatch.setattr(agent_mod, "Agent", lambda **kwargs: _FakeAgent(fake_result))

    with pytest.raises(RuntimeError, match="run_state=failed"):
        agent_mod.run_scan(seen_ids=["seed-1"])


@pytest.mark.parametrize(
    "bad_text",
    [
        "",
        "   \n  ",
        "bounty-radar: I could not safely update the task conditions. Please restate the current task.",
        "bounty-radar: [act] closure judgment unavailable; turn marked unverified and stopped.",
        "## ⚠️ Live scan failed — no new bounties could be confirmed",
        "Report body\n<session_work_summary>internal</session_work_summary>\n<confident_complete>true</confident_complete>",
    ],
)
def test_run_scan_rejects_invalid_or_unverified_texts(
    monkeypatch: pytest.MonkeyPatch,
    bad_text: str,
) -> None:
    """验证 clarify 失败、closure judge 未验证、全源失败及内部标签泄漏文本均会被拦截。"""
    fake_result = SimpleNamespace(
        text=bad_text,
        session_id="bounty-radar-daily",
        run_state="completed",
        raw={},
    )
    monkeypatch.setattr(agent_mod, "Agent", lambda **kwargs: _FakeAgent(fake_result))

    with pytest.raises(RuntimeError):
        agent_mod.run_scan(seen_ids=[])


@pytest.mark.parametrize(
    "exc",
    [
        ProviderError("mock provider failure", code="provider_down"),
        TurnTimeoutError("turn timed out after 90s"),
    ],
)
def test_run_scan_wraps_provider_and_timeout_errors(
    monkeypatch: pytest.MonkeyPatch,
    exc: Exception,
) -> None:
    """验证 ProviderError 与 TurnTimeoutError 都会被统一捕获并转换为 RuntimeError。"""
    monkeypatch.setattr(agent_mod, "Agent", lambda **kwargs: _FakeAgent(exc))

    with pytest.raises(RuntimeError):
        agent_mod.run_scan(seen_ids=[])


def test_run_scan_returns_clean_completed_report(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 run_state 为 completed 且内容合法时，run_scan 正常返回报告与 session_id。"""
    fake_result = SimpleNamespace(
        text="## New and worth entering\n- Example Bounty ($500)\n",
        session_id="bounty-radar-daily",
        run_state="completed",
        raw={},
    )
    monkeypatch.setattr(agent_mod, "Agent", lambda **kwargs: _FakeAgent(fake_result))

    report, session_id = agent_mod.run_scan(seen_ids=["seed-1"])
    assert "Example Bounty" in report
    assert session_id == "bounty-radar-daily"


def test_cmd_check_failed_run_does_not_write_report_or_update_seen(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """验证 Agent 扫描失败时，cmd_check 返回非零、不生成 reports 文件且不污染 seen.json。"""
    reports_dir = tmp_path / "reports"
    seen_path = tmp_path / "seen.json"
    initial_seen = ["already-entered-1"]
    seen_path.write_text(json.dumps(initial_seen), encoding="utf-8")

    monkeypatch.setattr(cli, "REPORTS_DIR", reports_dir)
    monkeypatch.setattr(cli, "SEEN_PATH", seen_path)
    monkeypatch.setattr(cli, "fetch_makefun", lambda: [{"id": "new-makefun-1"}])
    monkeypatch.setattr(cli, "fetch_dorahacks", lambda: [{"id": "new-dora-1"}])
    monkeypatch.setattr(cli, "fetch_superteam", lambda: [{"id": "new-st-1"}])

    def fake_run_scan(**kwargs):
        # 模拟模型运行失败或校验未通过。
        raise RuntimeError("agent returned an invalid or unverified response")

    monkeypatch.setattr(agent_mod, "run_scan", fake_run_scan)

    rc = cli.cmd_check(agent_id="bounty-radar", config_path=None, fetch_only=False)

    assert rc == 1
    assert not reports_dir.exists()
    assert json.loads(seen_path.read_text(encoding="utf-8")) == initial_seen


def test_cmd_check_protects_fetch_superteam_exception_and_saves_on_success(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """验证 cmd_check 对 fetch_superteam 异常有保护，且仅在扫描成功后写入报告并更新 seen.json。"""
    reports_dir = tmp_path / "reports"
    seen_path = tmp_path / "seen.json"
    seen_path.write_text(json.dumps(["seed-1"]), encoding="utf-8")

    monkeypatch.setattr(cli, "REPORTS_DIR", reports_dir)
    monkeypatch.setattr(cli, "SEEN_PATH", seen_path)
    monkeypatch.setattr(cli, "fetch_makefun", lambda: [{"id": "mf-new"}])
    monkeypatch.setattr(cli, "fetch_dorahacks", lambda: [{"id": "dh-new"}])

    def failing_superteam():
        # 模拟 fetch_superteam 抛出未预期异常，验证 cmd_check 不会在启动 Agent 前崩溃。
        raise RuntimeError("unexpected superteam failure")

    monkeypatch.setattr(cli, "fetch_superteam", failing_superteam)
    monkeypatch.setattr(
        agent_mod,
        "run_scan",
        lambda **kwargs: ("## New and worth entering\n- mf-new", "bounty-radar-daily"),
    )

    rc = cli.cmd_check(agent_id="bounty-radar", config_path=None, fetch_only=False)

    assert rc == 0
    saved_reports = list(reports_dir.glob("*.md"))
    assert len(saved_reports) == 1
    assert "mf-new" in saved_reports[0].read_text(encoding="utf-8")
    updated_seen = json.loads(seen_path.read_text(encoding="utf-8"))
    assert updated_seen == ["dh-new", "mf-new", "seed-1"]


def test_package_console_entry_point_exports_main(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """验证包顶层与 CLI 模块均正确导出 main，且可正常执行 seen 子命令。"""
    assert callable(bounty_radar.main)
    assert bounty_radar.main is cli.main

    seen_path = tmp_path / "seen.json"
    seen_path.write_text(json.dumps(["alpha", "beta"]), encoding="utf-8")
    monkeypatch.setattr(cli, "SEEN_PATH", seen_path)

    rc = bounty_radar.main(["seen"])
    captured = capsys.readouterr()
    assert rc == 0
    assert captured.out.strip().splitlines() == ["alpha", "beta"]
