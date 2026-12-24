# Agentic Research Studio (ARS)

本地优先的个人多 Agent 科研工作台（local-first，单用户，Windows / Linux 双平台；以 Paseo 插件 `paseo-ars` 为唯一用户界面，FastAPI 作为本机后台服务），将**个人研究知识库、每日论文雷达、统一文献调研**与 **SuperARIS / ARIS 多 Agent 科研课题协作**打通为完整闭环。

核心能力：

1. **材料 → 可编辑知识笔记**：论文 / PPT / 教材 / 录音等自动提炼为带出处锚点的结构化笔记，用户可编辑（AI 永不覆盖用户内容，重生成只替换自动区并出 diff）；
2. **每日论文雷达**：arXiv / OpenReview / bioRxiv 多源可配，兴趣只由分类树「论文」子树中的论文来源生成（不读取附件或其他笔记）+ 反馈推断，每日自动搜集 → 打分 → 应用内 Digest；arXiv 出新版自动提醒；
3. **问答与论文深读**：雷达页对单篇论文多轮追问（入库后自动以全文片段为依据），或一键「问 agent ↗」发起详细介绍与深读会话；库级问题由 Paseo 管理 agent 直接检索全库作答（可逐段核验）；
4. **自动分级分类 + 人工调整**：自动生成分类树，拖拽调整，反馈持续改进；分类可一键**编译为 Wiki 页**（只读派生物）；
5. **规范化 BibTeX**：来源自动获取 / 可编辑 / 按范围批量导出 `.bib`；
6. **统一深度文献调研（`/research`）**：在 agent composer 输入 `/research <问题>` 注入 `.agents/skills/ai-paper-research/` 调研内核（支持 arXiv / Semantic Scholar / OpenAlex / Crossref 可复现检索、去重与引用核验），完成调研后自动写回 KB 并在 Paseo 右侧分屏打开调研笔记；在课题工作区内自动双写课题 `RESEARCH_BRIEF.md` 与 `research-wiki/`；
7. **多 Agent 科研课题工作台（SuperARIS + ARIS）**：Paseo 独立「科研课题」面板支持从研究笔记一键立项、创建独立课题工作区（`projects/<slug>/`）、拉起 `main` / `engineer` / `writer` 三角色团队，查看阶段流水线、待决策回报、交接文档与 Token 用量；
8. **知识库体检**：死链 / 孤儿 / 空节 / 索引缺失 + 矛盾 / 重复检测，问题指纹去重、修复自动销账；
9. **双机同步**：`notes/` git 化 + 外部 Syncthing（可一键拉起托管实例），冲突 agent 三方合并 + 回滚；
10. **片段逐段纠错与原件查看**：来源详情页对解析/转写片段逐段编辑（改文本 + 重嵌入），PDF / 图片在 Paseo 文件标签页直接预览，支持逐段跳转页码。

## 文档

- **功能规划与实现方案（总纲，含全部里程碑状态）**：[docs/PLAN.md](docs/PLAN.md)

## 快速开始（Paseo）

```bash
uv sync                 # 安装基础依赖
uv run uvicorn app.main:app --reload
# 然后在 Paseo 安装 tools/paseo-ars，并打开本仓库工作区的「知识库」与「科研课题」面板
# 面板会自动探活并按需启动本地后台；上面的命令也可用于开发调试
# 健康检查（可选）
curl http://127.0.0.1:8000/healthz
# 测试（全离线：mock LLM + hash 嵌入）
uv run pytest
# 代码风格
uv run ruff check app/ tests/
```

模型端点（强/廉价 LLM、嵌入服务）通过 `.env` 配置，模板见 `.env.example`（含雷达多源、忽略规则、VLM、whisper、飞书/SMTP 推送等全部可选项）。

可选本地能力：

```bash
uv sync --extra local   # faster-whisper（录音转写）
```

未配置 LLM 端点时应用以 **mock 模式**运行（占位输出），整条流水线可离线跑通。

## 部署（Docker Compose）

```bash
cp .env.example .env    # 填入 LLM 网关等配置（可全空，以 mock 模式运行）
docker compose up -d    # 数据落在 kb-data 卷
```

个人模式不提供登录或身份认证。Docker 端口默认只绑定宿主机 `127.0.0.1`，配合 Paseo 在同一台机器使用；如需改变访问范围，应自行增加网络隔离。

## 双机同步（Syncthing）

- 用 Syncthing **同步整个 `data/` 目录（忽略 `data/cache` 子目录）**——kb.db + vectors/ 是可重建缓存，不同步；从机收齐文件后在设置页执行一次「重建索引」即可闭环。
- 主从由**每台机器各自 `.env` 里的 `KB_IS_PRIMARY`** 决定（一主一从；只有主节点跑雷达/周报/体检等定时任务）。**不要依赖同步目录里的 settings.json 配置主从**——设置 API 已不再支持修改 `is_primary`（返回 400），写进共享的 settings.json 会造成双主。
- `notes/` 是 git 仓库（保存自动 commit），`.git` 一并同步；冲突走 agent 三方语义合并，设置页「同步」面板可审查 / 回滚。

