"""KB ↔ SuperARIS / ARIS 桥接 CLI（kb-research）。

将接入本仓库的 third_party/aris 与 third_party/superaris 子树和本知识库 MCP Server 打通：
- init <project>     : 在 projects/<project>/ 创建课题目录，写入 Claude/Codex 项目级 `kb` MCP 配置与协作指引；
- start <project>    : 自动绑定 SUPERARIS_ARIS_REPO=third_party/aris 并启动 SuperARIS；
- doctor [project]   : 校验 ARIS 子树、SuperARIS 包、KB MCP 握手与课题配置完整性；
- list               : 列出 projects/ 下的课题目录及接入状态；
- superaris [args..] : 自动绑定 SUPERARIS_ARIS_REPO 后透传给 superaris CLI（如 brief/board/usage/向导）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_KB_BLOCK_BEGIN = "<!-- Agentic KB integration: begin -->"
_KB_BLOCK_END = "<!-- Agentic KB integration: end -->"
_TOML_BLOCK_BEGIN = "# <!-- agentic-kb mcp: begin -->"
_TOML_BLOCK_END = "# <!-- agentic-kb mcp: end -->"
_INSTRUCTION_FILES = ("CLAUDE.md", "AGENTS.md", "GEMINI.md")
_VALID_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


@dataclass(frozen=True)
class KbEnvConfig:
    repo_root: Path
    data_dir: Path
    writable: bool
    token: str | None


def repo_root(start: Path | None = None) -> Path:
    """定位知识库仓库根目录（包含 app/mcp.py）。"""
    cur = (start or Path(__file__).resolve().parent.parent).resolve()
    for candidate in (cur, *cur.parents):
        if (candidate / "app" / "mcp.py").is_file():
            return candidate
    raise FileNotFoundError(f"未在 {cur} 及其父目录找到 app/mcp.py")


def aris_repo(root: Path | None = None) -> Path:
    return (root or repo_root()) / "third_party" / "aris"


def superaris_repo(root: Path | None = None) -> Path:
    return (root or repo_root()) / "third_party" / "superaris"


def projects_root(root: Path | None = None) -> Path:
    return (root or repo_root()) / "projects"


def resolve_project_dir(target: str, root: Path | None = None) -> Path:
    """将课题名解析到 projects/<name>，或兼容直接传入路径。"""
    raw = target.strip()
    if not raw:
        raise ValueError("课题名或目录不能为空")
    base = root or repo_root()
    if "/" not in raw and "\\" not in raw and raw not in (".", ".."):
        if not _VALID_SLUG_RE.fullmatch(raw):
            raise ValueError(f"课题名 {raw!r} 不合法：仅允许字母、数字、点、下划线、连字符，且不能以符号开头")
        return (projects_root(base) / raw).resolve()
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = Path.cwd() / p
    return p.resolve()


def _parse_env_file(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        values[key] = val
    return values


def read_kb_env(root: Path | None = None) -> KbEnvConfig:
    """读取 KB .env（与 Paseo 插件 hook 规则一致，环境变量优先覆盖）。"""
    base = (root or repo_root()).resolve()
    file_env = _parse_env_file(base / ".env")

    def pick(key: str, default: str = "") -> str:
        if key in os.environ:
            return os.environ[key].strip()
        return file_env.get(key, default).strip()

    raw_writable = pick("KB_MCP_WRITABLE", "false").lower()
    writable = raw_writable in ("1", "true", "yes", "on")
    token_raw = pick("KB_MCP_TOKEN", "")
    token = token_raw if (writable and token_raw) else None
    raw_data = pick("KB_DATA_DIR", "data") or "data"
    data_path = Path(raw_data).expanduser()
    if not data_path.is_absolute():
        data_path = base / data_path
    return KbEnvConfig(repo_root=base, data_dir=data_path.resolve(), writable=writable, token=token)


def build_kb_mcp_spec(cfg: KbEnvConfig, *, include_token: bool = True) -> dict[str, Any]:
    """构造标准 stdio MCP Server 定义，支持从任意课题目录直接拉起本仓库 app.mcp。"""
    env: dict[str, str] = {
        "PYTHONPATH": str(cfg.repo_root),
        "KB_DATA_DIR": str(cfg.data_dir),
    }
    if include_token and cfg.token:
        env["KB_MCP_TOKEN"] = cfg.token
    return {
        "type": "stdio",
        "command": "uv",
        "args": ["--directory", str(cfg.repo_root), "run", "python", "-m", "app.mcp"],
        "env": env,
    }


def _upsert_mcp_json(project: Path, cfg: KbEnvConfig) -> Path:
    mcp_path = project / ".mcp.json"
    data: dict[str, Any] = {}
    if mcp_path.is_file():
        raw = mcp_path.read_text(encoding="utf-8").strip()
        if raw:
            loaded = json.loads(raw)
            if not isinstance(loaded, dict):
                raise ValueError(f"{mcp_path} 根结构不是 JSON 对象")
            data = loaded
    servers = data.get("mcpServers")
    if servers is None:
        servers = {}
        data["mcpServers"] = servers
    elif not isinstance(servers, dict):
        raise ValueError(f"{mcp_path} 中 mcpServers 不是 JSON 对象")
    servers["kb"] = build_kb_mcp_spec(cfg, include_token=True)
    mcp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return mcp_path


def _render_codex_toml_block(cfg: KbEnvConfig) -> str:
    spec = build_kb_mcp_spec(cfg, include_token=True)
    args_toml = ", ".join(json.dumps(item, ensure_ascii=False) for item in spec["args"])
    lines = [
        _TOML_BLOCK_BEGIN,
        "# Managed by `kb-research init`. Re-run `kb-research init` to refresh paths/token.",
        "[mcp_servers.kb]",
        f'command = {json.dumps(spec["command"], ensure_ascii=False)}',
        f"args = [{args_toml}]",
        "",
        "[mcp_servers.kb.env]",
    ]
    for k, v in spec["env"].items():
        lines.append(f"{k} = {json.dumps(v, ensure_ascii=False)}")
    lines.append(_TOML_BLOCK_END)
    return "\n".join(lines)


def _upsert_codex_toml(project: Path, cfg: KbEnvConfig) -> tuple[Path, str]:
    codex_dir = project / ".codex"
    codex_dir.mkdir(parents=True, exist_ok=True)
    toml_path = codex_dir / "config.toml"
    block = _render_codex_toml_block(cfg)
    existing = toml_path.read_text(encoding="utf-8") if toml_path.is_file() else ""

    if _TOML_BLOCK_BEGIN in existing and _TOML_BLOCK_END in existing:
        pattern = re.escape(_TOML_BLOCK_BEGIN) + r".*?" + re.escape(_TOML_BLOCK_END)
        updated, count = re.subn(pattern, lambda _: block, existing, count=1, flags=re.DOTALL)
        if count != 1:
            raise ValueError(f"{toml_path} 中 agentic-kb 管理块标记异常")
        if updated != existing:
            toml_path.write_text(updated, encoding="utf-8")
        return toml_path, "updated"

    if re.search(r"(?m)^\s*\[mcp_servers\.kb(?:\]|\.)", existing):
        return toml_path, "kept_manual"

    prefix = existing.rstrip() + "\n\n" if existing.strip() else ""
    toml_path.write_text(prefix + block + "\n", encoding="utf-8")
    return toml_path, "created"


def _render_kb_integration_doc(project: Path, cfg: KbEnvConfig, title: str) -> str:
    mode = "读写模式（KB_MCP_WRITABLE=1）" if cfg.writable else "只读模式（如需入库/写笔记，请在 KB 仓库 .env 设置 KB_MCP_WRITABLE=1）"
    sample_spec = build_kb_mcp_spec(cfg, include_token=False)
    if cfg.token:
        sample_spec["env"]["KB_MCP_TOKEN"] = "<from KB repo .env>"
    sample_json = json.dumps({"mcpServers": {"kb": sample_spec}}, ensure_ascii=False, indent=2)
    return f"""# Agentic Knowledge Base 接入指南（{title}）

