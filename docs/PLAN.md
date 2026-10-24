# Agentic Knowledge Base — 功能规划与实现方案

**版本**：v1.3（2026-10-24）
**状态**：M0–M5（MVP）+ P1 + P2 全部落地 + 独立审查修复批次 + P3 Agent 接口重构（MCP 读写/worker/kbstat 已落地，Paseo 插件与计划任务接入中）；里程碑与实现状态见第 6 节，变更见第 10 节。

---

## 1. 目标与定位

个人研究智能体知识库。用户是大语言模型方向的研究者，系统要完成四个核心要求：

1. 给出原始材料（论文、课程教材、PPT、录音等）→ 自动提炼**可编辑**的知识笔记；
2. 每天自动搜集与用户研究方向相关的论文（近期具体方向**由库内已有内容 + 推荐历史反馈推断**），提炼笔记草稿并推荐；
3. 可对**选定的材料/笔记内容**提问，也可在**全库**提问，回答必须给出**准确、可验证的依据**；
4. **自动分级分类**存放所有材料与笔记，用户可调整，调整反馈要能改进后续分类。

**已确认的关键决策**（讨论结论，不再变更除非明确要求）：

| # | 决策 |
|---|---|
| D1 | **新建 local-first 应用**（不 fork 现成项目）；复用各开源项目的思想与 MIT/Apache 代码 |
| D2 | **混合模型**：笔记写作/QA/综合走 API 强模型（OpenAI 兼容端点），嵌入/重排/分类/去重走本地小模型 |
| D3 | **Web 应用**：浏览器访问本机 `http://localhost:8502`；Windows / Linux 双平台一等支持 |
| D4 | **推送渠道**：MVP 仅应用内 Digest（飞书/邮件留扩展点，P2） |
| D5 | **双机同步用外部 Syncthing**（用户已有）：`notes/` git 化 + 应用检测冲突 + **agent 三方语义合并**；`kb.db`/`vectors/` 永不同步（可重建索引） |
| D6 | **上传走应用内**（拖拽/URL/arXiv ID），不做系统文件夹监听 |
| D7 | **检索做成 agent 工具调用**：不用用户原 query 固定召回，由 LLM 在 agent 循环中生成/改写查询、多轮补充检索 |
| D8 | **Deep Research 自研薄实现**：在我们的框架（笔记/锚点/分类/画像）内重新实现，协议参考 PaperQA2，网络腿可选项调 GPT-Researcher |
| D9 | 已移除：系统文件夹监听、音频播客化 |
| D10 | 单用户；笔记/Digest 默认中文输出（术语保留英文）；`data/` 目录整体可迁移 |

## 2. 功能清单（最终）

### MVP（M0–M5）