## 嵌入模型

默认本地 bge-m3（Ollama；未起 Ollama 时自动降级 hash 嵌入）。**更换 `KB_EMBED_MODEL`（嵌入维度变化）后需在界面执行一次「重建索引」**——向量表 schema 绑定创建时的维度，旧向量与新模型不兼容。

## 作为 MCP Server 使用

知识库可被 OpenCode / Claude / Paseo 等外部 agent 以 MCP（stdio）方式查询与**全权管理**：

```json
{
  "mcpServers": {
    "agentic-kb": {
      "command": "uv",
      "args": ["run", "python", "-m", "app.mcp"],
      "cwd": "/path/to/agentic-research-studio",
      "env": {
        "KB_DATA_DIR": "/path/to/data"
      }
    }
  }
}
```

若 `.env` 设置了 `KB_MCP_TOKEN`，外部 agent 再注入同值即可启用额外的进程间写入保护；个人 Paseo 本机使用不需要该变量。

- **只读工具（恒开放）**：`kb_search` / `kb_list_sources` / `kb_read_note` / `kb_read_segment` / `kb_get_bibtex` / `kb_list_categories` / `kb_latest_digest` / `kb_paper_ask`
- **写 / 任务工具（可选开启）**：`.env` 设置 `KB_MCP_WRITABLE=1` 即可在个人 Paseo 工作区使用；`KB_MCP_TOKEN` 只作为外部 agent 的可选进程间门控，不是用户登录：
  - 笔记：`kb_create_note` / `kb_write_note` / `kb_update_section`（仅 auto 区，用户手写内容不被触碰）/ `kb_delete_note`
  - 分类：`kb_create_category` / `kb_set_category`（空串=取消归类）/ `kb_merge_category`
  - 来源：`kb_delete_source` / `kb_merge_source` / `kb_edit_segment`（片段纠错+重嵌入）
  - 任务（detached worker，`kb_job_status` 查询）：`kb_ingest_file`（支持 `path` / `url` / `arxiv_id`） / `kb_run_radar` / `kb_run_lint` / `kb_run_weekly` / `kb_run_version_check` / `kb_compile_wiki`

写操作与 Paseo 面板走同一 `persist_note` / `pipeline` 通道：auto/用户区分离、版本历史、git 自动提交、向量重算全部一致；任务状态落 `jobs` 表，面板「设置」页 `/api/jobs` 同源。

配套只读 CLI（Paseo 插件仪表盘 / 巡检用，不依赖 uvicorn）：

```bash
uv run python -m app.kbstat                 # 状态快照 JSON（服务探活/统计/雷达/事件/任务）
uv run python -m app.kbstat search --kind notes|sources --q 查询   # 附件源检索
```

## 数据布局

```
data/
├─ notes/    层级化笔记区 + 内嵌 .git——需同步（Syncthing 共享此目录）
│   ├─ <note_id>/note.md        每笔记一个目录，固定文件名
│   ├─ <note_id>/<附件>          该笔记引用来源的原件（原始名或用户指定名；磁盘上可直接改名，系统按内容哈希自愈）
│   ├─ _incoming/<sha256>       入库暂存（prepare 落盘 → run_ingest 移入笔记目录）
│   └─ _unfiled/<source_id>/    无笔记来源的原件家
├─ state/    兴趣画像等状态 JSON——需同步
└─ cache/    kb.db + vectors/（可重建缓存，不同步；rebuild-index 可全量重建）
```

## SuperARIS + ARIS 课题联动（子树集成）

本仓库通过 `git subtree --squash` 集成了 `third_party/aris` 与 `third_party/superaris`（后者已作为 editable 依赖纳入 `.venv`），科研课题集中存放在 `projects/<课题名>/`（默认被主仓库 `.gitignore` 忽略，互不污染）。

- **免敲命令（推荐）**：项目内置 skill `.agents/skills/superaris-research/SKILL.md`，在 Paseo 对话框直接用自然语言或输入 `/superaris <指令>`（如 `/superaris 新建课题 llm-kv-cache`、`/superaris 查看课题进展`）即可由 agent 代跑。
- **手动 CLI**：也可直接运行配套命令 `ars`（或 `kb-research`，二者等价）：

```bash
# 1. 创建课题目录，自动写入 Claude (.mcp.json) / Codex (.codex/config.toml) 的 kb MCP 与协作指引
uv run ars init my-topic

# 2. 校验 ARIS 子树、KB MCP 实时握手与课题配置
uv run ars doctor my-topic

# 3. 预览或启动 SuperARIS（自动注入 SUPERARIS_ARIS_REPO=third_party/aris）
uv run ars start my-topic --plan
uv run ars start my-topic

# 其他 SuperARIS 命令透传（如 brief / board / usage / 交互向导）
uv run ars superaris brief projects/my-topic
uv run ars list
```

### 同步上游子树更新

```bash
git update-index -q --refresh
git fetch --no-tags aris main && git subtree pull --prefix=third_party/aris aris/main --squash
git fetch --no-tags superaris main && git subtree pull --prefix=third_party/superaris superaris/main --squash
```
