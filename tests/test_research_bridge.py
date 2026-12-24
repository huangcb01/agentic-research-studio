"""KB ↔ SuperARIS / ARIS 桥接测试（全离线）。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest


def test_init_project_writes_mcp_codex_and_instructions_idempotently(tmp_path, monkeypatch):
    from app import research_bridge as rb

    # 伪造最小仓库根以测试 .env 解析、MCP 配置合并与幂等性
    fake_repo = tmp_path / "repo"
    (fake_repo / "app").mkdir(parents=True)
    (fake_repo / "app" / "mcp.py").write_text("# stub\n", encoding="utf-8")
    (fake_repo / ".env").write_text(
        "KB_DATA_DIR=data\nKB_MCP_WRITABLE=1\nKB_MCP_TOKEN=secret-tok-123\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("KB_DATA_DIR", raising=False)
    monkeypatch.delenv("KB_MCP_WRITABLE", raising=False)
    monkeypatch.delenv("KB_MCP_TOKEN", raising=False)

    proj = fake_repo / "projects" / "demo-topic"
    proj.mkdir(parents=True)
    # 预先写入其他 MCP server、SuperARIS recovery 块与用户正文，验证保留不被覆盖
    (proj / ".mcp.json").write_text(
        json.dumps({"mcpServers": {"codex": {"command": "python3", "args": ["server.py"]}}}),
        encoding="utf-8",
    )
    (proj / "CLAUDE.md").write_text(
        "# User Notes\n\nKeep me.\n\n"
        "<!-- ARIS workbench recovery: begin -->\nRecovery block\n<!-- ARIS workbench recovery: end -->\n",
        encoding="utf-8",
    )
    (proj / ".codex").mkdir()
    (proj / ".codex" / "config.toml").write_text('model = "gpt-5"\n', encoding="utf-8")

    res1 = rb.init_project("demo-topic", title="Demo Topic", root=fake_repo)
    assert Path(res1["project"]) == proj.resolve()
    assert res1["writable"] is True
    assert res1["codex_status"] == "created"

    # 1. .mcp.json 保留原有 codex 且写入 kb
    mcp_data = json.loads((proj / ".mcp.json").read_text(encoding="utf-8"))
    assert "codex" in mcp_data["mcpServers"]
    kb_spec = mcp_data["mcpServers"]["kb"]
    assert kb_spec["command"] == "uv"
    assert kb_spec["args"] == ["--directory", str(fake_repo.resolve()), "run", "python", "-m", "app.mcp"]
    assert kb_spec["env"]["PYTHONPATH"] == str(fake_repo.resolve())
    assert kb_spec["env"]["KB_DATA_DIR"] == str((fake_repo / "data").resolve())
    assert kb_spec["env"]["KB_MCP_TOKEN"] == "secret-tok-123"

    # 2. .codex/config.toml 保留用户配置并追加管理块
    toml_text = (proj / ".codex" / "config.toml").read_text(encoding="utf-8")
    assert 'model = "gpt-5"' in toml_text
    assert "[mcp_servers.kb]" in toml_text
    assert 'KB_MCP_TOKEN = "secret-tok-123"' in toml_text

    # 3. KB_INTEGRATION.md 不泄露真实 token
    doc_text = (proj / "KB_INTEGRATION.md").read_text(encoding="utf-8")
    assert "secret-tok-123" not in doc_text
    assert "kb_ingest_file" in doc_text and "kb_get_bibtex" in doc_text

    # 4. 指令文件保留用户内容 + SuperARIS 块 + 注入 KB 块
    claude_md = (proj / "CLAUDE.md").read_text(encoding="utf-8")
    assert "Keep me." in claude_md
    assert "<!-- ARIS workbench recovery: begin -->" in claude_md
    assert claude_md.count("<!-- Agentic KB integration: begin -->") == 1
    for name in ("AGENTS.md", "GEMINI.md"):
        assert (proj / name).is_file()
        assert "<!-- Agentic KB integration: begin -->" in (proj / name).read_text(encoding="utf-8")

    # 5. 二次执行幂等，且更新管理块不重复
    res2 = rb.init_project("demo-topic", title="Demo Topic", root=fake_repo)
    assert res2["codex_status"] == "updated"
    assert (proj / "CLAUDE.md").read_text(encoding="utf-8").count("<!-- Agentic KB integration: begin -->") == 1
    assert (proj / ".codex" / "config.toml").read_text(encoding="utf-8").count("[mcp_servers.kb]") == 1


def test_codex_manual_kb_section_is_preserved(tmp_path, monkeypatch):
    from app import research_bridge as rb

    fake_repo = tmp_path / "repo"
    (fake_repo / "app").mkdir(parents=True)
    (fake_repo / "app" / "mcp.py").write_text("# stub\n", encoding="utf-8")
    monkeypatch.delenv("KB_MCP_WRITABLE", raising=False)
    monkeypatch.delenv("KB_MCP_TOKEN", raising=False)

    proj = fake_repo / "projects" / "manual"
    (proj / ".codex").mkdir(parents=True)
    manual = '[mcp_servers.kb]\ncommand = "custom-kb"\n'
    (proj / ".codex" / "config.toml").write_text(manual, encoding="utf-8")

    res = rb.init_project("manual", root=fake_repo)
    assert res["codex_status"] == "kept_manual"
    assert (proj / ".codex" / "config.toml").read_text(encoding="utf-8") == manual


def test_invalid_project_slug_rejected(tmp_path):
    from app import research_bridge as rb

    with pytest.raises(ValueError):
        rb.resolve_project_dir("..bad", tmp_path)
    with pytest.raises(ValueError):
        rb.resolve_project_dir("   ", tmp_path)


def test_doctor_and_superaris_offline_plan(tmp_path, capsys, monkeypatch):
    from app import research_bridge as rb

    real_root = rb.repo_root()
    # 使用临时目录作为课题路径，避免在真实 projects/ 下残留测试目录
    proj = tmp_path / "smoke-project"
    # 隔离数据目录防止测试触碰真实 data/
    monkeypatch.setenv("KB_DATA_DIR", str(tmp_path / "kb-data"))
    monkeypatch.setenv("KB_MCP_WRITABLE", "1")
    monkeypatch.delenv("KB_MCP_TOKEN", raising=False)

    rb.init_project(str(proj), root=real_root)

    # 1. doctor 全链路自检（含真实 third_party/aris 校验 + app.mcp stdio 握手）
    report = rb.run_doctor(str(proj), root=real_root)
    assert report["ok"], report
    by_name = {c["name"]: c for c in report["checks"]}
    assert by_name["superaris_package"]["ok"]
    assert by_name["aris_subtree"]["ok"]
    assert by_name["kb_mcp_handshake"]["ok"]
    assert by_name["project_mcp_json"]["ok"]
    assert by_name["project_codex_toml"]["ok"]
    assert by_name["project_instructions"]["ok"]

    # 2. start --plan 离线验证：自动绑定 SUPERARIS_ARIS_REPO，且不落盘写状态
    monkeypatch.delenv("SUPERARIS_ARIS_REPO", raising=False)
    rc = rb.main(["start", str(proj), "--plan"])
    assert rc == 0
    assert "SUPERARIS_ARIS_REPO" not in os.environ  # 调用结束后自动恢复环境
    plan = json.loads(capsys.readouterr().out)
    assert plan["mode"] == "plan"
    assert plan["will_mutate"] is False
    assert Path(plan["project"]) == proj.resolve()

    # 3. 不存在的目录且未加 --init 返回 2
    missing = tmp_path / "does-not-exist"
    rc_missing = rb.main(["start", str(missing), "--plan"])
    assert rc_missing == 2


def test_mcp_ingest_arxiv_id_support(kb_env, monkeypatch):
    from app import mcp
    from app.core import db
    from app.workers import ingest

    monkeypatch.setattr("app.config.settings.mcp_writable", True)
    monkeypatch.setattr("app.config.settings.mcp_token", "")

    # 参数互斥校验
    bad = mcp._handle("tools/call", {"name": "kb_ingest_file", "arguments": {"path": "/a", "arxiv_id": "2501.00001"}}, 1)
    assert bad and bad["result"]["isError"]

    # worker _body 直接测试 arxiv_id 路径（全离线 mock）
    sample_md = b"# Test ArXiv Paper\n\nThis paper proposes a new method.\n"
    monkeypatch.setattr(
        ingest,
        "_fetch_arxiv",
        lambda aid: (sample_md, "2501.12345.md", "2501.12345", "https://arxiv.org/abs/2501.12345", "Test ArXiv Paper", "Alice; Bob"),
    )
    monkeypatch.setattr("app.discovery.versiontrack.ensure_version_meta", lambda sid, aid: None)
    jid = "job_test_arxiv"
    db.x(
        "INSERT INTO jobs(id, kind, agent, status, progress, log, created_at) VALUES (?,?,?,?,0,'',?)",
        (jid, "ingest", "test", "running", db.utcnow()),
    )
    out = ingest._body(jid, "", "", "", "", arxiv_id="arXiv:2501.12345v2")
    assert out["source_id"]
    row = db.one("SELECT title, authors, external_id, type FROM sources WHERE id=?", (out["source_id"],))
    assert row is not None
    assert row["title"] == "Test ArXiv Paper"
    assert row["authors"] == "Alice; Bob"
    assert row["external_id"] == "2501.12345"
    assert row["type"] == "paper"


def test_project_skill_and_paseo_slash_command_present():
    from app import research_bridge as rb

    root = rb.repo_root()
    skill_md = root / ".agents" / "skills" / "superaris-research" / "SKILL.md"
    assert skill_md.is_file()
    skill_text = skill_md.read_text(encoding="utf-8")
    assert skill_text.startswith("---\nname: superaris-research\n")
    assert "kb-research" in skill_text
    assert "third_party/aris" in skill_text

    client_tsx = (root / "tools" / "paseo-ars" / "index.client.tsx").read_text(encoding="utf-8")
    assert 'name: "superaris"' in client_tsx
    assert ".agents/skills/superaris-research/SKILL.md" in client_tsx
    assert 'id: "kb-research"' in client_tsx


def test_init_project_git_init_and_project_status_aggregation(tmp_path, capsys, monkeypatch):
    from datetime import UTC, datetime

    from app import research_bridge as rb

    fake_repo = tmp_path / "repo"
    (fake_repo / "app").mkdir(parents=True)
    (fake_repo / "app" / "mcp.py").write_text("# stub\n", encoding="utf-8")
    (fake_repo / ".env").write_text("KB_DATA_DIR=data\nKB_MCP_WRITABLE=1\n", encoding="utf-8")
    monkeypatch.delenv("KB_DATA_DIR", raising=False)
    monkeypatch.delenv("KB_MCP_WRITABLE", raising=False)
    monkeypatch.delenv("KB_MCP_TOKEN", raising=False)

    # 1. init_project 支持可选 --git-init 且幂等
    res1 = rb.init_project("alpha-study", title="Alpha 研究", git_init=True, root=fake_repo)
    proj = Path(res1["project"])
    assert res1["name"] == "alpha-study"
    assert res1["has_git"] is True
    assert res1["git_initialized"] is True
    assert (proj / ".git").exists()

    res2 = rb.init_project("alpha-study", title="Alpha 研究", git_init=True, root=fake_repo)
    assert res2["has_git"] is True
    assert res2["git_initialized"] is False

    # 2. 构造最小 SuperARIS 记录（handles/reports/runs + 交接文档 + research-wiki）
    now_iso = datetime.now(UTC).isoformat()
    wb = proj / ".aris" / "workbench"
    (wb / "handles").mkdir(parents=True)
    (wb / "reports" / "t1").mkdir(parents=True)
    (proj / ".aris" / "runs").mkdir(parents=True)
    (proj / "research-wiki").mkdir(parents=True)

    (wb / "handles" / "t1.json").write_text(
        json.dumps(
            {
                "stage": "experiment",
                "owner_role": "main",
                "worker_role": "engineer",
                "active": True,
                "wait_for": "baseline benchmark table",
                "next_authorized": "review results",
            }
        ),
        encoding="utf-8",
    )
    (wb / "reports" / "t1" / "001.json").write_text(
        json.dumps(
            {
                "time": now_iso,
                "outcome": "reply",
                "message": "baseline finished, OOM on large batch",
                "question": "Switch batch size to 16 or use gradient checkpointing?",
            }
        ),
        encoding="utf-8",
    )
    (proj / ".aris" / "runs" / "run-01.json").write_text(
        json.dumps(
            {
                "run_id": "run-01",
                "updated": now_iso,
                "phases": [
                    {"phase": "lit", "status": "accepted"},
                    {"phase": "experiment", "status": "running"},
                ],
                "gates": {"novelty": {"verdict": "BLOCKED"}},
            }
        ),
        encoding="utf-8",
    )
    (proj / "RESEARCH_BRIEF.md").write_text("# Brief\n", encoding="utf-8")
    (proj / "research-wiki" / "query_pack.md").write_text("# Query Pack\n", encoding="utf-8")

    # 3. list_projects 返回标题、git 标志与实时告警摘要
    listed = rb.list_projects(root=fake_repo)
    assert len(listed) == 1
    row = listed[0]
    assert row["name"] == "alpha-study"
    assert row["title"] == "Alpha 研究"
    assert row["has_git"] is True
    assert row["has_research_wiki"] is True
    assert row["active_tasks"] == 1
    assert row["attention_count"] == 2  # 1 question action + 1 blocked gate
    assert row["recent_reports"] == 1
    assert row["runs_count"] == 1

    # 4. project_status 聚合 board / offline doctor / docs / kb_status
    st = rb.project_status("alpha-study", hours=24, include_usage=False, root=fake_repo)
    assert st["name"] == "alpha-study"
    assert st["title"] == "Alpha 研究"
    assert st["kb_status"]["kb_mcp_ready"] is True
    assert st["kb_status"]["codex_ready"] is True
    assert st["kb_status"]["instructions_ready"] is True
    assert st["kb_status"]["has_git"] is True
    assert st["board"] is not None
    assert len(st["board"]["tasks"]) == 1
    assert len(st["board"]["runs"]) == 1
    assert st["board"]["runs"][0]["blocked_gates"] == ["novelty"]
    assert st["board"]["brief"]["actions"][0]["kind"] == "question"
    assert st["doctor"] is not None
    assert st["doctor"]["offline"] is True
    assert st["usage"] is None
    doc_rels = {d["relpath"] for d in st["docs"]}
    assert "RESEARCH_BRIEF.md" in doc_rels
    assert "KB_INTEGRATION.md" in doc_rels
    assert "research-wiki/query_pack.md" in doc_rels

    # 5. CLI `status --json --no-usage` 离线冒烟
    monkeypatch.setattr(rb, "repo_root", lambda start=None: fake_repo)
    rc = rb.main(["status", "alpha-study", "--no-usage", "--json"])
    assert rc == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["name"] == "alpha-study"
    assert cli_out["board"]["brief"]["actions"][0]["kind"] == "question"


def test_list_kb_notes_and_init_project_from_note_idempotently(tmp_path, capsys, monkeypatch):
    import sqlite3

    from app import research_bridge as rb

    fake_repo = tmp_path / "repo"
    (fake_repo / "app").mkdir(parents=True)
    (fake_repo / "app" / "mcp.py").write_text("# stub\n", encoding="utf-8")
    (fake_repo / ".env").write_text("KB_DATA_DIR=data\nKB_MCP_WRITABLE=1\n", encoding="utf-8")
    monkeypatch.delenv("KB_DATA_DIR", raising=False)
    monkeypatch.delenv("KB_MCP_WRITABLE", raising=False)
    monkeypatch.delenv("KB_MCP_TOKEN", raising=False)

    data_dir = fake_repo / "data"
    (data_dir / "notes" / "rag-survey").mkdir(parents=True)
    note_rel = "notes/rag-survey/rag-survey.md"
    (data_dir / note_rel).write_text(
        "---\n"
        "title: 研究：RAG 幻觉缓解综述\n"
        "type: research\n"
        "source_ids: [src_1, src_2]\n"
        "---\n\n"
        "<!-- auto:begin -->\n"
        "## 核心结论\n\n"
        "检索重排与引用核验显著降低幻觉率 [[@src:src_1#3]]。\n"
        "<!-- auto:end -->\n",
        encoding="utf-8",
    )

    (data_dir / "cache").mkdir(parents=True)
    db_path = data_dir / "cache" / "kb.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE sources (
                id TEXT PRIMARY KEY,
                type TEXT NOT NULL,
                title TEXT NOT NULL,
                authors TEXT DEFAULT '',
                external_id TEXT DEFAULT '',
                url TEXT DEFAULT ''
            );
            CREATE TABLE notes (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                md_path TEXT NOT NULL,
                type TEXT NOT NULL DEFAULT 'note',
                status TEXT NOT NULL DEFAULT 'ready',
                source_ids TEXT DEFAULT '[]',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        conn.execute(
            "INSERT INTO sources VALUES (?,?,?,?,?,?)",
            ("src_1", "paper", "Faithful RAG", "Alice; Bob", "2501.00001", "https://arxiv.org/abs/2501.00001"),
        )
        conn.execute(
            "INSERT INTO sources VALUES (?,?,?,?,?,?)",
            ("src_2", "paper", "Citation Verification", "Carol", "2502.00002", ""),
        )
        # 普通笔记更新时间更晚，但研究笔记应排在前面
        conn.execute(
            "INSERT INTO notes VALUES (?,?,?,?,?,?,?,?)",
            ("note_plain", "普通随记", "", "note", "ready", "[]", "2026-01-02T00:00:00Z", "2026-01-05T00:00:00Z"),
        )
        conn.execute(
            "INSERT INTO notes VALUES (?,?,?,?,?,?,?,?)",
            (
                "note_res_1",
                "研究：RAG 幻觉缓解综述",
                note_rel,
                "research",
                "ready",
                json.dumps(["src_1", "src_2"]),
                "2026-01-01T00:00:00Z",
                "2026-01-03T00:00:00Z",
            ),
        )
        conn.commit()
    finally:
        conn.close()

    # 1. list_kb_notes 研究笔记优先置顶，支持关键字过滤
    notes = rb.list_kb_notes(root=fake_repo)
    assert [n["id"] for n in notes] == ["note_res_1", "note_plain"]
    assert notes[0]["source_count"] == 2
    assert [n["id"] for n in rb.list_kb_notes(query="幻觉", root=fake_repo)] == ["note_res_1"]

    # 2. 不存在的 note_id 直接报错且不残留空课题目录
    with pytest.raises(ValueError, match="未找到笔记"):
        rb.init_project("ghost-topic", from_note="note_missing", root=fake_repo)
    assert not (fake_repo / "projects" / "ghost-topic").exists()

    # 3. 从研究笔记立项：自动去掉前缀“研究：”作为默认标题，写入 RESEARCH_BRIEF.md
    res1 = rb.init_project("rag-study", from_note="note_res_1", root=fake_repo)
    proj = Path(res1["project"])
    assert res1["title"] == "RAG 幻觉缓解综述"
    assert res1["seed_note_id"] == "note_res_1"
    assert res1["research_brief_status"] == "created"

    brief_path = proj / "RESEARCH_BRIEF.md"
    brief_text = brief_path.read_text(encoding="utf-8")
    assert "note_res_1" in brief_text
    assert "src_1" in brief_text and "2501.00001" in brief_text
    assert "Faithful RAG" in brief_text and "Citation Verification" in brief_text
    assert "检索重排与引用核验显著降低幻觉率" in brief_text
    assert "<!-- auto:begin -->" not in brief_text
    assert "---\ntitle:" not in brief_text

    # 统一调研内核指引已写入课题文档与指令文件
    assert "ai-paper-research/SKILL.md" in (proj / "KB_INTEGRATION.md").read_text(encoding="utf-8")
    assert "ai-paper-research/SKILL.md" in (proj / "CLAUDE.md").read_text(encoding="utf-8")

    # 4. 追加用户自定义内容后重复执行幂等，不覆盖用户内容
    brief_path.write_text(brief_text + "\n## 我的立项备注\n保留此行。\n", encoding="utf-8")
    res2 = rb.init_project("rag-study", from_note="note_res_1", root=fake_repo)
    assert res2["research_brief_status"] == "updated"
    brief_after = brief_path.read_text(encoding="utf-8")
    assert "保留此行。" in brief_after
    assert brief_after.count("<!-- Agentic KB seed note: begin -->") == 1

    # 5. CLI `notes --json` 正常返回
    monkeypatch.setattr(rb, "repo_root", lambda start=None: fake_repo)
    rc = rb.main(["notes", "--json"])
    assert rc == 0
    cli_notes = json.loads(capsys.readouterr().out)
    assert cli_notes[0]["id"] == "note_res_1"


def test_extract_project_title_supports_ars_and_legacy_kb(tmp_path):
    from app import research_bridge as rb

    new_proj = tmp_path / "new-study"
    new_proj.mkdir()
    (new_proj / "KB_INTEGRATION.md").write_text(
        "# Agentic Research Studio (ARS) 知识库接入指南（端侧语音模型）\n", encoding="utf-8"
    )
    assert rb._extract_project_title(new_proj) == "端侧语音模型"

    legacy_proj = tmp_path / "legacy-study"
    legacy_proj.mkdir()
    (legacy_proj / "KB_INTEGRATION.md").write_text(
        "# Agentic Knowledge Base 接入指南（旧课题名称）\n", encoding="utf-8"
    )
    assert rb._extract_project_title(legacy_proj) == "旧课题名称"




