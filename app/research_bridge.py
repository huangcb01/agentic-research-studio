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
import logging
import os
import re
import sqlite3
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_KB_BLOCK_BEGIN = "<!-- Agentic KB integration: begin -->"
_KB_BLOCK_END = "<!-- Agentic KB integration: end -->"
_TOML_BLOCK_BEGIN = "# <!-- agentic-kb mcp: begin -->"
_TOML_BLOCK_END = "# <!-- agentic-kb mcp: end -->"
_SEED_BLOCK_BEGIN = "<!-- Agentic KB seed note: begin -->"
_SEED_BLOCK_END = "<!-- Agentic KB seed note: end -->"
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
    research_skill = cfg.repo_root / ".agents" / "skills" / "ai-paper-research" / "SKILL.md"
    research_scripts = cfg.repo_root / ".agents" / "skills" / "ai-paper-research" / "scripts"
    aris_lit_skill = aris_repo(cfg.repo_root) / "skills" / "research-lit" / "SKILL.md"
    return f"""# Agentic Research Studio (ARS) 知识库接入指南（{title}）

本课题位于 Agentic Research Studio (ARS) 仓库的集中课题目录，已与个人知识库 MCP Server（`kb`）及统一调研内核打通。

- **知识库仓库**：`{cfg.repo_root}`
- **知识库数据目录**：`{cfg.data_dir}`
- **当前权限模式**：{mode}
- **课题目录**：`{project}`
- **统一调研 Skill**：`{research_skill}`（检索/去重/校验脚本目录：`{research_scripts}`）
- **ARIS 扩展调研 Skill**：`{aris_lit_skill}`（按需叠加 DeepXiv / Exa / Gemini 扩展源）

## 协作约定（适用于 ARIS / SuperARIS 全部角色）

1. **文献调研与构思优先查 KB 并复用统一调研内核（`/research`、`/research-lit`、`/idea-creator`、`/novelty-check`）**
   - 先读本课题 `RESEARCH_BRIEF.md` 与 `research-wiki/`，再调用 `kb_search`、`kb_list_sources`、`kb_list_categories`、`kb_latest_digest` 查已有论文与笔记；
   - 使用 `kb_read_note` 读取结构化笔记，使用 `kb_read_segment` 核验原文精确段落与页码；
   - 外部检索优先复用 `{research_scripts}` 下的可复现检索/去重/引用校验脚本，需要扩展源时可叠加 ARIS `research-lit`。
2. **新发现的高价值论文同步入库 KB**
   - 外部检索发现与本课题高度相关的论文时，调用 `kb_ingest_file`（支持 `arxiv_id`、`url` 或本地 PDF `path` 三选一）入库；
   - 入库为后台任务，用 `kb_job_status` 查询完成状态与返回的 `source_id` / `note_id`（重复内容会自动去重返回 `duplicate_of`）。
3. **论文写作优先复用 KB 规范化 BibTeX（`/paper-write`、`/citation-audit`）**
   - 引用库内已有论文时，优先调用 `kb_get_bibtex(source_id=...)` 获取经 pybtex 校验的条目，降低引用幻觉。
4. **调研与研究阶段成果双写沉淀（课题文档 + KB 笔记）**
   - 重要文献综述、实验结论或方法总结同步写入课题 `RESEARCH_BRIEF.md` / `research-wiki/query_pack.md`（供 ARIS 下游接棒）；
   - 同时调用 `kb_create_note(title=..., note_type="research", content=...)` 写回个人 KB 长期保存；
   - 修改已有 KB 笔记时遵循 KB 规则：仅更新 AI 区可用 `kb_update_section`，绝不破坏用户手写区。

## 其他客户端（如 Antigravity / 全局 MCP）配置参考

Claude Code（`.mcp.json`）与 Codex CLI（`.codex/config.toml`）已由 `kb-research init` 自动写入课题目录；如在外部客户端手动注册 `kb` MCP，可参考：

```json
{sample_json}
```
"""