| 模块 | 功能 |
|---|---|
| 入库 | 应用内上传（拖拽 / URL / arXiv ID）；解析器：PDF（双栏/表格感知）、PPT（逐页文本+截图）、MD/TXT（标题结构）；**入库去重与版本合并**（精确 ID → 标题嵌入 → 全文 hash）；**segment 级纠错 UI**（解析/转写结果可逐段修改后再入库）；内容寻址文件存储 |
| 笔记 | 按材料类型的结构化模板（概括/要点/方法/结论/术语/与已有知识的联系/遗留问题）；强模型生成草稿；**auto/user section 硬隔离**（AI 永不覆盖用户段，重生成出 diff 供确认）；锚点面板（页码/slide 定位，悬停看原文）；版本历史（ai/user/merge 三种 actor） |
| 分类 | 冷启动自动两级树（嵌入聚类 + LLM 命名）；增量分类（嵌入最近邻 + LLM 校验 + 反馈 few-shot）；拖拽改父/改名/合并/锁定（`user_locked`）；质心在线更新；定期重分类任务 |
| 问答 | **agent 化检索**（search 是工具，query 由 LLM 生成与改写，支持中英变体/同义/术语；工具内部 = BM25+向量混合 + 重排 + scope 硬约束）；四种 scope（选段/单材料/分类/全库）；多轮证据补充；**引用验证硬步骤**（逐条回读校验支撑度，不足则补检或删引）；证据面板点跳原文；证据不足时明确拒答；中英跨语言问答（验收项） |
| 雷达 | arXiv（类别可配）+ HF Daily Papers 抓取；兴趣画像 v1（库内主题树 + 钉住主题 + 14 天行为反馈，短/长期窗口、漂移上限）；打分（兴趣×时效×热度，黑名单，全库去重）；每日 Digest（TL;DR + **"为什么推给你"（关联库内 Top3 笔记）** + 前 3 篇精简笔记草稿 + 自动 BibTeX）；反馈（精读/以后/忽略/拉黑/自然语言）当日回写画像；仅主节点运行 |
| BibTeX | DOI→Crossref、arXiv→S2/arXiv、ISBN→Open Library、网页→@misc，其余 LLM 抽取；pybtex 规范化与校验；来源页面板（查看/编辑/重新抓取，`auto/verified/manual` 状态，人工编辑不被覆盖）；**按范围批量导出 .bib**（全库/分类/某笔记引用/已入库雷达论文）；笔记内 `@key` 插入 |
| 同步 | `notes/` git 化（保存自动 commit，`.git` 一并经 Syncthing 同步）；变更自动 pull/rebase；**agent 冲突三方语义合并**（user 段优先、auto 段语义融合、附合并说明）+ 审查面板 + 一键回滚；`rebuild-index`（从文件全量重建 DB/向量）；一主一从配置 |
| 其他 | 设置页（arXiv 类别/模型端点/Digest 大小/主从/认证）；备份导出（zip）；README 与部署文档；绑定非本机地址时强制认证 |

### P1（MVP 之后，按顺序）——已全部落地 ✅

1. ✅ **MCP Server**（只读工具：kb_search / kb_read_note / kb_read_segment / kb_get_bibtex / kb_list_categories；stdio JSON-RPC 2.0，`python -m app.mcp`）——让外部 agent（OpenCode/Claude 等）直接查询知识库
2. ✅ **Deep Research 按需模式**（`research_agent`：分解子问题 → 本地库检索 + arXiv/S2 检索 → 去重入库 → 综合成带引用报告 → 锚点引用核验 → 研究笔记 type=research；后台 job，进度可查）
3. ✅ **每周回顾报告**（`weekly_agent`：汇总一周新增/反馈 + 画像漂移，产出周报笔记 type=report；同周幂等）
4. ✅ **Knowledge Compilation 视图**（对一个分类生成 Wiki 页，只读派生物存 `compilations` 表，rev+1 可重新生成）
5. ✅ **问答思考深度档位**（快速 4 轮 / 深答 12 轮，前端「深度」开关）
6. ✅ **知识库体检 lint**（死链/孤儿笔记/空章节/索引缺失 + LLM 矛盾/重复检测；指纹去重，消失即修复；定时 + 手动 + 前端体检页）
7. ✅ **录音入库**（faster-whisper 本地转写，`--extra local`；未安装时上传友好报错）
8. ✅ **PPT 图表 VLM 理解**（幻灯片截图过 VLM 生成图注并入 segment，最多 6 张，未配置 VLM 时静默跳过）

### P2——已全部落地 ✅

