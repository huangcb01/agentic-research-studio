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

    client_tsx = (root / "tools" / "paseo-kb" / "index.client.tsx").read_text(encoding="utf-8")
    assert 'name: "superaris"' in client_tsx
    assert ".agents/skills/superaris-research/SKILL.md" in client_tsx