本课题位于 Agentic Knowledge Base 仓库的集中课题目录，已与个人知识库 MCP Server（`kb`）打通。

- **知识库仓库**：`{cfg.repo_root}`
- **知识库数据目录**：`{cfg.data_dir}`
- **当前权限模式**：{mode}
- **课题目录**：`{project}`

## 协作约定（适用于 ARIS / SuperARIS 全部角色）

1. **文献调研与构思优先查 KB（`/research-lit`、`/idea-creator`、`/novelty-check`）**
   - 先调用 `kb_search`、`kb_list_sources`、`kb_list_categories`、`kb_latest_digest` 检索个人长期积累的论文与笔记；
   - 使用 `kb_read_note` 读取结构化笔记，使用 `kb_read_segment` 核验原文精确段落与页码。
2. **新发现的高价值论文同步入库 KB**
   - 外部检索发现与本课题高度相关的论文时，调用 `kb_ingest_file`（支持 `arxiv_id`、`url` 或本地 PDF `path` 三选一）入库；
   - 入库为后台任务，用 `kb_job_status` 查询完成状态与返回的 `source_id` / `note_id`（重复内容会自动去重返回 `duplicate_of`）。
3. **论文写作优先复用 KB 规范化 BibTeX（`/paper-write`、`/citation-audit`）**
   - 引用库内已有论文时，优先调用 `kb_get_bibtex(source_id=...)` 获取经 pybtex 校验的条目，降低引用幻觉。
