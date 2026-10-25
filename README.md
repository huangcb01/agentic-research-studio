# Agentic Knowledge Base

个人研究智能体知识库（local-first，单用户，Windows / Linux 双平台；界面为 Paseo「知识库」面板，数据走本机 REST API）。

核心能力：

1. **材料 → 可编辑知识笔记**：论文 / PPT / 教材 / 录音等自动提炼为带出处锚点的结构化笔记，用户可编辑（AI 永不覆盖用户内容，重生成只替换自动区并出 diff）；
2. **每日论文雷达**：arXiv / OpenReview / bioRxiv 多源可配，兴趣由库内内容 + 反馈推断，每日自动搜集 → 打分 → 应用内 Digest；arXiv 出新版自动提醒；
3. **问答**：雷达页对单篇论文多轮追问（入库后自动以全文片段为依据）；库级问题由 Paseo 管理 agent 直接检索全库作答（可逐段核验）；
4. **自动分级分类 + 人工调整**：自动生成分类树，拖拽调整，反馈持续改进；分类可一键**编译为 Wiki 页**（只读派生物）；
5. **规范化 BibTeX**：来源自动获取 / 可编辑 / 按范围批量导出 `.bib`；
6. **Deep Research**：给一个研究问题，后台自动拆解 → 本地 + arXiv/S2 检索 → 入库 → 综合成带核验引用的研究笔记；
7. **知识库体检**：死链 / 孤儿 / 空节 / 索引缺失 + 矛盾 / 重复检测，问题指纹去重、修复自动销账；
8. **双机同步**：`notes/` git 化 + 外部 Syncthing（可一键拉起托管实例），冲突 agent 三方合并 + 回滚；
9. **片段逐段纠错**：来源详情页对解析/转写片段逐段编辑（改文本 + 重嵌入）；
10. **来源原件查看**：PDF / 附件经系统浏览器打开（内嵌 webview 无 PDF 渲染器），来源详情可逐段跳转页码。

## 文档

- **功能规划与实现方案（总纲，含全部里程碑状态）**：[docs/PLAN.md](docs/PLAN.md)

## 快速开始（开发）

```bash
uv sync                 # 安装基础依赖
uv run uvicorn app.main:app --reload
# 健康检查
curl http://127.0.0.1:8000/healthz
# 测试（79 例，全离线：mock LLM + hash 嵌入）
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

**compose 现在默认开启认证**：compose 绑定 `0.0.0.0`，应用护栏在绑定非本机地址时强制要求认证，因此 `KB_AUTH_ENABLED` 默认为 `true`——**必须在 `.env` 里设置 `KB_AUTH_PASSWORD`，否则容器拒绝启动**。仅本机使用、不想设口令时，改用原生运行（`uv run uvicorn app.main:app`，默认绑定 127.0.0.1 可不认证）。

> **安全提示**：认证启用且绑定非回环地址时，服务走**明文 HTTP**，API token（30 天有效）由口令派生——同一局域网内理论上可被抓包。个人本地工具通常可接受；需多机跨网段访问时，建议前置反向代理加 TLS（或走 VPN，当前双机经 Tailscale）。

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
      "cwd": "/path/to/agentic-knowledge-base",
      "env": {
        "KB_DATA_DIR": "/path/to/data",
        "KB_MCP_TOKEN": "<与 .env 中 KB_MCP_TOKEN 一致>"
      }
    }
  }
}
```

- **只读工具（恒开放）**：`kb_search` / `kb_list_sources` / `kb_read_note` / `kb_read_segment` / `kb_get_bibtex` / `kb_list_categories` / `kb_latest_digest`
- **写 / 任务工具（门控）**：需 ① `.env` 设 `KB_MCP_WRITABLE=1`，② 客户端在进程 env 注入与之一致的 `KB_MCP_TOKEN`。缺任一项时这些工具不暴露、调用被拒：
  - 笔记：`kb_create_note` / `kb_write_note` / `kb_update_section`（仅 auto 区，用户手写内容不被触碰）/ `kb_delete_note`
  - 分类：`kb_create_category` / `kb_set_category`（空串=取消归类）/ `kb_merge_category`
  - 来源：`kb_delete_source` / `kb_merge_source` / `kb_edit_segment`（片段纠错+重嵌入）
  - 任务（detached worker，`kb_job_status` 查询）：`kb_ingest_file` / `kb_run_radar` / `kb_run_lint` / `kb_run_weekly` / `kb_run_version_check` / `kb_compile_wiki`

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