def _render_instruction_block(repo_root_path: Path) -> str:
    research_skill = repo_root_path / ".agents" / "skills" / "ai-paper-research" / "SKILL.md"
    return "\n".join(
        [
            _KB_BLOCK_BEGIN,
            "## Personal Knowledge Base (`kb` MCP) & Unified Literature Research",
            "",
            "This project is connected to the local **Agentic Research Studio (ARS)** knowledge base via the `kb` MCP server.",
            "Before running external literature searches or drafting citations, read [KB_INTEGRATION.md](KB_INTEGRATION.md) and follow:",
            "1. **Search KB & reuse unified research kernel**: check `RESEARCH_BRIEF.md`, `research-wiki/`, "
            "and KB (`kb_search`, `kb_list_sources`, `kb_read_note`, `kb_read_segment`) first; "
            f"for literature review use `{research_skill}` (and its arXiv/OpenAlex/S2 scripts), "
            "optionally extending with ARIS `/research-lit` sources.",
            "2. **Ingest valuable new papers**: call `kb_ingest_file` (supports `arxiv_id`, `url`, or local `path`) and check `kb_job_status`.",
            "3. **Reuse verified BibTeX**: prefer `kb_get_bibtex` during `/paper-write` and `/citation-audit`.",
            "4. **Dual-write durable findings**: update project `RESEARCH_BRIEF.md` / `research-wiki/` for downstream ARIS roles "
            'AND persist surveys/conclusions back to KB via `kb_create_note` (`note_type="research"`).',
            _KB_BLOCK_END,
        ]
    )


def _upsert_instruction_file(path: Path, repo_root_path: Path) -> str:
    block = _render_instruction_block(repo_root_path)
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


def _strip_note_markup(raw_md: str) -> str:
    md = raw_md
    if md.startswith("---"):
        end = md.find("\n---", 3)
        if 0 < end < 2500:
            md = md[end + 4 :].lstrip("\n")
    md = re.sub(r"<!--.*?-->\s*", "", md, flags=re.S)
    return md.strip()


def _parse_source_ids(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x) for x in raw if x]
    if isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, list):
                return [str(x) for x in loaded if x]
        except json.JSONDecodeError as exc:
            logger.debug("解析笔记 source_ids 失败: %s", exc)
    return []


def _resolve_kb_db_path(cfg: KbEnvConfig) -> Path | None:
    """定位 KB SQLite 缓存库（规范路径 data/cache/kb.db，兼容旧 data/kb.db）。"""
    for candidate in (cfg.data_dir / "cache" / "kb.db", cfg.data_dir / "kb.db"):
        if candidate.is_file():
            return candidate
    return None


def list_kb_notes(
    *,
    query: str = "",
    limit: int = 60,
    root: Path | None = None,
) -> list[dict[str, Any]]:
    """读取个人知识库笔记列表（研究笔记优先置顶），用于新建课题关联立项。"""
    base = (root or repo_root()).resolve()
    cfg = read_kb_env(base)
    db_path = _resolve_kb_db_path(cfg)
    if db_path is None:
        return []

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(notes)").fetchall()}
        if not cols:
            return []
        has_type = "type" in cols
        has_source_ids = "source_ids" in cols
        select_type = "type" if has_type else "'note' AS type"
        select_sources = "source_ids" if has_source_ids else "'[]' AS source_ids"
        order_expr = (
            "CASE WHEN type = 'research' THEN 0 WHEN type = 'report' THEN 2 ELSE 1 END, updated_at DESC"
            if has_type
            else "updated_at DESC"
        )

        conds: list[str] = []
        params: list[Any] = []
        q_clean = query.strip()
        if q_clean:
            conds.append("title LIKE ?")
            params.append(f"%{q_clean}%")
        where_sql = f" WHERE {' AND '.join(conds)}" if conds else ""
        sql = (
            f"SELECT id, title, {select_type}, status, updated_at, md_path, {select_sources} "
            f"FROM notes{where_sql} ORDER BY {order_expr} LIMIT ?"
        )
        params.append(max(1, min(limit, 200)))
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()

    items: list[dict[str, Any]] = []
    for row in rows:
        src_ids = _parse_source_ids(row["source_ids"])
        items.append(
            {
                "id": str(row["id"]),
                "title": str(row["title"] or row["id"]),
                "type": str(row["type"] or "note"),
                "status": str(row["status"] or ""),
                "updated_at": str(row["updated_at"] or ""),
                "md_path": str(row["md_path"] or ""),
                "source_count": len(src_ids),
            }
        )
    return items