4. **研究阶段成果按需沉淀回 KB**
   - 重要文献综述、实验结论或方法总结可调用 `kb_create_note(title=..., note_type="research", content=...)` 写回 KB 长期保存；
   - 修改已有笔记时遵循 KB 规则：仅更新 AI 区可用 `kb_update_section`，绝不破坏用户手写区。

## 其他客户端（如 Antigravity / 全局 MCP）配置参考

Claude Code（`.mcp.json`）与 Codex CLI（`.codex/config.toml`）已由 `kb-research init` 自动写入课题目录；如在外部客户端手动注册 `kb` MCP，可参考：

```json
{sample_json}
```
"""


def _render_instruction_block() -> str:
    return "\n".join(
        [
            _KB_BLOCK_BEGIN,
            "## Personal Knowledge Base (`kb` MCP)",
            "",
            "This project is connected to the local **Agentic Knowledge Base** via the `kb` MCP server.",
            "Before running external literature searches or drafting citations, read [KB_INTEGRATION.md](KB_INTEGRATION.md) and follow:",
            "1. **Search KB first**: use `kb_search`, `kb_list_sources`, `kb_read_note`, and `kb_read_segment` "
            "during `/research-lit`, `/idea-creator`, and `/novelty-check`.",
            "2. **Ingest valuable new papers**: call `kb_ingest_file` (supports `arxiv_id`, `url`, or local `path`) and check `kb_job_status`.",
            "3. **Reuse verified BibTeX**: prefer `kb_get_bibtex` during `/paper-write` and `/citation-audit`.",
            "4. **Persist findings**: write durable literature surveys or research conclusions back via `kb_create_note` (`note_type=\"research\"`).",
            _KB_BLOCK_END,
        ]
    )


def _upsert_instruction_file(path: Path) -> str:
    block = _render_instruction_block()
    existing = path.read_text(encoding="utf-8") if path.is_file() else ""
    c_begin = existing.count(_KB_BLOCK_BEGIN)
    c_end = existing.count(_KB_BLOCK_END)
    if c_begin != c_end or c_begin > 1:
        raise ValueError(f"{path} 中 Agentic KB 标记块不配对或重复")
    if c_begin == 1:
        pattern = re.escape(_KB_BLOCK_BEGIN) + r".*?" + re.escape(_KB_BLOCK_END)
        updated, replaced = re.subn(pattern, lambda _: block, existing, count=1, flags=re.DOTALL)
        if replaced != 1:
            raise ValueError(f"{path} 中 Agentic KB 标记块顺序异常")
        if updated != existing:
            path.write_text(updated, encoding="utf-8")
        return "updated"
    prefix = existing.rstrip() + "\n\n" if existing.strip() else ""
    path.write_text(prefix + block + "\n", encoding="utf-8")
    return "created"


def init_project(target: str, *, title: str = "", root: Path | None = None) -> dict[str, Any]:
    """初始化课题目录并写入 KB MCP 配置与 ARIS 角色指引。"""
    base = (root or repo_root()).resolve()
    cfg = read_kb_env(base)
    project = resolve_project_dir(target, base)
    project.mkdir(parents=True, exist_ok=True)
    proj_title = title.strip() or project.name

    mcp_json = _upsert_mcp_json(project, cfg)
    codex_toml, codex_status = _upsert_codex_toml(project, cfg)

    doc_path = project / "KB_INTEGRATION.md"
    doc_path.write_text(_render_kb_integration_doc(project, cfg, proj_title), encoding="utf-8")

    instructions: dict[str, str] = {}
    for filename in _INSTRUCTION_FILES:
        instructions[filename] = _upsert_instruction_file(project / filename)

    return {
        "project": str(project),
        "title": proj_title,
        "aris_repo": str(aris_repo(base)),
        "writable": cfg.writable,
        "mcp_json": str(mcp_json),
        "codex_toml": str(codex_toml),
        "codex_status": codex_status,
        "integration_doc": str(doc_path),
        "instructions": instructions,
    }


def list_projects(root: Path | None = None) -> list[dict[str, Any]]:
    base = (root or repo_root()).resolve()
    p_root = projects_root(base)
    if not p_root.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for child in sorted(p_root.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or child.name.startswith("."):
            continue
        rows.append(
            {
                "name": child.name,
                "path": str(child),
                "kb_mcp_ready": (child / ".mcp.json").is_file() and (child / "KB_INTEGRATION.md").is_file(),
                "superaris_bound": (child / ".aris" / "workbench" / "launch.json").is_file(),
                "has_research_wiki": (child / "research-wiki").is_dir(),
            }
        )
    return rows


def probe_kb_mcp(cfg: KbEnvConfig, timeout_s: float = 20.0) -> dict[str, Any]:
    """以真实 stdio 子进程冒烟测试 app.mcp 的 initialize 与 tools/list。"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(cfg.repo_root)
    env["KB_DATA_DIR"] = str(cfg.data_dir)
    env["KB_MCP_WRITABLE"] = "1" if cfg.writable else "0"
    if cfg.token:
        env["KB_MCP_TOKEN"] = cfg.token
    else:
        env.pop("KB_MCP_TOKEN", None)

    init_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "kb-research-doctor", "version": "0.1"},
        },
    }
    requests = (
        json.dumps(init_payload)
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        + "\n"
    )
    proc = subprocess.run(
        [sys.executable, "-m", "app.mcp"],
        input=requests,
        text=True,
        capture_output=True,
        cwd=str(cfg.repo_root),
        env=env,
        timeout=timeout_s,
        check=False,
    )
    if proc.returncode != 0:
        return {"ok": False, "error": f"app.mcp 退出码 {proc.returncode}: {proc.stderr.strip()[-400:]}"}

    responses: dict[int, dict[str, Any]] = {}
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(msg, dict) and isinstance(msg.get("id"), int):
            responses[msg["id"]] = msg

    init_resp = responses.get(1, {}).get("result")
    tools_resp = responses.get(2, {}).get("result")
    if not isinstance(init_resp, dict) or not isinstance(tools_resp, dict):
        return {"ok": False, "error": f"MCP 响应不完整: stdout={proc.stdout[:300]!r} stderr={proc.stderr[:300]!r}"}

    tool_names = [t.get("name", "") for t in tools_resp.get("tools", []) if isinstance(t, dict)]
    has_write = "kb_ingest_file" in tool_names and "kb_create_note" in tool_names
    return {
        "ok": "kb_search" in tool_names and (has_write == cfg.writable),
        "server": init_resp.get("serverInfo", {}),
        "tool_count": len(tool_names),
        "writable_active": has_write,
        "expected_writable": cfg.writable,
        "has_kb_search": "kb_search" in tool_names,
        "has_kb_ingest_file": "kb_ingest_file" in tool_names,
    }


