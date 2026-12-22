"""agy CLI 后端单元测试：模式判定、prompt 组装、二进制定位、stream-json 解析与重试策略。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from app.config import settings
from app.core import llm as llm_mod
from app.core.llm import LLM, _format_agy_prompt, _resolve_agy_bin


def _ndjson(*objs: dict) -> str:
    return "\n".join(json.dumps(o, ensure_ascii=False) for o in objs) + "\n"


def test_llm_mode_and_flags(monkeypatch):
    assert LLM("", "", "").mode == "mock"
    assert LLM("agy", "", "mock-test").mode == "mock"
    assert not LLM("agy", "", "mock-test").is_agy

    for url in ("agy", "AGY", "agy://", "antigravity", "agy:/usr/local/bin/agy"):
        client = LLM(url, "", "gemini-4-neon-high")
        assert client.is_agy
        assert not client.is_mock
        assert client.mode == "agy"

    api_client = LLM("http://fake/v1", "sk-test", "qwen3.8-27b")
    assert not api_client.is_agy
    assert not api_client.is_mock
    assert api_client.mode == "api"

    monkeypatch.setattr(settings, "llm_strong_base_url", "agy")
    monkeypatch.setattr(settings, "llm_strong_model", "gemini-4-neon-high")
    llm_mod._cached = {}
    assert llm_mod.mode() == "agy"
    assert not llm_mod.is_mock_mode()


def test_format_agy_prompt_single_and_multiturn():
    single = _format_agy_prompt([
        {"role": "system", "content": "只输出 JSON"},
        {"role": "user", "content": "请总结论文"},
    ])
    assert "<system_instructions>\n只输出 JSON\n</system_instructions>" in single
    assert "<user_input>\n请总结论文\n</user_input>" in single
    assert "<conversation>" not in single

    multi = _format_agy_prompt([
        {"role": "system", "content": "论文问答助手"},
        {"role": "user", "content": "TITLE: Test Paper"},
        {"role": "assistant", "content": "好的，请提问"},
        {"role": "user", "content": "核心贡献是什么？"},
    ])
    assert "<conversation>" in multi
    assert '<turn role="assistant">\n好的，请提问\n</turn>' in multi
    assert '<turn role="user">\n核心贡献是什么？\n</turn>' in multi


def test_resolve_agy_bin(tmp_path: Path, monkeypatch):
    fake_bin = tmp_path / "fake-agy"
    fake_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_bin.chmod(0o755)

    assert _resolve_agy_bin(f"agy:{fake_bin}") == str(fake_bin)
    assert _resolve_agy_bin(f"agy://{fake_bin}") == str(fake_bin)

    monkeypatch.setenv("AGY_BIN", str(fake_bin))
    assert _resolve_agy_bin("agy") == str(fake_bin)

    monkeypatch.delenv("AGY_BIN", raising=False)
    monkeypatch.setattr("app.core.llm.shutil.which", lambda _name: None)
    monkeypatch.setattr("app.core.llm.Path.home", lambda: tmp_path / "empty-home")
    with pytest.raises(FileNotFoundError, match="未找到 agy CLI"):
        _resolve_agy_bin("agy")


def test_agy_chat_success_and_usage_normalization(monkeypatch):
    captured: dict = {}

    def fake_run(cmd, **kwargs):
        captured["cmd"] = cmd
        captured["input"] = kwargs["input"]
        captured["cwd"] = kwargs["cwd"]
        assert list(Path(kwargs["cwd"]).iterdir()) == []
        stdout = (
            "non-json diagnostic line\n"
            + _ndjson(
                {"event": "init", "init": {"model": "gemini-helium-medium"}},
                {
                    "event": "result",
                    "result": {
                        "status": "SUCCESS",
                        "response": "测试输出\n",
                        "usage": {
                            "input_tokens": 120,
                            "output_tokens": 30,
                            "thinking_tokens": 12,
                            "total_tokens": 150,
                        },
                    },
                },
            )
        )
        return subprocess.CompletedProcess(cmd, 0, stdout=stdout, stderr="")

    monkeypatch.setattr("app.core.llm._resolve_agy_bin", lambda _u: "/mock/bin/agy")
    monkeypatch.setattr("app.core.llm.subprocess.run", fake_run)

    res = LLM("agy", "", "gemini-helium-medium").chat([
        {"role": "system", "content": "输出纯中文"},
        {"role": "user", "content": "你好"},
    ])
    assert res.content == "测试输出"
    assert res.finish_reason == "stop"
    assert res.tool_calls == []
    assert res.usage["prompt_tokens"] == 120
    assert res.usage["completion_tokens"] == 30
    assert res.usage["reasoning_tokens"] == 12
    assert res.usage["total_tokens"] == 150

    assert captured["cmd"][0] == "/mock/bin/agy"
    assert "--disable-slash-commands" in captured["cmd"]
    assert "--model" in captured["cmd"]
    assert captured["cmd"][captured["cmd"].index("--model") + 1] == "gemini-helium-medium"
    sent = json.loads(captured["input"])
    assert sent["event"] == "user"
    assert "输出纯中文" in sent["message"]["content"]
    assert "你好" in sent["message"]["content"]


def test_agy_chat_retries_transient_error_then_succeeds(monkeypatch):
    calls = {"n": 0}

    def fake_run(cmd, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return subprocess.CompletedProcess(
                cmd,
                1,
                stdout=_ndjson({"event": "result", "result": {"status": "ERROR", "error": "upstream timeout"}}),
                stderr="",
            )
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=_ndjson({"event": "result", "result": {"status": "SUCCESS", "response": "恢复成功\n"}}),
            stderr="",
        )

    monkeypatch.setattr("app.core.llm._resolve_agy_bin", lambda _u: "/mock/bin/agy")
    monkeypatch.setattr("app.core.llm.subprocess.run", fake_run)
    monkeypatch.setattr("app.core.llm.time.sleep", lambda _s: None)

    res = LLM("agy", "", "gemini-4-neon-high").chat([{"role": "user", "content": "ping"}])
    assert calls["n"] == 2
    assert res.content == "恢复成功"


def test_agy_chat_permanent_error_fails_fast(monkeypatch):
    calls = {"n": 0}

    def fake_run(cmd, **kwargs):
        calls["n"] += 1
        return subprocess.CompletedProcess(
            cmd,
            1,
            stdout=_ndjson({
                "event": "result",
                "result": {
                    "status": "ERROR",
                    "error": 'invalid model selection: model "bad" is not recognized',
                },
            }),
            stderr="",
        )

    monkeypatch.setattr("app.core.llm._resolve_agy_bin", lambda _u: "/mock/bin/agy")
    monkeypatch.setattr("app.core.llm.subprocess.run", fake_run)
    monkeypatch.setattr("app.core.llm.time.sleep", lambda _s: None)

    with pytest.raises(RuntimeError, match="agy CLI 调用失败"):
        LLM("agy", "", "bad").chat([{"role": "user", "content": "ping"}])
    assert calls["n"] == 1


def test_agy_chat_empty_response_raises(monkeypatch):
    calls = {"n": 0}

    def fake_run(cmd, **kwargs):
        calls["n"] += 1
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=_ndjson({"event": "result", "result": {"status": "SUCCESS", "response": "   \n"}}),
            stderr="",
        )

    monkeypatch.setattr("app.core.llm._resolve_agy_bin", lambda _u: "/mock/bin/agy")
    monkeypatch.setattr("app.core.llm.subprocess.run", fake_run)
    monkeypatch.setattr("app.core.llm.time.sleep", lambda _s: None)

    with pytest.raises(RuntimeError, match="内容为空"):
        LLM("agy", "", "gemini-helium-medium").chat([{"role": "user", "content": "ping"}])
    assert calls["n"] == 3


def test_agy_chat_tools_not_implemented():
    client = LLM("agy", "", "gemini-4-neon-high")
    with pytest.raises(NotImplementedError):
        client.chat(
            [{"role": "user", "content": "hi"}],
            tools=[{"type": "function", "function": {"name": "foo"}}],
        )