def _load_kb_note_for_seed(cfg: KbEnvConfig, note_id: str) -> dict[str, Any]:
    """从知识库 SQLite 与磁盘读取指定笔记及其关联论文列表，供立项灌入 RESEARCH_BRIEF.md。"""
    db_path = _resolve_kb_db_path(cfg)
    if db_path is None:
        raise ValueError(f"知识库数据库不存在：{cfg.data_dir / 'cache' / 'kb.db'}")

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(notes)").fetchall()}
        select_type = "type" if "type" in cols else "'note' AS type"
        select_sources = "source_ids" if "source_ids" in cols else "'[]' AS source_ids"
        row = conn.execute(
            f"SELECT id, title, {select_type}, status, updated_at, md_path, {select_sources} "
            "FROM notes WHERE id = ?",
            (note_id,),
        ).fetchone()
        if row is None:
            raise ValueError(f"知识库中未找到笔记：{note_id}")

        src_ids = _parse_source_ids(row["source_ids"])
        sources: list[dict[str, str]] = []
        if src_ids:
            placeholders = ",".join("?" * len(src_ids))
            s_rows = conn.execute(
                f"SELECT id, title, authors, external_id, url, type FROM sources WHERE id IN ({placeholders})",
                src_ids,
            ).fetchall()
            by_id = {str(sr["id"]): sr for sr in s_rows}
            for sid in src_ids:
                sr = by_id.get(sid)
                if sr is None:
                    continue
                sources.append(
                    {
                        "id": str(sr["id"]),
                        "title": str(sr["title"] or sr["id"]),
                        "authors": str(sr["authors"] or ""),
                        "external_id": str(sr["external_id"] or ""),
                        "url": str(sr["url"] or ""),
                        "type": str(sr["type"] or "paper"),
                    }
                )
    finally:
        conn.close()

    rel_md = str(row["md_path"] or "")
    md_file = (cfg.data_dir / rel_md).resolve() if rel_md else None
    body_md = ""
    if md_file is not None and md_file.is_relative_to(cfg.data_dir.resolve()) and md_file.is_file():
        body_md = _strip_note_markup(md_file.read_text(encoding="utf-8", errors="ignore"))
    else:
        logger.warning("笔记 %s 对应正文文件不存在或越界: %s", note_id, rel_md)

    return {
        "id": str(row["id"]),
        "title": str(row["title"] or row["id"]),
        "type": str(row["type"] or "note"),
        "updated_at": str(row["updated_at"] or ""),
        "md_path": rel_md,
        "body_md": body_md,
        "sources": sources,
    }


