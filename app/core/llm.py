"""LLM clients: OpenAI-compatible (strong / cheap), Antigravity (`agy`) CLI & MockLLM.

- Mock 模式：KB_LLM_STRONG_BASE_URL 为空或模型名以 "mock" 开头时启用。
  Mock 依据系统提示中的 "# agent: NAME" 标记返回确定性输出，
  保证无 API key 时全链路可跑通、可测试。
- agy 模式：BASE_URL 设为 "agy"（或 "agy:/path/to/agy"）时通过本机 `agy` CLI
  的 headless stream-json 通道完成纯文本生成，复用 Antigravity 登录态与企业网关。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from app.config import settings

log = logging.getLogger("kb.llm")

_AGY_SETTINGS = json.dumps(
    {"toolPermission": "strict", "allowNonWorkspaceAccess": False, "notifications": False},
    separators=(",", ":"),
)
_AGY_PREAMBLE = (
    "你现在运行在纯文本生成模式（知识库后台子任务）。"
    "不要调用任何工具、不要读写文件、不要执行命令、不要输出额外开场白或元说明。"
    "请严格按照 <system_instructions> 的要求（含输出格式、JSON/Markdown 标记与语言）直接给出最终回答。"
)
_AGY_PERMANENT_ERR_MARKERS = (
    "invalid model",
    "not recognized",
    "authentication",
    "not logged in",
    "unauthorized",
    "unauthenticated",
    "forbidden",
    "unknown flag",
)


@dataclass
class ToolCall:
    name: str
    args: dict


@dataclass
class LLMResult:
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict = field(default_factory=dict)
    finish_reason: str | None = None


def _is_agy_base_url(base_url: str) -> bool:
    low = (base_url or "").strip().lower()
    return low in ("agy", "agy:", "agy://", "antigravity") or low.startswith("agy:")


def _resolve_agy_bin(base_url: str) -> str:
    """定位本机 agy 可执行文件：显式 agy:<path> → AGY_BIN → PATH → 常见用户安装目录。"""
    raw = (base_url or "").strip()
    explicit = ""
    if raw.lower().startswith("agy:"):
        tail = raw[4:]
        if tail.startswith("//"):
            tail = tail[2:]
        explicit = tail.strip()
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    elif env_bin := (os.environ.get("AGY_BIN") or "").strip():
        candidates.append(env_bin)
    else:
        if found := shutil.which("agy"):
            return found
        home = Path.home()
        candidates.extend([
            str(home / ".local" / "bin" / "agy"),
            str(home / ".antigravity" / "bin" / "agy"),
        ])
    for cand in candidates:
        p = Path(cand).expanduser()
        if p.is_file() and os.access(p, os.X_OK):
            return str(p)
        if found := shutil.which(cand):
            return found
    raise FileNotFoundError(
        "未找到 agy CLI 可执行文件；请确认已安装 agy，或通过 AGY_BIN / KB_LLM_*_BASE_URL=agy:/path/to/agy 指定路径"
    )


def _format_agy_prompt(messages: list[dict]) -> str:
    """将 OpenAI 风格的 messages 列表序列化为给 agy headless 模式的单一纯文本 prompt。"""
    systems: list[str] = []
    turns: list[tuple[str, str]] = []
    for m in messages:
        role = str(m.get("role") or "user").strip().lower()
        content = m.get("content")
        if isinstance(content, str):
            text = content
        elif content is None:
            text = ""
        else:
            text = json.dumps(content, ensure_ascii=False)
        if role == "system":
            if text.strip():
                systems.append(text.strip())
        else:
            turns.append((role, text))
    parts = [_AGY_PREAMBLE]
    if systems:
        parts.append("<system_instructions>\n" + "\n\n".join(systems) + "\n</system_instructions>")
    if len(turns) == 1 and turns[0][0] == "user":
        parts.append("<user_input>\n" + turns[0][1] + "\n</user_input>")
    elif turns:
        conv = "\n".join(f'<turn role="{role}">\n{text}\n</turn>' for role, text in turns)
        parts.append("<conversation>\n" + conv + "\n</conversation>\n请基于以上对话直接回复最后一条 user 消息。")
    return "\n\n".join(parts)


def _parse_agy_stream(stdout: str) -> dict | None:
    """解析 agy --output-format stream-json 的 NDJSON 输出，提取最终 result 对象。"""
    result_obj: dict | None = None
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("event") == "result" and isinstance(obj.get("result"), dict):
            result_obj = obj["result"]
    return result_obj


def _normalize_agy_usage(raw: dict | None) -> dict:
    if not isinstance(raw, dict) or not raw:
        return {}
    out = dict(raw)
    if "input_tokens" in raw and "prompt_tokens" not in out:
        out["prompt_tokens"] = raw["input_tokens"]
    if "output_tokens" in raw and "completion_tokens" not in out:
        out["completion_tokens"] = raw["output_tokens"]
    if "thinking_tokens" in raw and "reasoning_tokens" not in out:
        out["reasoning_tokens"] = raw["thinking_tokens"]
    return out


def _is_permanent_agy_error(msg: str) -> bool:
    low = (msg or "").lower()
    return any(marker in low for marker in _AGY_PERMANENT_ERR_MARKERS)


class LLM:
    def __init__(self, base_url: str, api_key: str, model: str):
        self.base_url = (base_url or "").strip().rstrip("/")
        self.api_key = api_key
        self.model = model

    @property
    def is_mock(self) -> bool:
        return not self.base_url or self.model.lower().startswith("mock")

    @property
    def is_agy(self) -> bool:
        return _is_agy_base_url(self.base_url) and not self.model.lower().startswith("mock")

    @property
    def mode(self) -> str:
        if self.is_mock:
            return "mock"
        if self.is_agy:
            return "agy"
        return "api"

    def chat(
        self,
        messages: list[dict],
        tools: list[dict] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 8192,
    ) -> LLMResult:
        if self.is_mock:
            return MockLLM.run(messages, tools)
        if self.is_agy:
            return self._chat_agy(messages, tools)
        body: dict = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            # 网关(new-api)对非流式请求的上游超时是 120s：thinking 模型的
            # 大 prompt 请求（笔记生成/研究综述）思考+生成常超 120s，整包等待
            # 必被掐断报 500 "do request failed"。流式下 chunk 持续到达即保活，
            # 实测 234s 的笔记生成请求流式可正常完成（2026-10-25 定位实证）。
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        url = f"{self.base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {self.api_key}"}
        data: dict | None = None
        # 最多 3 次尝试：5xx / 网络层瞬时错误（含流中断）按 1.5s 递增退避重试；4xx 客户端错误直接抛出
        for attempt in range(3):
            try:
                data = self._post_stream(body, headers, url)
                break
            except httpx.HTTPStatusError as e:
                if (e.response.status_code if e.response is not None else 0) >= 500 and attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise
            except httpx.TransportError:
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise
        if data is None:  # 不可达：循环内要么 break 要么 raise
            raise RuntimeError("LLM 请求失败")
        try:
            choice = data["choices"][0]
            msg = choice["message"]
        except (KeyError, IndexError, TypeError, AttributeError, ValueError) as e:
            log.error("llm malformed response: %s", str(data)[:300])
            raise RuntimeError("LLM 返回了无法解析的响应") from e
        tcs = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function", {})
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            tcs.append(ToolCall(name=fn.get("name", ""), args=args))
        content = msg.get("content")
        finish = choice.get("finish_reason")
        # 截断守卫：token 预算被 thinking 耗尽时 content 为空，
        # 静默返回会让调用方落盘空洞笔记/空答案（A1 验收实证），必须显式失败
        if finish == "length" and not content and not tcs:
            usage = data.get("usage") or {}
            log.error(
                "llm output truncated with empty content: finish=%s usage=%s", finish, usage)
            raise RuntimeError(
                "LLM 输出被截断且无可见内容（thinking 耗尽了 token 预算），请增大 max_tokens 或精简输入")
        return LLMResult(content=content, tool_calls=tcs,
                         usage=data.get("usage") or {}, finish_reason=finish)

    def _post_stream(self, body: dict, headers: dict, url: str) -> dict:
        """流式 POST 并聚合成与非流式一致的响应结构（content / tool_calls / usage / finish_reason）。"""
        content_parts: list[str] = []
        tool_parts: dict[int, dict] = {}
        finish: str | None = None
        usage: dict = {}
        # read 超时=两个 chunk 之间的最大间隔（上游持续出 token 就不会触发）
        with httpx.Client(timeout=httpx.Timeout(600.0, connect=10.0)) as client, client.stream("POST", url, headers=headers, json=body) as r:
            r.raise_for_status()
            for line in r.iter_lines():
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                payload = line[len("data:"):].strip()
                if not payload or payload == "[DONE]":
                    continue
                try:
                    d = json.loads(payload)
                except json.JSONDecodeError:
                    continue
                if d.get("usage"):
                    usage = d["usage"]
                choices = d.get("choices") or []
                if not choices:
                    continue
                ch = choices[0]
                if ch.get("finish_reason"):
                    finish = ch["finish_reason"]
                delta = ch.get("delta") or {}
                if delta.get("content"):
                    content_parts.append(delta["content"])
                for tc in delta.get("tool_calls") or []:
                    slot = tool_parts.setdefault(tc.get("index", 0), {"name": "", "arguments": ""})
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] += fn["name"]
                    if fn.get("arguments"):
                        slot["arguments"] += fn["arguments"]
        if not content_parts and not tool_parts and finish is None:
            raise RuntimeError("LLM 流式响应为空")
        tool_calls = [
            {"id": f"call_{i}", "function": {"name": v["name"], "arguments": v["arguments"] or "{}"}}
            for i, v in sorted(tool_parts.items())
        ]
        return {
            "choices": [{"message": {"content": "".join(content_parts) or None,
                                     "tool_calls": tool_calls or None},
                         "finish_reason": finish}],
            "usage": usage,
        }

    def _chat_agy(self, messages: list[dict], tools: list[dict] | None) -> LLMResult:
        """通过本机 `agy` CLI headless stream-json 通道完成单次纯文本生成。"""
        if tools:
            raise NotImplementedError("agy CLI 后端暂不支持 OpenAI tools 函数调用")
        agy_bin = _resolve_agy_bin(self.base_url)
        prompt = _format_agy_prompt(messages)
        payload = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"
        cmd = [
            agy_bin,
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--disable-slash-commands",
            "--print-timeout", "10m",
            "--settings", _AGY_SETTINGS,
        ]
        if self.model:
            cmd.extend(["--model", self.model])

        last_err = ""
        for attempt in range(3):
            try:
                with tempfile.TemporaryDirectory(prefix="kb-agy-") as tmpdir:
                    proc = subprocess.run(
                        cmd,
                        input=payload,
                        cwd=tmpdir,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=620,
                    )
            except subprocess.TimeoutExpired as e:
                last_err = "agy CLI 调用超时"
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise RuntimeError(last_err) from e

            res_obj = _parse_agy_stream(proc.stdout)
            if res_obj is not None:
                status = str(res_obj.get("status") or "").upper()
                if status == "SUCCESS":
                    text = str(res_obj.get("response") or "")
                    if text.strip():
                        return LLMResult(
                            content=text.rstrip("\n"),
                            tool_calls=[],
                            usage=_normalize_agy_usage(res_obj.get("usage")),
                            finish_reason=str(res_obj.get("finished_reason") or "stop"),
                        )
                    last_err = "agy CLI 返回内容为空"
                else:
                    last_err = str(
                        res_obj.get("error") or proc.stderr or f"agy status={status or 'UNKNOWN'}"
                    ).strip()
            else:
                last_err = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()

            if _is_permanent_agy_error(last_err) or attempt >= 2:
                log.error("agy cli failed (model=%s, rc=%s): %s", self.model, proc.returncode, last_err[:300])
                raise RuntimeError(f"agy CLI 调用失败：{last_err[:500]}")
            time.sleep(1.5 * (attempt + 1))

        raise RuntimeError(f"agy CLI 调用失败：{last_err[:500]}")


def _agent_name(messages: list[dict]) -> str:
    for m in messages:
        if m.get("role") == "system":
            m2 = re.search(r"# agent:\s*(\w+)", m.get("content") or "")
            if m2:
                return m2.group(1)
    return "GENERIC"


def _last_user(messages: list[dict]) -> str:
    for m in reversed(messages):
        if m.get("role") == "user":
            return m.get("content") or ""
    return ""


class MockLLM:
    """确定性 mock：按 agent 标记返回合法（含工具调用）的输出。"""

    @staticmethod
    def run(messages: list[dict], tools: list[dict] | None) -> LLMResult:
        agent = _agent_name(messages)
        user = _last_user(messages)

        if agent == "NOTE_WRITER":
            return LLMResult(content=_mock_note(user))
        if agent == "SECTION_WRITER":
            return LLMResult(content=_mock_section(user))
        if agent == "CLASSIFY_NAME":
            return LLMResult(content=json.dumps({"names": _mock_names(user)}, ensure_ascii=False))
        if agent == "CLASSIFY_ASSIGN":
            return LLMResult(content=json.dumps({"category": _mock_assign(user)}, ensure_ascii=False))
        if agent == "TLDR":
            return LLMResult(content=_mock_tldr(user))
        if agent == "PROFILE_SUMMARY":
            return LLMResult(content=json.dumps({
                "keywords": _mock_profile_keywords(user),
                "summary": "（mock）画像基于论文标题与摘要生成。",
            }, ensure_ascii=False))
        if agent == "WHY_YOU":
            return LLMResult(content=_mock_why_you(user))
        if agent == "PAPER_QA":
            return LLMResult(content=_mock_paper_qa(messages, user))
        if agent == "MERGE":
            return LLMResult(content=_mock_merge(user))
        if agent == "LINT":
            return LLMResult(content=json.dumps({"findings": []}, ensure_ascii=False))
        if agent == "CONTRADICTION":
            return LLMResult(content=json.dumps({"contradictions": []}, ensure_ascii=False))
        if agent == "COMPILATION":
            return LLMResult(content=f"# 编译视图（mock）\n\n基于主题「{user[:80]}」生成的 Wiki 页。\n")
        if agent == "VERSION_DIFF":
            return LLMResult(content="（mock）v2 变更：摘要补充了实验细节，方法部分无实质变化。")
        if agent == "TRANSLATE":
            m = re.search(r'"term"\s*:\s*"([^"]+)"', user)
            return LLMResult(content=json.dumps({"translation": f"{m.group(1)}（译）"}, ensure_ascii=False) if m else json.dumps({"translation": ""}))
        return LLMResult(content=f"(mock {agent}) 已处理：{user[:80]}")


# ---------- mock helpers ----------

def _mock_note(user: str) -> str:
    segs = re.findall(r"SEQ=(\S+?)\|SID=(\S+?)\|T=(.+?)(?:\n|$)", user)
    bullets = "\n".join(
        f"- 要点 {i+1}：{t.strip()[:120]}" for i, (seq, sid, t) in enumerate(segs[:8])
    ) or "- （mock）未提供源片段"
    tm = re.search(r"TITLE:\s*(.+)", user)
    title = tm.group(1).strip() if tm else "笔记（mock）"
    terms = (
        "| 术语 | 说明 |\n|---|---|\n"
        + "\n".join(f"| {t.strip()[:40]} | （mock 释义） |" for _, _, t in segs[:3])
        or "| （mock） | （mock） |"
    )
    return f"""<!-- auto:begin:overview -->
{title}：（mock 生成的概括）本文/本材料围绕该主题展开，核心内容见下方要点。
<!-- auto:end:overview -->

