# Agentic Knowledge Base

个人研究智能体知识库（local-first，单用户，Windows / Linux 双平台，浏览器访问本机 Web 应用）。

核心能力：

1. **材料 → 可编辑知识笔记**：论文 / PPT / 教材 / 录音等自动提炼为带出处锚点的结构化笔记，用户可编辑（AI 永不覆盖用户内容，重生成只替换自动区并出 diff）；
2. **每日论文雷达**：arXiv / OpenReview / bioRxiv 多源可配，兴趣由库内内容 + 反馈推断，每日自动搜集 → 打分 → 应用内 Digest；arXiv 出新版自动提醒；
3. **范围化问答 + 可验证引用**：选中 / 单材料 / 分类 / 全库 / **全局综合**（库级脉络）提问，回答逐条引用并可点跳原文，引用经硬校验；
4. **自动分级分类 + 人工调整**：自动生成分类树，拖拽调整，反馈持续改进；分类可一键**编译为 Wiki 页**（只读派生物）；
5. **规范化 BibTeX**：来源自动获取 / 可编辑 / 按范围批量导出 `.bib`；
6. **Deep Research**：给一个研究问题，后台自动拆解 → 本地 + arXiv/S2 检索 → 入库 → 综合成带核验引用的研究笔记；
7. **知识库体检**：死链 / 孤儿 / 空节 / 索引缺失 + 矛盾 / 重复检测，问题指纹去重、修复自动销账；
8. **双机同步**：`notes/` git 化 + 外部 Syncthing（可一键拉起托管实例），冲突 agent 三方合并 + 回滚。

## 文档

- **功能规划与实现方案（总纲，含全部里程碑状态）**：[docs/PLAN.md](docs/PLAN.md)

## 快速开始（开发）

```bash
uv sync                 # 安装基础依赖
uv run uvicorn app.main:app --reload
# 健康检查
curl http://127.0.0.1:8000/healthz
# 测试（48 例，全离线：mock LLM + hash 嵌入）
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

## 作为 MCP Server 使用

知识库可被 OpenCode / Claude 等外部 agent 以 MCP（stdio）方式只读查询：

```json
{
  "mcpServers": {
    "agentic-kb": {
      "command": "uv",
      "args": ["run", "python", "-m", "app.mcp"],
      "cwd": "/path/to/agentic-knowledge-base",
      "env": { "KB_DATA_DIR": "/path/to/data" }
    }
  }
}
```

工具：`kb_search`（混合检索）、`kb_read_note`（笔记全文）、`kb_read_segment`（片段原文）、`kb_get_bibtex`、`kb_list_categories`。

## 数据布局

```
data/
├─ raw/      原始文件（sha256 内容寻址）——需同步
├─ notes/    markdown 笔记 + 内嵌 .git——需同步（Syncthing 共享此目录）
├─ state/    兴趣画像等状态 JSON——需同步
└─ cache/    kb.db + vectors/（可重建缓存，不同步；rebuild-index 可全量重建）
```