def _render_seed_note_block(seed: dict[str, Any]) -> str:
    lines = [
        _SEED_BLOCK_BEGIN,
        "## 前期知识库调研背景（由 KB 笔记立项导入）",
        "",
        f"- **来源笔记**：`{seed['title']}`（`note_id`: `{seed['id']}`，类型：`{seed['type']}`）",
    ]
    if seed.get("updated_at"):
        lines.append(f"- **笔记更新时间**：{seed['updated_at']}")
    sources = seed.get("sources") or []
    if sources:
        lines.extend(
            [
                "",
                "### 已入库关联文献（可直接用 `kb_read_segment` / `kb_get_bibtex` 核验与引用）",
                "",
                "| `source_id` | 外部 ID | 标题 | 作者 |",
                "|---|---|---|---|",
            ]
        )
        for src in sources:
            sid = src["id"].replace("|", "\\|")
            ext = (src["external_id"] or "—").replace("|", "\\|")
            title_cell = src["title"].replace("|", "\\|")
            if src["url"]:
                title_cell = f"[{title_cell}]({src['url']})"
            authors = (src["authors"] or "—").replace("|", "\\|")
            if len(authors) > 60:
                authors = authors[:59] + "…"
            lines.append(f"| `{sid}` | `{ext}` | {title_cell} | {authors} |")
    body_md = str(seed.get("body_md") or "").strip()
    if body_md:
        lines.extend(
            [
                "",
                "### 调研笔记正文摘录",
                "",
                body_md,
            ]
        )
    lines.append(_SEED_BLOCK_END)
    return "\n".join(lines)


def _upsert_research_brief_from_note(
    project: Path,
    proj_title: str,
    seed: dict[str, Any],
) -> tuple[Path, str]:
    brief_path = project / "RESEARCH_BRIEF.md"
    block = _render_seed_note_block(seed)
    existing = brief_path.read_text(encoding="utf-8") if brief_path.is_file() else ""
    c_begin = existing.count(_SEED_BLOCK_BEGIN)
    c_end = existing.count(_SEED_BLOCK_END)
    if c_begin != c_end or c_begin > 1:
        raise ValueError(f"{brief_path} 中 KB 立项导入标记块不配对或重复")
    if c_begin == 1:
        pattern = re.escape(_SEED_BLOCK_BEGIN) + r".*?" + re.escape(_SEED_BLOCK_END)
        updated, replaced = re.subn(pattern, lambda _: block, existing, count=1, flags=re.DOTALL)
        if replaced != 1:
            raise ValueError(f"{brief_path} 中 KB 立项导入标记块顺序异常")
        if updated != existing:
            brief_path.write_text(updated, encoding="utf-8")
        return brief_path, "updated"
    if existing.strip():
        brief_path.write_text(existing.rstrip() + "\n\n" + block + "\n", encoding="utf-8")
        return brief_path, "appended"
    header = "\n".join(
        [
            f"# {proj_title} — 研究立项简报",
            "",
            "## 课题目标与下一步",
            "- 基于下方前期知识库调研，进一步明确核心研究问题、基线方法与实验验证计划。",
            "- 可直接指示主控角色按 `idea-creator` / `novelty-check` / `experiment-plan` 推进。",
            "",
        ]
    )
    brief_path.write_text(header + block + "\n", encoding="utf-8")
    return brief_path, "created"