1. ✅ 原件内联查看（浏览器原生渲染：iframe 内联原件，支持片段 → 页码 `#page` 跳转，非自研阅读器）+ 划词高亮（片段级高亮 `pdf_highlights`，可挂笔记 note_id 作人工锚点，来源页逐段操作）+ **划词翻译**（`/api/sources/translate`，glossary 术语缓存保证全库译法一致）
2. ✅ 雷达多源扩展（OpenReview / bioRxiv，`radar_sources` 配置化，单源失败不阻塞）+ 忽略规则（`radar_ignore_globs`，glob 匹配标题/作者）
3. ✅ arXiv 版本跟踪（`versiontrack` 定时 + 入库时记录版本；新版 → 推荐流提醒 + agent 变更 diff 摘要 + 雷达页「版本更新」面板）
4. ✅ 全局型问答（`/api/qa/global`：分类树 map-reduce 库级综合 + 引用硬校验；前端「全局综合」模式）
5. ✅ 托管 Syncthing 实例启动器（`/api/admin/sync/syncthing` 探活 + 一键拉起；解冲突代码路径不变，未安装时给手动指引）
6. ✅ 飞书/邮件推送扩展点落地（`app/push`：飞书 webhook + SMTP，未配置时 no-op 并记事件日志；日报尾部推送）

### P3——Agent 接口重构（2026-10-24）——落地中 🚧

定位：日常经营入口从 Web 问答页扩展到外部 agent（Paseo/OpenCode），知识库可被 agent **全权管理**；uvicorn 降为可选运行时（入库/PDF 浏览/精修仍走 Web）。

1. ✅ **MCP 写/任务工具（token 门控）**：`.env` `KB_MCP_WRITABLE=1` + 客户端进程 env 注入一致 `KB_MCP_TOKEN` 才暴露；写 10（create/write/update_section/delete note、create/set/merge category、delete/merge source、edit_segment）+ 任务 5（ingest_file/run_radar/run_lint/run_version_check/job_status）；写路径与 Web 共用 `persist_note`/`pipeline`（版本/git/向量/用户区保护一致）；片段纠错、删/并来源、删笔记提取为 pipeline/service 共享函数
2. ✅ **detached worker**（`app/workers/`）：radar / ingest / lint / version-check / weekly / compile 六个任务模块，`start_new_session` 子进程不随 MCP/agent 会话消亡、不阻塞 stdio；状态复用 `jobs` 表（MCP `kb_job_status`、Web `/api/jobs`、面板三处同源），worker 结束追加 `RESULT: <json>` 供结构化提取
3. ✅ **只读状态 CLI**（`app/kbstat.py`）：快照（服务探活/统计/雷达/事件/任务）+ `search`（笔记/来源文本快照，附件源用），不依赖 uvicorn
4. ✅ **调度器接管开关**：`KB_SCHEDULER_ENABLED=false` 时 APScheduler 整体不启动（定时任务由 Paseo 计划任务接管，避免双跑）
5. 🚧 **Paseo 插件**（`tools/paseo-kb/`）：创建钩子向 KB workspace 的 agent 注入 MCP + token + 权限收紧；工作区仪表盘面板（kbstat）；笔记/来源附件源
6. 🚧 **Paseo 计划任务 ×4**：每日雷达 / 周报 / 体检 / 版本跟踪（cron 与原 APScheduler 一致）

## 3. 架构

### 3.1 组件图

```
Web UI (Next.js 15, 由 FastAPI 托管静态构建)
  材料库 · 笔记编辑器(锚点面板) · 分类树(拖拽) · 每日 Digest · 问答(SSE 流式) · 设置 · 冲突审查
   │  REST + SSE
FastAPI 后端 (Python 3.12, uv)
  ├─ api/        REST 路由
  ├─ agents/     AgentRunner（共享工具调用循环）+ 各 agent + prompts
  │    ├─ qa_agent（交互，SSE）        ├─ note_writer（批处理）
  │    ├─ research_agent（P1，后台）   ├─ classifier（批处理）
  │    ├─ radar（定时）                ├─ sync_resolver（冲突合并）
  │    └─ linter（P1，定时）
  ├─ qa/retrieval.py   混合检索（BM25 + LanceDB 向量）+ 重排 + scope 约束
  ├─ ingest/     解析器 · 去重 · segment 生成
  ├─ notes/      模板 · 生成 · auto/user 段 · 锚点 · 版本 · BibTeX
  ├─ classify/   树 · 聚类 · 反馈
  ├─ discovery/  arxiv/hf 抓取 · 画像 · 打分 · digest · 反馈
  ├─ sync/       git notes · 冲突 · rebuild-index
  ├─ scheduler/  APScheduler（仅主节点）
  └─ core/       db(SQLite+FTS5) · store(内容寻址) · vectors(LanceDB) · llm(强/廉价) · tasks(队列)
存储
  data/raw/（sha256 文件） data/notes/（*.md，git 仓库） data/kb.db data/vectors/
模型
  本地: bge-m3(嵌入) · bge-reranker-v2-m3(重排) · faster-whisper(P1 音频)
  API : 强模型(写作/QA/综合) · 廉价模型(抽取/打分/反馈解析)
```

