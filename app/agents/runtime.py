"""通用 agent 运行器：OpenAI 风格工具调用循环 + 预算 + 事件流 + 审计。

execute(name, args, ctx) -> (tool_result_str, final_result_or_None)
当 execute 返回非 None 的 final_result 时，循环立即结束并返回它。
"""

from __future__ import annotations

import json
import logging
import threading

from app.core import llm

log = logging.getLogger("kb.runtime")


def run(
    system: str,
    user: str,
    tools: list[dict],
    execute,
    max_turns: int = 12,
    cancel: threading.Event | None = None,
    on_event=None,
    ctx: dict | None = None,
    temperature: float = 0.2,
) -> dict:
    ctx = ctx or {}
    messages: list[dict] = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    tool_log: list[dict] = []

    def emit(ev: dict) -> None:
        if on_event:
            on_event(ev)

    for turn in range(max_turns):
        if cancel is not None and cancel.is_set():
            return {"answer": "", "steps": tool_log, "truncated": True, "cancelled": True}
        res = llm.get_strong().chat(messages, tools=tools, temperature=temperature)
        if not res.tool_calls:
            final = {"answer": (res.content or "").strip(), "steps": tool_log, "truncated": False}
            emit({"type": "answer", "content": final["answer"]})
            return final

        messages.append({
            "role": "assistant",
            "content": res.content,
            "tool_calls": [
                {"id": f"call_{turn}_{i}", "type": "function",
                 "function": {"name": tc.name, "arguments": json.dumps(tc.args, ensure_ascii=False)}}
                for i, tc in enumerate(res.tool_calls)
            ],
        })
        final_result = None
        for i, tc in enumerate(res.tool_calls):
            emit({"type": "tool_call", "turn": turn, "name": tc.name, "args": tc.args})
            try:
                result_str, final_result = execute(tc.name, tc.args, ctx)
            except Exception as e:
                # 工具异常回喂模型自愈（可换参数/换策略），不炸掉整个 agent 循环
                log.warning("tool %s failed: %s", tc.name, e)
                result_str = json.dumps({"error": f"{tc.name} 执行失败: {e}"}, ensure_ascii=False)
                final_result = None
            tool_log.append({"name": tc.name, "args": tc.args})
            emit({"type": "tool_result", "name": tc.name})
            messages.append({
                "role": "tool",
                "tool_call_id": f"call_{turn}_{i}",
                "name": tc.name,
                "content": result_str if isinstance(result_str, str) else json.dumps(result_str, ensure_ascii=False),
            })
            if final_result is not None:
                final_result["steps"] = tool_log
                final_result.setdefault("truncated", False)
                emit({"type": "final", "content": json.dumps(final_result, ensure_ascii=False)})
                return final_result
    # 预算用尽
    return {"answer": "（已达最大推理轮数，未得出最终结论）", "steps": tool_log, "truncated": True}