def init_project(
    target: str,
    *,
    title: str = "",
    git_init: bool = False,
    from_note: str = "",
    root: Path | None = None,
) -> dict[str, Any]:
    """初始化课题目录并写入 KB MCP 配置、ARIS 角色指引及可选的立项调研背景。"""
    base = (root or repo_root()).resolve()
    cfg = read_kb_env(base)
    project = resolve_project_dir(target, base)

    # 先校验并读取立项源笔记，避免 note_id 不存在时残留空目录
    seed_note: dict[str, Any] | None = None
    if from_note.strip():
        seed_note = _load_kb_note_for_seed(cfg, from_note.strip())

    project.mkdir(parents=True, exist_ok=True)
    default_title = project.name
    if seed_note is not None:
        cleaned_note_title = re.sub(r"^研究[:：]\s*", "", seed_note["title"]).strip()
        if cleaned_note_title:
            default_title = cleaned_note_title
    proj_title = title.strip() or default_title

    git_initialized = False
    if git_init and not (project / ".git").exists():
        proc = subprocess.run(
            ["git", "init"],
            cwd=str(project),
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            detail = proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}"
            raise RuntimeError(f"git init 失败：{detail}")
        git_initialized = True

    mcp_json = _upsert_mcp_json(project, cfg)
    codex_toml, codex_status = _upsert_codex_toml(project, cfg)

    doc_path = project / "KB_INTEGRATION.md"
    doc_path.write_text(_render_kb_integration_doc(project, cfg, proj_title), encoding="utf-8")

    instructions: dict[str, str] = {}
    for filename in _INSTRUCTION_FILES:
        instructions[filename] = _upsert_instruction_file(project / filename, cfg.repo_root)

    research_brief: str | None = None
    research_brief_status: str | None = None
    if seed_note is not None:
        brief_path, research_brief_status = _upsert_research_brief_from_note(project, proj_title, seed_note)
        research_brief = str(brief_path)

    return {
        "project": str(project),
        "name": project.name,
        "title": proj_title,
        "aris_repo": str(aris_repo(base)),
        "writable": cfg.writable,
        "has_git": (project / ".git").exists(),
        "git_initialized": git_initialized,
        "mcp_json": str(mcp_json),
        "codex_toml": str(codex_toml),
        "codex_status": codex_status,
        "integration_doc": str(doc_path),
        "instructions": instructions,
        "seed_note_id": seed_note["id"] if seed_note else None,
        "seed_note_title": seed_note["title"] if seed_note else None,
        "research_brief": research_brief,
        "research_brief_status": research_brief_status,
    }


_KB_DOC_TITLE_RE = re.compile(
    r"^#\s+(?:Agentic Research Studio \(ARS\) 知识库|Agentic Knowledge Base\s+)接入指南（(.+?)）\s*$"
)


def _extract_project_title(project: Path) -> str:
    doc = project / "KB_INTEGRATION.md"
    if doc.is_file():
        try:
            first_line = doc.read_text(encoding="utf-8", errors="ignore").splitlines()[0].strip()
            match = _KB_DOC_TITLE_RE.match(first_line)
            if match and match.group(1).strip():
                return match.group(1).strip()
        except (OSError, IndexError) as exc:
            logger.debug("读取课题标题失败 %s: %s", doc, exc)
    return project.name


def _collect_project_docs(project: Path, base: Path) -> list[dict[str, Any]]:
    """收集课题目录下常用的交接、KB、指引与 research-wiki Markdown 文档。"""
    project_res = project.resolve()
    base_res = base.resolve()
    docs: list[dict[str, Any]] = []
    seen: set[str] = set()

    def add_doc(path: Path, category: str) -> None:
        try:
            resolved = path.resolve()
            if not resolved.is_relative_to(project_res) or not resolved.is_file():
                return
            rel = resolved.relative_to(project_res).as_posix()
            if rel in seen:
                return
            seen.add(rel)
            st = resolved.stat()
            repo_rel = (
                resolved.relative_to(base_res).as_posix()
                if resolved.is_relative_to(base_res)
                else None
            )
            docs.append(
                {
                    "relpath": rel,
                    "repo_relpath": repo_rel,
                    "path": str(resolved),
                    "category": category,
                    "modified_at": datetime.fromtimestamp(st.st_mtime, UTC).isoformat(),
                    "size": st.st_size,
                }
            )
        except (OSError, ValueError) as exc:
            logger.debug("跳过无法读取的课题文档 %s: %s", path, exc)

    for rel, category in (
        ("RESEARCH_BRIEF.md", "handoff"),
        ("NEXT_SESSION.md", "handoff"),
        ("HANDOFF.md", "handoff"),
        ("KB_INTEGRATION.md", "kb"),
        ("CLAUDE.md", "instructions"),
        ("AGENTS.md", "instructions"),
        ("GEMINI.md", "instructions"),
    ):
        add_doc(project_res / rel, category)

    wiki_dir = project_res / "research-wiki"
    if wiki_dir.is_dir():
        wiki_candidates: list[tuple[float, Path]] = []
        for md_file in wiki_dir.glob("*.md"):
            try:
                resolved = md_file.resolve()
                if resolved.is_relative_to(project_res) and resolved.is_file():
                    wiki_candidates.append((resolved.stat().st_mtime, resolved))
            except (OSError, ValueError) as exc:
                logger.debug("跳过 wiki 文件 %s: %s", md_file, exc)
        wiki_candidates.sort(key=lambda pair: pair[0], reverse=True)
        for _, md_file in wiki_candidates[:16]:
            add_doc(md_file, "wiki")

    return docs


