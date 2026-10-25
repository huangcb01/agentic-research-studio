"""llm.chat 真实协议路径：截断守卫 + finish_reason 透传。

背景（A1 验收发现）：thinking 模型可能在 max_tokens 内把 token 全部耗在
reasoning 上，HTTP 200 但 content 为空 → 旧代码静默落盘空洞笔记。
"""

import json

import httpx
import pytest

from app.core.llm import LLM


def _sse_lines(payload: dict) -> list[str]:
    """把非流式响应 payload 转成等价的 SSE 行序列（供 _post_stream 聚合）。"""
    ch = payload["choices"][0]
    msg = ch["message"]
    objs = []
    if msg.get("content"):
        objs.append({"choices": [{"delta": {"content": msg["content"]}, "finish_reason": None}]})
    for i, tc in enumerate(msg.get("tool_calls") or []):
        objs.append({"choices": [{"delta": {"tool_calls": [
            {"index": i, "function": tc.get("function", {})}]}, "finish_reason": None}]})
    objs.append({"choices": [{"delta": {}, "finish_reason": ch.get("finish_reason")}]} )
    if payload.get("usage"):
        objs.append({"choices": [], "usage": payload["usage"]})
    return [f"data: {json.dumps(o, ensure_ascii=False)}" for o in objs] + ["data: [DONE]"]


class _FakeStreamResp:
    def __init__(self, lines, status=200):
        self._lines = lines
        self._status = status
        self._req = httpx.Request("POST", "http://fake/v1/chat/completions")
        self.request = self._req

    def raise_for_status(self):
        if self._status >= 400:
            raise httpx.HTTPStatusError(
                "err", request=self._req, response=httpx.Response(self._status, request=self._req))

    def iter_lines(self):
        yield from self._lines

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeClient:
    def __init__(self, lines, status=200):
        self._lines = lines
        self._status = status

    def stream(self, method, url, **kw):
        return _FakeStreamResp(self._lines, self._status)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _stub_response(monkeypatch, payload):
    lines = _sse_lines(payload)
    monkeypatch.setattr(httpx, "Client", lambda timeout=None: _FakeClient(lines, 200))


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
