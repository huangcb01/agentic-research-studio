---
name: ai-paper-research
description: 对人工智能和机器学习论文进行可复现的检索、筛选、全文证据分析、引用核验和研究笔记整理。适用于论文综述、方法比较、benchmark 调研、研究空白分析和 AI 方向的技术调研。
license: MIT-derived adaptation of K-Dense Scientific Agent Skills
metadata:
  source: https://github.com/K-Dense-AI/scientific-agent-skills
  source_skills: paper-lookup, research-lookup, literature-review
  last-adapted: "2026-11-06"
---

# AI Paper Research

这是 K-Dense Scientific Agent Skills 中论文检索、研究证据包和文献综述方法的项目级适配版。它把检索范围、证据记录和研究笔记接到当前知识库的 MCP 工具上。

## 研究范围

只使用与人工智能和机器学习研究直接相关的学术来源。外部检索来源包括：

- arXiv：`cs.AI`、`cs.LG`、`cs.CL`、`cs.CV`、`cs.NE`、`stat.ML`；
- Semantic Scholar：论文元数据、引用关系、开放获取链接；
- OpenAlex：论文元数据、主题、作者、机构、引用关系；
- Crossref：DOI、期刊/会议元数据和出版信息；
- Hugging Face Papers：AI 论文的补充发现和热度线索。

查询时保留论文标题、作者、年份、venue、DOI、arXiv ID、Semantic Scholar ID、摘要、PDF 或 HTML 链接以及检索日期。区分已同行评审论文、会议论文、期刊论文、workshop 论文和预印本。

详细规则按需读取：

- [references/source-policy.md](references/source-policy.md)：AI 论文来源、类别、venue 和记录字段；
- [references/arxiv.md](references/arxiv.md)：arXiv 查询式、类别和 Atom 字段；
- [references/openalex.md](references/openalex.md)：OpenAlex 查询和过滤；
- [references/semantic-scholar.md](references/semantic-scholar.md)：Semantic Scholar 查询和引用关系；
- [references/crossref.md](references/crossref.md)：DOI 与出版元数据；
- [references/search-strategy.md](references/search-strategy.md)：多源检索、去重和查询记录；
- [references/review-workflow.md](references/review-workflow.md)：综述阶段和证据矩阵；
- [references/citation-verification.md](references/citation-verification.md)：引用支持和核验。

## 工作流程

### 1. 界定问题

把用户问题改写成一个明确的 AI/ML 研究问题，确定：

- 研究对象和技术边界；
- 时间范围；
- 需要比较的任务、模型、数据集或 benchmark；
- 需要回答的子问题；
- 需要排除的应用背景或无关方法。

先给出简短检索计划，复杂任务再开始检索。

### 2. 多源检索

至少使用两个互补的学术来源。为每个来源记录查询式、过滤条件、日期和结果数量。

- arXiv 查询应使用 AI/ML 类别和 `submittedDate` 或版本日期过滤；
- Semantic Scholar、OpenAlex 和 Crossref 用标题、关键词、作者、年份、venue 或 DOI 交叉确认；
- 发现一篇关键论文后，追踪其 references、citations、related papers 和代码仓库；
- 不能把搜索结果片段或单个数据库返回视为完整证据覆盖。

查询可以使用中英文术语、同义词、缩写、方法名称、任务名称和 benchmark 名称。为每条候选记录保留稳定标识符，不能只靠标题去重。

### 3. 去重和筛选

按以下顺序合并记录：DOI、arXiv ID、Semantic Scholar ID、标准化标题和作者。区分同一工作的预印本、会议版本、期刊扩展版和修订版本，避免重复计数。

为每篇候选论文记录：

- 纳入或排除决定；
- 决定理由；
- 论文与研究问题的关系；
- 是否拿到全文；
- 是否有代码、数据集或 benchmark；
- 证据质量和可能的版本/撤稿风险。

### 4. 获取和阅读全文

不要只凭标题和摘要完成方法、实验或结论判断。优先使用合法可访问的 arXiv PDF/HTML、开放获取版本或论文官方网站。

对选中的论文，如果需要保存到知识库：

1. 调用 `kb_ingest_file`，传入 `arxiv_id`、论文 URL 或本地 PDF 路径，`source_type` 使用 `paper`，已知时传 `external_id`；
2. 用 `kb_job_status` 等待入库完成；
3. 用 `kb_read_segment` 回读方法、实验和结论对应的来源片段；
4. 只把实际读过并能支持报告论断的论文作为核心证据。

如果全文无法获取，保留元数据并明确标注“仅有摘要/元数据”，不要把它当成全文证据。

### 5. 证据矩阵和综合

把研究结果按主题、方法路线、任务、数据集、模型规模、训练/推理设置、指标、主要结果、局限和开放问题组织起来。避免逐篇罗列摘要，必须跨论文比较和综合。

每条重要结论都要能回到：

- 知识库来源片段；或
- 外部论文的稳定链接、DOI 或 arXiv ID；
- 对于推断，明确写成推断而不是论文事实。

区分“论文作者声称的结果”“跨论文归纳结果”和“当前 agent 的分析”。不要把引用存在当成论断已经得到支持；需要核对引用是否真的支持该论断。

### 6. 保存研究笔记

研究完成后，除非用户只要求对话回答，否则创建一篇独立研究笔记：

```text
kb_create_note(
  title="研究：<主题>",
  note_type="research",
  source_ids=["已入库论文的 source_id"]
)
```

然后用 `kb_write_note` 写入完整 Markdown。笔记至少包含：

1. 问题定义和研究范围；
2. 检索来源、查询式和日期；
3. 论文筛选标准和覆盖限制；
4. 研究主线和方法对比；
5. 关键证据、实验结果和引用；
6. 局限、争议和开放问题；
7. 参考论文清单和代码/数据集链接。