def _safe_board_summary(project: Path) -> dict[str, Any]:
    """轻量读取 SuperARIS 看板摘要字段，异常不中断列表展示。"""
    try:
        from superaris import board as sa_board

        data = sa_board.collect(project, hours=24)
        brief = data.get("brief") or {}
        actions = brief.get("actions") or []
        runs = data.get("runs") or []
        tasks = data.get("tasks") or []
        blocked_gates = sum(len(r.get("blocked_gates") or []) for r in runs if isinstance(r, dict))
        attention = (
            sum(1 for a in actions if isinstance(a, dict) and a.get("kind") in {"unknown", "question", "blocked"})
            + len(brief.get("inspect_roles") or [])
            + blocked_gates
        )
        return {
            "active_tasks": sum(1 for t in tasks if isinstance(t, dict) and t.get("active")),
            "attention_count": attention,
            "recent_reports": len(brief.get("recent") or []),
            "runs_count": len(runs),
            "memory_files": len(data.get("memory") or []),
            "board_error": None,
        }
    except Exception as exc:
        logger.warning("读取课题 %s SuperARIS 摘要失败: %s", project, exc)
        return {
            "active_tasks": 0,
            "attention_count": 0,
            "recent_reports": 0,
            "runs_count": 0,
            "memory_files": 0,
            "board_error": str(exc),
        }


