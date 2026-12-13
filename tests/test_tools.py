"""针对 bounty_radar.tools 修复路径的离线单元测试（全部网络调用均已 mock）。"""

from __future__ import annotations

import json
import subprocess
import urllib.error

import pytest

from bounty_radar import tools


def test_get_json_reraises_http_error_without_curl_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 _get_json 遇到 HTTPError 时直接抛出，不再误走 curl 回退分支。"""
    curl_called = False

    def fake_urlopen(*args, **kwargs):
        # 模拟服务端返回 HTTP 401 未授权错误。
        raise urllib.error.HTTPError(
            url="https://example.test/api",
            code=401,
            msg="Unauthorized",
            hdrs=None,
            fp=None,
        )

    def fake_curl(*args, **kwargs):
        # 若回退到 curl 则标记失败。
        nonlocal curl_called
        curl_called = True
        return {"error": "Unauthorized"}

    monkeypatch.setattr(tools.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(tools, "_get_json_curl", fake_curl)

    with pytest.raises(urllib.error.HTTPError) as exc_info:
        tools._get_json("https://example.test/api")

    assert exc_info.value.code == 401
    assert curl_called is False


def test_get_json_falls_back_to_curl_on_url_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 _get_json 在非 HTTP 的普通 URLError 时仍正常回退到 _get_json_curl。"""

    def fake_urlopen(*args, **kwargs):
        # 模拟普通网络连接失败（非 HTTPError）。
        raise urllib.error.URLError("connection reset")

    def fake_curl(url, headers=None):
        # 模拟 curl 回退成功返回 JSON。
        return {"ok": True, "url": url}

    monkeypatch.setattr(tools.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(tools, "_get_json_curl", fake_curl)

    result = tools._get_json("https://example.test/data")
    assert result == {"ok": True, "url": "https://example.test/data"}


def test_get_json_curl_uses_fail_flag_and_raises_on_http_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 _get_json_curl 必须携带 -f 参数，并在非零退出码时抛出 URLError。"""
    captured_cmd: list[str] = []

    def fake_run(cmd, **kwargs):
        # 记录传入的 curl 命令，并模拟 HTTP 401 导致 curl -f 返回退出码 22。
        captured_cmd.extend(cmd)
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=22,
            stdout='{"error": "Unauthorized"}',
            stderr="curl: (22) The requested URL returned error: 401",
        )

    monkeypatch.setattr(tools.subprocess, "run", fake_run)

    with pytest.raises(urllib.error.URLError, match="curl failed \\(22\\)"):
        tools._get_json_curl("https://example.test/protected")

    assert "-f" in captured_cmd


def test_fetch_superteam_reports_http_error_as_skipped(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证 fetch_superteam 遇到 HTTP 401 时返回 skipped 说明，而非静默空列表。"""
    monkeypatch.setenv("SUPERTEAM_API_KEY", "dummy-test-key-value")

    def fake_get_json(url, headers=None):
        # 模拟 Superteam 接口鉴权失败返回 HTTP 401。
        raise urllib.error.HTTPError(
            url=url,
            code=401,
            msg="Unauthorized",
            hdrs=None,
            fp=None,
        )

    monkeypatch.setattr(tools, "_get_json", fake_get_json)

    res = tools.fetch_superteam()
    assert isinstance(res, dict)
    assert res["source"] == "superteam"
    assert res["skipped"] is True
    assert "HTTP 401" in res["reason"]


@pytest.mark.parametrize(
    "exc",
    [
        urllib.error.URLError("dns lookup failed"),
        TimeoutError("timed out"),
        subprocess.TimeoutExpired(cmd=["curl"], timeout=25),
        json.JSONDecodeError("Expecting value", "not-json", 0),
        FileNotFoundError("curl not installed"),
    ],
)
def test_fetch_superteam_protects_against_runtime_fetch_errors(
    monkeypatch: pytest.MonkeyPatch,
    exc: Exception,
) -> None:
    """验证 fetch_superteam 遇到网络、超时、JSON 解析或缺少 curl 异常时优雅降级且不泄漏密钥。"""
    dummy_key = "dummy-superteam-secret-123"
    monkeypatch.setenv("SUPERTEAM_API_KEY", dummy_key)

    def fake_get_json(url, headers=None):
        # 模拟各类非 HTTPError 的请求或解析异常。
        raise exc

    monkeypatch.setattr(tools, "_get_json", fake_get_json)

    res = tools.fetch_superteam()
    assert isinstance(res, dict)
    assert res["source"] == "superteam"
    assert res["skipped"] is True
    assert dummy_key not in res["reason"]


def test_fetch_superteam_skips_when_api_key_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """验证未设置 SUPERTEAM_API_KEY 时直接跳过，不触发任何网络调用。"""
    monkeypatch.delenv("SUPERTEAM_API_KEY", raising=False)

    def fail_if_called(*args, **kwargs):
        # 断言无密钥时不会发起网络请求。
        raise AssertionError("network should not be called without SUPERTEAM_API_KEY")

    monkeypatch.setattr(tools, "_get_json", fail_if_called)

    res = tools.fetch_superteam()
    assert isinstance(res, dict)
    assert res["skipped"] is True