库内证据使用真实锚点格式 `[[@src:SOURCE_ID#SEQ]]`。没有对应来源片段时，不要伪造锚点。

`kb_create_note` 与 `kb_write_note` 都会返回 `note_id`、`rel_path`（仓库内相对路径）和 `abs_path`（绝对路径）。保存完研究笔记后，在最终给用户的回复中**必须明确输出**：

- 笔记 `note_id`；
- 笔记文件路径（`rel_path` 和 `abs_path`）以及可直接点击的 Markdown 文件链接（例如 `[研究：<主题>](file://<abs_path>)`；若路径含空格或括号，对链接目标做 URL 编码或同时附上反引号裸路径，确保 Paseo 与终端都能直接打开）；
- 课题模式下同时输出同步更新的 `RESEARCH_BRIEF.md` 与 `research-wiki/query_pack.md` 路径及链接。

## 当前知识库工具

优先使用这些 MCP 工具：

- `kb_search`：检索本地论文和来源片段；
- `kb_list_sources`：核对来源标题、作者、类型和外部 ID；
- `kb_read_segment`：读取可引用的原文片段；
- `kb_get_bibtex`：获取来源的 BibTeX；
- `kb_ingest_file`：把选中的论文 PDF/HTML 来源入库；
- `kb_create_note` / `kb_write_note`：保存研究笔记；
- `kb_set_category`：将来源或笔记放入合适的论文分类。

`kb_search` 返回的片段必须通过来源元数据核对后再使用。研究笔记只关联实际入库的来源，不要把临时搜索结果伪装成知识库来源。

## 可复用脚本

脚本位于 `<KB仓库根>/.agents/skills/ai-paper-research/scripts/`（在课题子目录 `projects/<slug>/` 中运行时使用仓库根绝对路径或 `../../.agents/skills/ai-paper-research/scripts/`），用于可复现的外部检索和记录处理：

- `search_arxiv.py`：按 AI 类别和日期检索 arXiv；
- `search_openalex.py`：检索 OpenAlex works；
- `search_semantic_scholar.py`：检索 Semantic Scholar；
- `normalize_records.py`：按 DOI、arXiv ID、Semantic Scholar ID 和标题去重；
- `verify_citations.py`：离线检查记录字段，或在线核对 DOI 元数据；
- `extract_paper_text.py`：在安装 PyMuPDF 时从 PDF 提取文本。

脚本只负责确定性的数据处理，不替代 agent 对论文相关性、方法质量和证据强度的判断。完整命令和字段见对应的 `--help` 输出。

## 与 SuperARIS / ARIS 课题的双向联动（上下文自适应）

本 skill 同时服务于**个人知识库日常调研**与**科研课题立项/持续调研**，根据当前工作区自动切换沉淀方式：

1. **判断当前工作区**
   - 若当前目录位于 `projects/<slug>/` 或包含 `KB_INTEGRATION.md` / `.aris/`，判定为**课题模式**；
   - 否则判定为**知识库模式**。
2. **知识库模式（KB 根目录）**
   - 按上述流程完成调研，论文入库 KB，保存独立研究笔记（`note_type="research"`），并在最终回复中输出 `note_id`、笔记路径（`rel_path` / `abs_path`）与可点击链接；
   - 调研完成后，若该方向具备进一步做实验或发论文的潜力，可提醒用户：可在「科研课题」面板新建课题时直接关联该 `note_id`，或运行 `uv run kb-research init <slug> --from-note <note_id>` 一键立项。
3. **课题模式（`projects/<slug>/` 独立工作区）**
   - **调研前先读课题上下文**：先检查当前课题的 `RESEARCH_BRIEF.md`、`HANDOFF.md` 与 `research-wiki/`，再结合个人 KB（`kb_search` / `kb_read_note` / `kb_read_segment`）避免重复检索；
   - **共用检索与证据内核**：默认使用本 skill 的多源脚本（arXiv / OpenAlex / Semantic Scholar）+ 去重/引用核验；如需要更广的扩展数据源（DeepXiv / Exa / Gemini 等），可叠加参考 `<KB仓库根>/third_party/aris/skills/research-lit/SKILL.md`；
   - **双写沉淀（KB + 课题文档同步）**：
     1. 个人 KB 侧：高价值论文经 `kb_ingest_file` 入库，调研综合沉淀为 KB 研究笔记（`note_type="research"`）供跨课题长期复用；
     2. 课题侧：同步写入或更新当前课题的 `RESEARCH_BRIEF.md`（保留用户已有背景与决策，补充文献脉络、研究空白、核心论文与 KB `source_id` 对照表）及 `research-wiki/query_pack.md`（检索查询式、纳入/排除记录与关键证据索引），以便 ARIS 下游的 `idea-creator`、`novelty-check`、`experiment-plan`、`paper-write` 无缝接棒。

## 结束条件

研究不能只以“搜索过几次”作为完成标准。完成前检查：

- 检索来源、查询式和日期是否记录；
- 候选论文是否去重；
- 关键论文是否实际读过全文或明确标注全文不可得；
- 主要论断是否有可追溯证据；
- 预印本和同行评审论文是否区分；
- 研究笔记是否已经保存，并在最终回复中明确输出了 `note_id`、笔记文件路径（`rel_path` / `abs_path`）及可点击文件链接（课题模式同时输出 `RESEARCH_BRIEF.md` 与 `research-wiki/query_pack.md` 路径）；
- 不确定结论和覆盖限制是否向用户说明。

如果证据不足，输出当前能确认的结论、缺失证据和下一步检索建议，不要用流畅文字掩盖检索缺口。