<!-- auto:begin:points -->
{bullets}
<!-- auto:end:points -->

<!-- auto:begin:method -->
（mock）按原文结构组织：引言 → 主体 → 结论。
<!-- auto:end:method -->

<!-- auto:begin:results -->
（mock）结论以原文为准。
<!-- auto:end:results -->

<!-- auto:begin:terms -->
{terms}
<!-- auto:end:terms -->

<!-- auto:begin:connections -->
（mock）无。
<!-- auto:end:connections -->

<!-- auto:begin:open_questions -->
1. （mock）待补充。
<!-- auto:end:open_questions -->
"""


def _mock_section(user: str) -> str:
    m = re.search(r"KEY:\s*(\w+)", user)
    key = m.group(1) if m else "overview"
    segs = re.findall(r"SEQ=(\S+?)\|SID=(\S+?)\|T=(.+?)(?:\n|$)", user)
    label = {
        "overview": "（mock 概述）",
        "points": "\n".join(f"- 要点 {i+1}：{t.strip()[:80]}" for i, (seq, sid, t) in enumerate(segs[:5])) or "- （mock）",
        "method": "（mock 方法）",
        "results": "（mock 结论）",
        "terms": "| 术语 | 说明 |\n|---|---|\n| （mock） | （mock） |",
        "connections": "（mock 联系）",
        "open_questions": "1. （mock 待补充）",
    }.get(key, "（mock）")
    return label


def _mock_names(user: str) -> list[str]:
    try:
        payload = json.loads(user)
        return payload.get("names", [f"主题{i+1}" for i in range(len(payload.get("clusters", [])))])
    except json.JSONDecodeError:
        return ["主题A", "主题B"]


def _mock_assign(user: str) -> str:
    m = re.search(r"CANDIDATES:\s*(.+)", user)
    cands = [c.strip() for c in (m.group(1).split(",") if m else ["未分类"])]
    return cands[0] if cands else "未分类"


def _mock_tldr(user: str) -> str:
    m = re.search(r"ABSTRACT:\s*(.+?)(?:\n|$)", user, re.DOTALL)
    text = (m.group(1).strip() if m else user)[:200]
    return f"（mock TL;DR）{text}"


def _mock_profile_keywords(user: str) -> list[str]:
    text = " ".join(" ".join(x) for x in re.findall(r"TITLE:\s*(.+)|ABSTRACT:\s*(.+)", user))
    return [w for w in re.findall(r"[a-zA-Z]{4,}|[\u4e00-\u9fff]{2,4}", text.lower())[:12]]


def _mock_why_you(user: str) -> str:
    m = re.search(r"NOTES:\s*(.+?)(?:\n|$)", user)
    notes = (m.group(1) if m else "库内笔记").split(",")[:3]
    return f"（mock）与你库内的 {len(notes)} 篇笔记相关：{', '.join(n.strip() for n in notes if n.strip())}。"


def _mock_paper_qa(messages: list[dict], user: str) -> str:
    # 首条 user 消息是论文信息块（含 TITLE:），最后一条 user 消息是当前问题
    turn = max(1, sum(1 for m in messages if m.get("role") == "user") - 1)
    ctx = next((m.get("content") or "" for m in messages if "TITLE:" in (m.get("content") or "")), "")
    t = re.search(r"TITLE:\s*(.+)", ctx)
    q = user.strip().splitlines()[-1][:50] if user.strip() else ""
    return f"（mock 论文问答 · 第{turn}轮）关于「{t.group(1).strip()[:40] if t else '该论文'}」：{q}"


def _mock_merge(user: str) -> str:
    ours = re.search(r"OURS:\n(.*?)(?=\nTHEIRS:)", user, re.DOTALL)
    theirs = re.search(r"THEIRS:\n(.*?)\n?END", user, re.DOTALL)
    o = ours.group(1).strip() if ours else ""
    t = theirs.group(1).strip() if theirs else ""
    if not t:
        return o
    if not o:
        return t
    if o == t:
        return o
    return f"{o}\n\n---\n\n{t}"


_cached: dict[str, LLM] = {}


def get_strong() -> LLM:
    key = "strong"
    if key not in _cached:
        _cached[key] = LLM(settings.llm_strong_base_url, settings.llm_strong_api_key, settings.llm_strong_model)
    return _cached[key]


def get_cheap() -> LLM:
    key = "cheap"
    if key not in _cached:
        s = settings
        # 廉价档未配置时回退到强模型端点
        if s.llm_cheap_base_url:
            _cached[key] = LLM(s.llm_cheap_base_url, s.llm_cheap_api_key, s.llm_cheap_model)
        else:
            _cached[key] = LLM(s.llm_strong_base_url, s.llm_strong_api_key, s.llm_strong_model)
    return _cached[key]


def is_mock_mode() -> bool:
    return get_strong().is_mock


def mode() -> str:
    return get_strong().mode