def run_doctor(target: str | None = None, *, root: Path | None = None) -> dict[str, Any]:
    """检查 ARIS/SuperARIS 子树、KB MCP 握手以及（可选）目标课题接入状态。"""
    base = (root or repo_root()).resolve()
    cfg = read_kb_env(base)
    checks: list[dict[str, Any]] = []

    # 1. SuperARIS 包检查
    try:
        import superaris
        from superaris import dependencies as sa_deps

        sa_file = Path(superaris.__file__).resolve()
        in_subtree = sa_file.is_relative_to(superaris_repo(base).resolve())
        checks.append(
            {
                "name": "superaris_package",
                "ok": True,
                "detail": f"已加载 {sa_file}（{'来自 third_party/superaris 子树' if in_subtree else '非子树路径'}）",
            }
        )
    except Exception as e:
        sa_deps = None
        checks.append({"name": "superaris_package", "ok": False, "detail": f"无法导入 superaris: {e}"})

    # 2. ARIS 子树校验
    a_dir = aris_repo(base)
    if sa_deps is not None:
        try:
            validated = sa_deps._validate_repo(a_dir)
            checks.append({"name": "aris_subtree", "ok": True, "detail": f"校验通过: {validated}"})
        except Exception as e:
            checks.append({"name": "aris_subtree", "ok": False, "detail": str(e)})
    else:
        checks.append({"name": "aris_subtree", "ok": a_dir.is_dir(), "detail": str(a_dir)})

    # 3. KB 环境配置
    checks.append(
        {
            "name": "kb_env",
            "ok": True,
            "detail": (
                f"data_dir={cfg.data_dir}, writable={cfg.writable}, "
                f"token={'configured' if cfg.token else 'none'}"
            ),
        }
    )

    # 4. KB MCP 实时握手检查
    try:
        probe = probe_kb_mcp(cfg)
        if probe["ok"]:
            mode_label = "读写" if probe["writable_active"] else "只读"
            checks.append(
                {
                    "name": "kb_mcp_handshake",
                    "ok": True,
                    "detail": f"MCP 握手正常（{mode_label}模式，暴露 {probe['tool_count']} 个工具）",
                }
            )
        else:
            checks.append({"name": "kb_mcp_handshake", "ok": False, "detail": json.dumps(probe, ensure_ascii=False)})
    except Exception as e:
        checks.append({"name": "kb_mcp_handshake", "ok": False, "detail": f"MCP 探测失败: {e}"})

    # 5. 目标课题检查（可选）
    project_path: Path | None = None
    if target:
        project_path = resolve_project_dir(target, base)
        if not project_path.is_dir():
            checks.append({"name": "project_dir", "ok": False, "detail": f"目录不存在（请先运行 kb-research init {target}）: {project_path}"})
        else:
            checks.append({"name": "project_dir", "ok": True, "detail": str(project_path)})
            # .mcp.json
            mcp_file = project_path / ".mcp.json"
            mcp_ok = False
            mcp_detail = "缺失 .mcp.json"
            if mcp_file.is_file():
                try:
                    parsed = json.loads(mcp_file.read_text(encoding="utf-8"))
                    kb_entry = parsed.get("mcpServers", {}).get("kb")
                    if isinstance(kb_entry, dict) and kb_entry.get("command"):
                        mcp_ok = True
                        mcp_detail = f"已配置 kb MCP ({mcp_file})"
                    else:
                        mcp_detail = ".mcp.json 缺少 mcpServers.kb"
                except Exception as e:
                    mcp_detail = f".mcp.json 解析失败: {e}"
            checks.append({"name": "project_mcp_json", "ok": mcp_ok, "detail": mcp_detail})

            # .codex/config.toml
            toml_file = project_path / ".codex" / "config.toml"
            toml_ok = toml_file.is_file() and "[mcp_servers.kb]" in toml_file.read_text(encoding="utf-8")
            checks.append(
                {
                    "name": "project_codex_toml",
                    "ok": toml_ok,
                    "detail": f"已配置 [mcp_servers.kb] ({toml_file})" if toml_ok else f"缺少 [mcp_servers.kb]: {toml_file}",
                }
            )

            # KB_INTEGRATION.md & 指令文件
            doc_ok = (project_path / "KB_INTEGRATION.md").is_file()
            missing_inst = [
                name
                for name in _INSTRUCTION_FILES
                if not (project_path / name).is_file()
                or _KB_BLOCK_BEGIN not in (project_path / name).read_text(encoding="utf-8")
            ]
            checks.append(
                {
                    "name": "project_instructions",
                    "ok": doc_ok and not missing_inst,
                    "detail": (
                        "KB_INTEGRATION.md 与 CLAUDE/AGENTS/GEMINI 指引块均已就绪"
                        if (doc_ok and not missing_inst)
                        else f"缺失指引: doc={doc_ok}, missing_blocks={missing_inst}"
                    ),
                }
            )

    return {
        "ok": all(c["ok"] for c in checks),
        "repo_root": str(base),
        "project": str(project_path) if project_path else None,
        "checks": checks,
    }