### 3.2 关键设计决策（展开）

**D7 检索工具化（问答是 agent，不是固定管道）**

```
qa_agent(question, scope, depth):
    ctx   = scope_context(scope)            # scope 硬约束：只能检索到 scope 内 segments
    tools = [search, read_segments, list_sources, answer]
    for _ in range(max_turns(depth)):       # 快速档 4 轮 / 深答档 12 轮（P1 档位）
        act = strong_llm(system(ctx), history, tools)
        if   act.tool == "search":          # query 由 agent 自己生成/改写（中文、英文、同义、术语均可）
            results = hybrid_search(act.query, scope)
                        # 工具内部是确定性的: 向量(bge-m3) + BM25(FTS5) → 并集 → 重排(bge-reranker) → top-k
        elif act.tool == "read_segments":   results = read(act.ids)
        elif act.tool == "list_sources":    results = list(scope)
        elif act.tool == "answer":          draft = act; break
    # 验证 pass —— 硬步骤，不是提示词约定
    for c in draft.citations:
        if not span_supports(c.segment, c.claim):
            重新进入循环补检，或删除该引用
    return draft + evidence                 # 证据不足 → 明确"库中无依据"
```

要点：查询改写、多角补检、中英变体都是 agent 的涌现行为；检索工具本身无状态、确定性、可单测。

**D8 Deep Research（框架内重实现，P1）**

```
research_agent(topic, budget):              # 与 qa_agent 共用 AgentRunner，不同工具集与预算
    plan  = strong_llm.decompose(topic)     # 子问题列表
    pool  = []
    for sq in plan (迭代, ≤N 轮):           # 协议参考 PaperQA2: 迭代检索→粗读→精读→综合
        cands = [arxiv_search(q), s2_search(q), web_search?(q)]   # q 由 agent 生成
        pick  = strong_llm.skim(cands)
        for p in pick: ingest(p)            # 走标准入库: 去重 + BibTeX + segments + 嵌入
        pool += read(p)
        if evidence_sufficient(plan): break
    report = strong_llm.synthesize(topic, pool)   # 产出=报告笔记(auto 段) + 来源入库 + 画像信号
    verify_citations(report)
```

web 腿可选调 GPT-Researcher（子进程 + JSON 输出）省工；不整包嵌入 PaperQA2/GPT-Researcher 的原因：产出必须落到我们的笔记/锚点/分类/画像体系里。

**D3/D5 文件即真相**：`raw/` + `notes/*.md`（含 frontmatter）+ 少量状态 JSON = 唯一事实来源；`kb.db`、`vectors/` 是可重建缓存（`rebuild-index` 全量重建，兼作迁移/恢复工具）。

**D4 auto/user 段**：md 内用 `<!-- auto:begin ... -->` 标记 AI 段；"重新生成"只作用于 auto 段并出 diff；回归测试硬守护"用户段永不被覆盖"。

**同步与冲突（D5）**：Syncthing 同步 `notes/` 整目录（含 `.git`）。多数合并由 git 自动完成（pull --rebase 文本合并）；真正冲突 → `sync_resolver` agent 三方语义合并（base 来自 merge-base；user 段优先、auto 段语义融合；附合并说明）→ 自动 commit + 审查面板（可回滚）→ Syncthing 回传。兜底：Syncthing 层 `.conflict` 副本由轻量轮询检测，走同一合并流程（副本只在接收方产生一份，无双重解决竞争）。