def project_status(
    target: str,
    *,
    hours: float = 24.0,
    include_usage: bool = True,
    root: Path | None = None,
) -> dict[str, Any]:
    """聚合单个课题的 KB 接入状态、SuperARIS 看板/简报、离线诊断、用量与交接文档。"""
    base = (root or repo_root()).resolve()
    cfg = read_kb_env(base)
    project = resolve_project_dir(target, base)
    if not project.is_dir():
        raise ValueError(f"课题目录不存在：{project}")

    codex_file = project / ".codex" / "config.toml"
    codex_ready = False
    if codex_file.is_file():
        try:
            codex_ready = "[mcp_servers.kb]" in codex_file.read_text(encoding="utf-8", errors="ignore")
        except OSError as exc:
            logger.debug("读取 %s 失败: %s", codex_file, exc)

    inst_ready = (project / "KB_INTEGRATION.md").is_file()
    if inst_ready:
        for fname in _INSTRUCTION_FILES:
            inst_path = project / fname
            if not inst_path.is_file():
                inst_ready = False
                break
            try:
                if _KB_BLOCK_BEGIN not in inst_path.read_text(encoding="utf-8", errors="ignore"):
                    inst_ready = False
                    break
            except OSError as exc:
                logger.debug("读取 %s 失败: %s", inst_path, exc)
                inst_ready = False
                break

    kb_status = {
        "kb_mcp_ready": (project / ".mcp.json").is_file() and (project / "KB_INTEGRATION.md").is_file(),
        "codex_ready": codex_ready,
        "instructions_ready": inst_ready,
        "writable": cfg.writable,
        "has_git": (project / ".git").exists(),
        "superaris_bound": (project / ".aris" / "workbench" / "launch.json").is_file(),
        "has_research_wiki": (project / "research-wiki").is_dir(),
    }

    errors: dict[str, str] = {}
    board_data: dict[str, Any] | None = None
    try:
        from superaris import board as sa_board

        board_data = sa_board.collect(project, hours=hours)
    except Exception as exc:
        logger.warning("读取课题 %s board 失败: %s", project, exc)
        errors["board"] = str(exc)

    doctor_data: dict[str, Any] | None = None
    try:
        from superaris import doctor as sa_doctor

        doctor_data = sa_doctor.collect(project, offline=True)
    except Exception as exc:
        logger.warning("读取课题 %s offline doctor 失败: %s", project, exc)
        errors["doctor"] = str(exc)

    usage_data: dict[str, Any] | None = None
    if include_usage:
        try:
            from superaris import usage as sa_usage

            usage_data = sa_usage.collect(project, hours=hours)
        except Exception as exc:
            logger.warning("读取课题 %s usage 失败: %s", project, exc)
            errors["usage"] = str(exc)

    return {
        "project": str(project),
        "name": project.name,
        "title": _extract_project_title(project),
        "repo_root": str(base),
        "aris_repo": str(aris_repo(base)),
        "hours": hours,
        "kb_status": kb_status,
        "board": board_data,
        "doctor": doctor_data,
        "usage": usage_data,
        "docs": _collect_project_docs(project, base),
        "errors": errors,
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
        summary = _safe_board_summary(child)
        rows.append(
            {
                "name": child.name,
                "title": _extract_project_title(child),
                "path": str(child),
                "kb_mcp_ready": (child / ".mcp.json").is_file() and (child / "KB_INTEGRATION.md").is_file(),
                "superaris_bound": (child / ".aris" / "workbench" / "launch.json").is_file(),
                "has_research_wiki": (child / "research-wiki").is_dir(),
                "has_git": (child / ".git").exists(),
                **summary,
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
        description="Agentic Research Studio (ARS) × SuperARIS / ARIS 课题管理与 KB MCP 桥接 CLI",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="在 projects/<课题名>/ 创建课题目录并注入 KB MCP 与协作指引")
    p_init.add_argument("project", help="课题名（落在 projects/<课题名>/）或显式路径")
    p_init.add_argument("--title", default="", help="课题标题（默认使用目录名或源笔记标题）")
    p_init.add_argument("--git-init", action="store_true", help="在课题目录内初始化独立 Git 仓库")
    p_init.add_argument("--from-note", default="", help="可选：关联已有 KB 笔记 ID，自动将背景与关联论文灌入 RESEARCH_BRIEF.md")
    p_init.add_argument("--json", action="store_true", help="输出 JSON")

    p_notes = sub.add_parser("notes", help="列出可关联立项的知识库笔记（研究笔记优先）")
    p_notes.add_argument("--q", default="", help="按标题关键字过滤")
    p_notes.add_argument("--limit", type=int, default=60, help="最多返回条数（默认 60）")
    p_notes.add_argument("--json", action="store_true", help="输出 JSON")

    p_start = sub.add_parser("start", help="自动绑定 third_party/aris 并启动 SuperARIS（其余参数原样透传）")
    p_start.add_argument("project", help="课题名（落在 projects/<课题名>/）或显式路径")
    p_start.add_argument("--init", action="store_true", help="目录不存在时自动先执行 init")

    p_doc = sub.add_parser("doctor", help="检查 ARIS/SuperARIS 子树、KB MCP 握手与课题配置")
    p_doc.add_argument("project", nargs="?", default=None, help="可选：要检查的课题名或路径")
    p_doc.add_argument("--json", action="store_true", help="输出 JSON")

    p_list = sub.add_parser("list", help="列出 projects/ 下的课题目录及打通状态")
    p_list.add_argument("--json", action="store_true", help="输出 JSON")

    p_status = sub.add_parser("status", help="聚合读取单个课题的看板、离线诊断、用量与文档状态")
    p_status.add_argument("project", help="课题名（落在 projects/<课题名>/）或显式路径")
    p_status.add_argument("--hours", type=float, default=24.0, help="简报/用量统计时间窗口（小时，默认 24）")
    p_status.add_argument("--no-usage", action="store_true", help="跳过本地用量扫描")
    p_status.add_argument("--json", action="store_true", help="输出 JSON")

    sub.add_parser("superaris", help="自动绑定 third_party/aris 后透传任意命令给 superaris CLI（如 brief/board/向导）")

    # start 需要把未知 flags（如 --plan / --host / --preset）原样透传给 superaris
    try:
        if raw and raw[0] == "start":
            parsed, passthrough = parser.parse_known_args(raw)
            return _start_command(parsed, passthrough, root)

        parsed = parser.parse_args(raw)
        if parsed.command == "init":
            res = init_project(
                parsed.project,
                title=parsed.title,
                git_init=parsed.git_init,
                from_note=parsed.from_note,
                root=root,
            )
            if parsed.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                mode = "读写" if res["writable"] else "只读（在 .env 设 KB_MCP_WRITABLE=1 可开启写入）"
                print(f"已初始化课题: {res['project']}")
                print(f"- KB MCP 模式 : {mode}")
                if res["has_git"]:
                    print(f"- 独立 Git 仓库: {'新建' if res['git_initialized'] else '已存在'}")
                if res.get("seed_note_id"):
                    print(
                        f"- 立项导入笔记: {res['seed_note_title']} ({res['seed_note_id']}) "
                        f"-> {res['research_brief']} ({res['research_brief_status']})"
                    )
                print(f"- Claude MCP  : {res['mcp_json']}")
                print(f"- Codex MCP   : {res['codex_toml']} ({res['codex_status']})")
                print(f"- 协作指南    : {res['integration_doc']}")
                print(f"- 下一步预览  : uv run kb-research start {parsed.project} --plan")
            return 0

        if parsed.command == "notes":
            items = list_kb_notes(query=parsed.q, limit=parsed.limit, root=root)
            if parsed.json:
                print(json.dumps(items, ensure_ascii=False, indent=2))
            elif not items:
                print("知识库中暂无匹配笔记。")
            else:
                for it in items:
                    kind = "研究笔记" if it["type"] == "research" else it["type"]
                    print(f"- [{kind}] {it['title']} ({it['id']}, 来源 {it['source_count']} 篇)")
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
                    if row.get("has_git"):
                        flags.append("git")
                    if row.get("attention_count"):
                        flags.append(f"待处理:{row['attention_count']}")
                    elif row.get("active_tasks"):
                        flags.append(f"进行中:{row['active_tasks']}")
                    print(f"- {row['name']} ({', '.join(flags)}) -> {row['path']}")
            return 0

        if parsed.command == "status":
            res = project_status(
                parsed.project,
                hours=parsed.hours,
                include_usage=not parsed.no_usage,
                root=root,
            )
            if parsed.json:
                print(json.dumps(res, ensure_ascii=False, indent=2))
            else:
                kb_st = res["kb_status"]
                board = res.get("board") or {}
                brief = board.get("brief") or {}
                print(f"课题: {res['title']} ({res['name']})")
                print(f"- 路径      : {res['project']}")
                print(
                    f"- KB MCP    : {'就绪' if kb_st['kb_mcp_ready'] else '未就绪'}"
                    f" ({'读写' if kb_st['writable'] else '只读'})"
                )
                print(
                    f"- 任务/简报 : 活跃等待 {sum(1 for t in (board.get('tasks') or []) if t.get('active'))} · "
                    f"待跟进 {len(brief.get('actions') or [])} · 近 {res['hours']:g}h 报告 {len(brief.get('recent') or [])}"
                )
                print(f"- 文档数量  : {len(res['docs'])}")
            return 0
    except (ValueError, RuntimeError) as e:
        print(f"错误：{e}", file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