def _invoke_superaris(superaris_args: list[str], *, root: Path | None = None) -> int:
    """设置默认 SUPERARIS_ARIS_REPO 并调用子树内的 superaris.cli.main。"""
    base = (root or repo_root()).resolve()
    a_dir = aris_repo(base)
    prev = os.environ.get("SUPERARIS_ARIS_REPO")
    injected = False
    if not prev and "--aris-repo" not in superaris_args and a_dir.is_dir():
        os.environ["SUPERARIS_ARIS_REPO"] = str(a_dir)
        injected = True
    try:
        from superaris.cli import main as superaris_main

        return int(superaris_main(superaris_args))
    finally:
        if injected:
            os.environ.pop("SUPERARIS_ARIS_REPO", None)


def _start_command(args: argparse.Namespace, passthrough: list[str], root: Path) -> int:
    project = resolve_project_dir(args.project, root)
    if not project.is_dir():
        if args.init:
            info = init_project(args.project, root=root)
            print(f"已初始化课题目录: {info['project']}", file=sys.stderr)
        else:
            print(
                f"错误：课题目录不存在：{project}\n"
                f"请先运行 `uv run kb-research init {args.project}`，或追加 `--init` 自动初始化。",
                file=sys.stderr,
            )
            return 2
    elif not (project / ".mcp.json").is_file():
        print(
            f"提示：{project} 尚未写入 .mcp.json，建议先运行 `uv run kb-research init {args.project}` 以注入 KB MCP。",
            file=sys.stderr,
        )
    # 去掉 argparse 保留的前导 '--'
    extra = passthrough[1:] if passthrough and passthrough[0] == "--" else passthrough
    return _invoke_superaris(["start", str(project), *extra], root=root)


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    root = repo_root()

    # 快捷透传：kb-research superaris [任意 superaris 参数，含 -h/--help]
    if raw and raw[0] == "superaris":
        extra = raw[2:] if len(raw) >= 2 and raw[1] == "--" else raw[1:]
        return _invoke_superaris(extra, root=root)

    parser = argparse.ArgumentParser(
        prog="kb-research",
        description="Agentic Knowledge Base × SuperARIS / ARIS 课题管理与 MCP 桥接 CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="在 projects/<课题名>/ 创建课题目录并注入 KB MCP 与协作指引")
    p_init.add_argument("project", help="课题名（落在 projects/<课题名>/）或显式路径")
    p_init.add_argument("--title", default="", help="课题标题（默认使用目录名）")
    p_init.add_argument("--json", action="store_true", help="输出 JSON")

    p_start = sub.add_parser("start", help="自动绑定 third_party/aris 并启动 SuperARIS（其余参数原样透传）")
    p_start.add_argument("project", help="课题名（落在 projects/<课题名>/）或显式路径")
    p_start.add_argument("--init", action="store_true", help="目录不存在时自动先执行 init")

    p_doc = sub.add_parser("doctor", help="检查 ARIS/SuperARIS 子树、KB MCP 握手与课题配置")
    p_doc.add_argument("project", nargs="?", default=None, help="可选：要检查的课题名或路径")
    p_doc.add_argument("--json", action="store_true", help="输出 JSON")

    p_list = sub.add_parser("list", help="列出 projects/ 下的课题目录及打通状态")
    p_list.add_argument("--json", action="store_true", help="输出 JSON")

    sub.add_parser("superaris", help="自动绑定 third_party/aris 后透传任意命令给 superaris CLI（如 brief/board/向导）")

    # start 需要把未知 flags（如 --plan / --host / --preset）原样透传给 superaris
    try:
        if raw and raw[0] == "start":
            parsed, passthrough = parser.parse_known_args(raw)
            return _start_command(parsed, passthrough, root)

        parsed = parser.parse_args(raw)
        if parsed.command == "init":
            res = init_project(parsed.project, title=parsed.title, root=root)
            if parsed.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                mode = "读写" if res["writable"] else "只读（在 .env 设 KB_MCP_WRITABLE=1 可开启写入）"
                print(f"已初始化课题: {res['project']}")
                print(f"- KB MCP 模式 : {mode}")
                print(f"- Claude MCP  : {res['mcp_json']}")
                print(f"- Codex MCP   : {res['codex_toml']} ({res['codex_status']})")
                print(f"- 协作指南    : {res['integration_doc']}")
                print(f"- 下一步预览  : uv run kb-research start {parsed.project} --plan")
            return 0

        if parsed.command == "doctor":
            res = run_doctor(parsed.project, root=root)
            if parsed.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                for item in res["checks"]:
                    mark = "OK  " if item["ok"] else "FAIL"
                    print(f"[{mark}] {item['name']}: {item['detail']}")
            return 0 if res["ok"] else 1

        if parsed.command == "list":
            rows = list_projects(root=root)
            if parsed.json:
                print(json.dumps(rows, ensure_ascii=False, indent=2))
            elif not rows:
                print("projects/ 下暂无课题目录。运行 `uv run kb-research init <课题名>` 创建。")
            else:
                for row in rows:
                    flags = []
                    flags.append("kb-mcp" if row["kb_mcp_ready"] else "no-mcp")
                    if row["superaris_bound"]:
                        flags.append("superaris")
                    if row["has_research_wiki"]:
                        flags.append("wiki")
                    print(f"- {row['name']} ({', '.join(flags)}) -> {row['path']}")
            return 0
    except ValueError as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