### 3.3 数据模型（SQLite）

| 表 | 用途 | 关键字段 |
|---|---|---|
| `sources` | 原始材料 | id, type, title, authors, external_id, **dedup_key**, url, status, meta |
| `source_files` | 同来源多文件（版本/副本） | source_id, raw_path(sha256), version, ts |
| `segments` | 解析片段 | source_id, kind(段/slide/章节/语音段), heading_path, **locator**(page/slide/start_ts/end_ts), text, hash, embed_ref |
| `notes` / `note_sections` | 笔记及其段 | note_id, md_path, category_id / kind(auto/user), heading, body_md, status |
| `anchors` | 溯源 | section_id, segment_id, quote, span |
| `note_versions` | 版本历史 | note_id, rev, content, actor(ai/user/merge), ts |
| `categories` / `category_items` | 分类树与归属 | parent_id, name, centroid_ref, confidence, **user_locked** / item_kind, item_id, score, origin(auto/user) |
| `classification_feedback` | 调整反馈 | item_kind, item_id, from_cat, to_cat, ts |
| `interest_profile` | 兴趣画像 | window(long/short), vector_ref, keywords, pinned, version |
| `papers` / `recommendations` | 论文与推荐 | external_id, source, title, abstract, url, pdf_url / run_id, paper_id, score, **reasons**, note_id, status(read/noted/ignored/blacklisted), feedback |
| `bibliography` | BibTeX | source_id, key, entry_type, fields_json, status(auto/verified/manual) |
| `jobs` | agent 任务 | kind, agent, status, progress, log |
| `qa_sessions` / `qa_messages` | 问答 | scope_json, content, citations_json, ts |
| `events` | 行为流 | actor, action, target, ts |

## 4. 技术栈

| 层 | 选型 | 备注 |
|---|---|---|
| 语言/工具链 | Python 3.12 + **uv**（根项目） | ruff + pytest；mypy P1 起强制 |
| Web | FastAPI + uvicorn；前端 Next.js 15 + TS + Tailwind（M0 末脚手架，静态构建由 FastAPI 托管） | SSE 用 sse-starlette |
| 元数据/全文 | SQLite（stdlib + FTS5） | 简单 schema_version 迁移 |
| 向量 | LanceDB（嵌入式单目录） | 5k segments 检索 < 200ms |
| 本地模型 | bge-m3（嵌入，Ollama 或进程内 sentence-transformers）、bge-reranker-v2-m3（ONNX-CPU）、faster-whisper（P1，`--extra local`） | CPU 可跑，GPU 非必须 |
| API 模型 | OpenAI 兼容端点（newapi 网关），强/廉价双档 | 每任务可单独指定模型 |
| 解析 | PyMuPDF（PDF 双栏/表格）、python-pptx + slide 截图（PPT）、markdownify（网页） | MinerU 为可替换升级项 |
| BibTeX | pybtex + Crossref/S2/OpenLibrary/arXiv API | |
| 调度 | APScheduler（仅主节点） | |
| 部署 | Docker（两平台统一，推荐）/ 原生 Python / WSL2 | 数据目录勿放 WSL 的 /mnt 盘 |
| 双机 | 外部 Syncthing（用户现有实例，KB 加一个文件夹，建议开启文件版本化） | 见 D5 |

## 5. 目录结构

