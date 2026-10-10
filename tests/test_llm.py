"""llm.chat 真实协议路径：截断守卫 + finish_reason 透传。

背景（A1 验收发现）：thinking 模型可能在 max_tokens 内把 token 全部耗在
reasoning 上，HTTP 200 但 content 为空 → 旧代码静默落盘空洞笔记。
"""

import httpx
import pytest

from app.core.llm import LLM


def _stub_response(monkeypatch, payload):
    def fake_post(url, headers=None, json=None, timeout=None):
        return httpx.Response(200, json=payload, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)


def test_real_llm_truncated_empty_content_raises(monkeypatch):
    """finish=length 且 content 为空（token 全被 thinking 耗尽）必须显式抛错。"""
    _stub_response(monkeypatch, {
        "choices": [{"message": {"role": "assistant", "content": None,
                                 "reasoning_content": "thinking " * 1000},
                     "finish_reason": "length"}],
        "usage": {"completion_tokens": 8192, "reasoning_tokens": 8192},
    })
    llm = LLM("http://fake/v1", "k", "qwen3.8-27b")
    with pytest.raises(RuntimeError, match="截断"):
        llm.chat([{"role": "user", "content": "hi"}])


def test_real_llm_truncated_empty_with_tool_calls_ok(monkeypatch):
    """finish=length 但产出了工具调用 → 正常返回（调用链还能推进）。"""
    _stub_response(monkeypatch, {
        "choices": [{"message": {"role": "assistant", "content": None,
                                 "tool_calls": [{"function": {"name": "search", "arguments": "{}"}}]},
                     "finish_reason": "length"}],
        "usage": {},
    })
    llm = LLM("http://fake/v1", "k", "qwen3.8-27b")
    res = llm.chat([{"role": "user", "content": "hi"}])
    assert res.tool_calls and res.tool_calls[0].name == "search"


def test_real_llm_truncated_with_content_ok(monkeypatch):
    """finish=length 但有部分可见内容 → 照实返回（部分 > 失败，由调用方决定是否重试）。"""
    _stub_response(monkeypatch, {
        "choices": [{"message": {"role": "assistant", "content": "部分可见内容"},
                     "finish_reason": "length"}],
        "usage": {},
    })
    llm = LLM("http://fake/v1", "k", "qwen3.8-27b")
    res = llm.chat([{"role": "user", "content": "hi"}])
    assert res.content == "部分可见内容"
    assert res.finish_reason == "length"


def test_real_llm_normal_stop(monkeypatch):
    _stub_response(monkeypatch, {
        "choices": [{"message": {"role": "assistant", "content": "正常回答"},
                     "finish_reason": "stop"}],
        "usage": {},
    })
    llm = LLM("http://fake/v1", "k", "qwen3.8-27b")
    res = llm.chat([{"role": "user", "content": "hi"}])
    assert res.content == "正常回答"
    assert res.finish_reason == "stop"