```
agentic-knowledge-base/
├─ pyproject.toml / .python-version / uv.lock / .env.example
├─ README.md / docs/PLAN.md
├─ app/
│  ├─ main.py / config.py
│  ├─ core/        db · store · vectors · llm · tasks
│  ├─ api/         sources · notes · categories · qa · digest · export · admin
│  ├─ ingest/      pipeline · dedup · parsers/{pdf,pptx,mdtext,url}
│  ├─ notes/       templates · generator · sections · anchors · versions · bibtex
│  ├─ classify/    tree · feedback
│  ├─ qa/          retrieval · tools · agent · verify
│  ├─ discovery/   profile · scoring · digest · feedback · sources/{arxiv,hfpapers}
│  ├─ agents/      runtime · qa · research(P1) · note_writer · classifier · sync_resolver · linter(P1) · prompts/
│  ├─ sync/        gitnotes · conflicts · rebuild
│  └─ scheduler/   jobs
├─ frontend/       (M0 末脚手架)
├─ tests/
└─ data/           (gitignored) raw/ notes/ vectors/ kb.db
```

## 6. 实现步骤

### M0 骨架（2–3 天）

1. ~~uv 项目 + pyproject + lock + ruff/pytest 配置~~ ✅（本提交）
2. FastAPI 应用工厂 + `/healthz` + `app/config.py`（pydantic-settings，全部配置项见 .env.example）
3. SQLite schema v1（上表全量）+ `schema_version` 迁移机制 + 种子
4. `core/llm.py`（强/廉价 OpenAI 兼容客户端）、`core/vectors.py`（LanceDB + Embedder/Reranker 接口，ollama|local|openai 三种嵌入实现）、`core/store.py`（sha256 文件存储）、`core/tasks.py`（asyncio 队列 + jobs 表 + `/jobs` API）
5. docker-compose（app + 可选 ollama）+ Dockerfile + `scripts/dev.sh`
6. 前端脚手架（Next.js + Tailwind，五个空页面 + 代理到后端）

**验收**：`uv sync && uv run uvicorn app.main:app` 启动且 `/healthz` 200；前端五页面可达；`docker compose up` 可用；`uv run pytest` 绿。

### M1 入库 + 笔记（~1 周）

1. 解析器：PDF（PyMuPDF，双栏/表格/页码 locator）、PPT（逐页文本 + slide 图片导出）、MD/TXT（标题结构）
2. 上传 API（multipart 拖拽）+ "按 URL / arXiv ID 添加" + sources/source_files 落库
3. **去重与版本合并**：dedup_key（arXiv ID/DOI/ISBN 规范化）→ 标题+作者嵌入相似度 → 全文 hash；命中则挂为新版本/副本
4. **segment 纠错 UI**：segment 列表 + 逐段编辑 + 保存后重嵌入
5. bge-m3 嵌入管道（增量，segment 级）
6. 笔记模板（paper/textbook/slides/generic 四类）+ `note_writer` agent → auto 段草稿 + 锚点抽取（引用必须落在真实 segment 上）
7. 笔记编辑器：md + frontmatter、auto/user 标记、锚点面板（点跳原文定位）、版本历史、"重新生成此节" diff 审批
8. BibTeX 获取/规范化/来源面板（auto/verified/manual，人工编辑不被重抓覆盖）

**验收**：30 页 PDF 入库 → segments/locator 抽检正确；笔记草稿 < 60s；**用户编辑段在重生成后逐字节不变**（回归测试）；重复上传同一论文 → 合并到同一 source；来源 BibTeX 100% 过 pybtex 解析。

### M2 分类（3–5 天）

1. 冷启动：全库 segment 嵌入聚类 → LLM 命名 → 两级树 + "待归类"
2. 增量分类：嵌入最近邻候选 + LLM 校验 + 反馈 few-shot（`classification_feedback`）
3. 树 UI：拖拽改父 / 改名 / 合并 / 锁定
4. 质心在线更新 + 每周重分类任务（仅主节点）

**验收**：50 条目库生成合理两级树；连续 5 次人工调整后同类目命中率提升（抽检）；`user_locked` 节点不被自动移动。

### M3 问答（~1 周）

1. `retrieval.py`：BM25(FTS5) + 向量(LanceDB) 混合 + 重排 + scope 硬约束（工具内部，确定性）
2. agent 工具集：`search`（多 query）/ `read_segments` / `list_sources` / `answer`
3. `qa_agent` 循环（SSE 流式；轮数/预算按 scope 自适应；查询生成与改写全部由 LLM 完成）
4. 四种 scope：选段（编辑器选中 → 携带锚点上下文）/ 单材料 / 分类 / 全库
5. 引用验证 pass + 证据面板（页码/slide/时间戳点跳）+ 拒答策略
6. 中英跨语言验收（中文问 → 英文源 → 中文答）

**验收**：20 题基准（含跨语言、多跳、无答案三类）人评：引用抽检准确率 ≥ 90%；无答案题正确拒答率 ≥ 90%；全库 5k segments 检索 < 200ms。

### M4 雷达（~1 周）

1. fetcher：arXiv（类别/cross-list 可配）、HF Daily Papers
2. 画像：库内主题树 + 钉住主题 + 14 天行为（短/长期窗口、日漂移上限、忽略强降权、黑名单）
3. 打分：profile 余弦 × 时效 × 热度；全库去重（复用 M1 机制）
4. Digest：TL;DR + "为什么推给你"（关联库内 Top3 笔记）+ 前 3 篇精简笔记草稿 + 自动 BibTeX
5. 定时任务（仅 `is_primary`）+ Digest UI + 反馈（精读/以后/忽略/拉黑/自然语言 → 当日回写画像）

**验收**：连续 7 天模拟运行：每日 5–10 篇、零重复；"为什么推给你"引用的库内笔记真实存在且相关；10 条反馈后同批候选重排变化可验证。

### M5 收尾 + 双机同步（2–4 天）

1. 设置页（arXiv 类别 / 模型端点 / Digest 大小 / 主从 / 认证）；绑定非 127.0.0.1 未开认证 → 拒绝启动
2. notes git 化（保存自动 commit）+ 变更自动 pull/rebase + 冲突检测（git 冲突 + Syncthing `.conflict` 副本轮询）+ `sync_resolver` agent 合并 + 审查面板 + 回滚
3. `rebuild-index` API + 备份导出 zip（raw + notes + 状态 JSON + 版本历史）
4. 批量 .bib 导出（全库/分类/某笔记引用/雷达已入库）+ 笔记内 `@key` 插入
5. README/部署文档 + **双机演练**

**验收**：双机并发编辑 → 无数据丢失、冲突自动合并且可回滚；杀掉一台重启另一台 → rebuild-index 后问答结果一致；全库 .bib 100% 可解析。

### P1 / P2（已全部完成 ✅，2026-10-02）

按第 2 节顺序一次性实施并合入。后端模块：`app/mcp.py`（MCP stdio）、`app/agents/{research,report,compile,lint}.py`、`app/discovery/{versiontrack,sources/{openreview,biorxiv}}`、`app/ingest/parsers/audio.py`、`app/push/`、`app/qa/agent.py`（global_ask）、`app/api/{lint,research,compile}.py` + translate/highlights/global 端点。前端：体检/深度研究视图、分类编译、全局问答、高亮/翻译、版本更新面板、Syncthing 状态。迁移 v4（lint_issues/compilations/research_runs）+ v5（highlights.note_id/seq）。测试 `tests/test_p1p2.py` 18 例，全离线（mock LLM + hash 嵌入 + monkeypatch 网络）。

## 7. 全局验收指标

- 引用抽检准确率 ≥ 90%（每条引用可点跳定位原文）
- "AI 不覆盖用户编辑" 回归测试常驻
- 分类调整率随使用周环比下降
- 雷达：去重率 100%、已读率可追踪、反馈生效延迟 ≤ 1 天
- 性能：5k segments 检索 < 200ms；30 页 PDF 笔记生成 < 60s

## 8. 假设

- 单用户；数据规模 ~10⁴ 份材料（SQLite/LanceDB 足够，超量再换 Qdrant）
- WSL2 或原生 Linux/Windows；`data/` 放本机原生文件系统
- 本地模型磁盘 ~4–8GB；CPU 可跑嵌入/重排（GPU 仅加速 ASR）
- 每日 LLM 成本量级：嵌入免费（本地）+ API ~10⁵ token/天

## 9. 复用与许可边界

- **可复制代码**（MIT/Apache）：PaperFlow（推荐闭环）、PaperQA2（引用验证/深度研究协议）、Open Notebook（MCP/多模型配置）、claude-obsidian（vault 结构/溯源账本/lint 思想）、RAGFlow（知识编译/解析）
- **仅借鉴思想**（AGPL）：Khoj/openpaper、QAnything、zotero-arxiv-daily
- 本项目许可：MIT（个人项目，可按需调整）

## 10. 变更记录

- **v1.3（2026-10-24）Agent 接口重构（P3）**：MCP 从只读扩展为读写（10 写工具 + 5 任务工具，`KB_MCP_WRITABLE` + `KB_MCP_TOKEN` 双重门控，缺省纯只读不变）；新增 `app/workers/` detached 任务进程（radar/ingest/lint/version-check/weekly/compile，状态复用 jobs 表）与 `app/kbstat` 只读 CLI；`KB_SCHEDULER_ENABLED` 开关支持调度外移（Paseo 计划任务）；片段纠错/删并来源/删笔记收敛为 pipeline/service 共享函数；Paseo 插件（MCP 注入钩子 + 仪表盘面板 + 附件源）与 4 条计划任务接入外部 agent 经营入口；`tests/test_mcp_write.py` 7 例（含 worker 入库端到端、用户区逐字节保护、token 门控），全量 171 例通过。
- **v1.2（2026-10-02）独立审查修复批次**：P0 安全 3 项（MCP 路径穿越 / SSRF+上传上限 / store 前缀）/ P1 功能 5 项（arXiv 版本 / bibtex note_ids / compose 默认认证 / lint 忽略保持 / 分类环检测）/ P2 可靠性 12 项 / P3 可维护性（app.js 拆分、mypy 清零、whisper 缓存、死代码、tasks 长任务池）/ P4 一致性（PDF 原件内联查看、片段逐段纠错、sidecar + rebuild 从机闭环、同步边界文档）；逐项判定见 `docs/bug-20261002-review-fixes.md`。
- **v1.1（2026-10-02）MVP + P1 + P2 全部落地**：M0–M5（入库/笔记/分类/问答/雷达/BibTeX/双机同步/前端 SPA）之上完成 P1（MCP、Deep Research、周报、编译视图、深度档位、lint 体检、音频入库、PPT VLM 图注）与 P2（高亮+划词翻译、雷达多源+忽略规则、arXiv 版本跟踪、全局问答、Syncthing 启动器、飞书/邮件推送）。新增迁移 v4/v5；前端新增体检/深度研究视图、分类编译、全局问答、高亮/翻译、版本更新面板；`tests/test_p1p2.py` 18 例全离线通过，共 48 例全绿。
- **v1.0（2026-10-02）定稿**：确认新建 local-first Web 应用、混合模型、应用内推送起步；新增 BibTeX 导出；确认外部 Syncthing + notes git + agent 冲突合并；Windows/Linux 双平台；功能清单增删（+segment 纠错、+MCP、+Deep Research 自研、+重复合并 M1、+矛盾检测入 lint、+PDF 划词翻译、+周回顾、+多源雷达、+版本跟踪；−文件夹监听、−播客）；**检索工具化（D7）**；**Deep Research 框架内重实现（D8）**。
- 调研依据（2026-10 时点）：Khoj 37.5k★/AGPL、Open Notebook ~27k★/MIT、RAGFlow 40k+★/Apache-2.0（2026-08 Knowledge Compilation）、QAnything 14.2k★/AGPL、PaperQA2 9.3k★/Apache-2.0、PaperFlow 168★/MIT（2026-05）、zotero-arxiv-daily 6k★/AGPL、claude-obsidian 15.3k★/MIT。结论：无单一项目覆盖全部四条要求，故新建。