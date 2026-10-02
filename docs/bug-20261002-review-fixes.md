# 独立审查报告逐项处理记录（2026-10-02）

对《独立审查报告》逐项判定：**P0 全修 / P1 全修 / P2 修 11 项（1 项指控不实但照样加固）/ P3 全修 / P4 全修**。
回归测试见 `tests/test_review_fixes.py`（全离线）。

## P0 安全

| # | 判定 | 处理 |
|---|---|---|
| 1. MCP `kb_read_note` 路径穿越 | **修** | `app/mcp.py::_tool_read_note` 加 `notes` 表存在性前置校验（与 Web API 同构），不存在直接返回 error。 |
| 2. `/api/sources/url` SSRF + 上传无上限 | **修** | 新增 `_assert_public_url`：仅允许 http(s)，对 host 做 `getaddrinfo` 解析，拒绝 loopback/私网/链路本地/reserved/unspecified（覆盖 127.x、169.254.x、10.x、::1、ULA）。上传改分块读取 + `MAX_UPLOAD_BYTES=200MB` 超限 413。注释保留 DNS rebinding 残余风险说明。 |
| 3. `store.resolve` 前缀判断 | **修** | `str.startswith` → `Path.is_relative_to`（Python 3.12 原生），同级 `data-evil` 目录不再逃逸。 |

## P1 功能缺陷

| # | 判定 | 处理 |
|---|---|---|
| 4. arXiv 版本跟踪恒返回 1 | **修** | `parse_atom` 从 entry id 提取 `latest_version` 字段；`version_info` 改用该字段。新增测试只 mock `httpx`、不 mock `version_info`，杜绝虚假信心。 |
| 5. `bibtex.export(note_ids)` SQL 必炸 | **修** | 落地 `notes.source_ids` 列（migration v6 + 启动回填），原 `json_each(n.source_ids)` SQL 变合法；`bibtex.export` 无需改结构。 |
| 6. docker compose 默认启动即崩 | **修** | compose `KB_AUTH_ENABLED` 默认改 `true` + 注释要求设 `KB_AUTH_PASSWORD`；README/.env.example 同步说明。护栏逻辑本身不动。 |
| 7. lint「忽略」被巡检重置 | **修** | `_reconcile` 改逐条对账：已存在且 `open/ignored` → 保持原状态（只刷 detail/ts）；`fixed` 再现 → 重开 `open`；新指纹 → 插 `open`。 |
| 8. 分类合并/移动可制造环 | **修** | 新增 `_collect_subtree`（BFS 子孙集）：merge 的 `into`、move 的 `parent_id` 落在 cid 自身子树内 → 400。`compile._collect` 的 BFS 同时加 visited 集，双保险。 |

## P2 可靠性

| # | 判定 | 处理 |
|---|---|---|
| 9. N+1 文件读 | **修** | 同 #5：`source_ids` 落列；`_note_for_source` 改单条 `json_each` 关联查询；`list_notes` 直接读列。O(来源×笔记) 次文件读 → O(1) 次 SQL。 |
| 10. `delete_segments(range(20000))` 硬编码 | **修** | `reindex_source` 与 `delete_source` 均改为先查真实 segment id 再删。 |
| 11. `delete_notes` 无存在性检查 | **修** | 与 `delete_segments/delete_titles` 对齐，表不存在直接返回。 |
| 12. `fetch_all` 吞异常、死代码分支 | **修** | 逐源失败：`log.warning` + `record_event("system","radar-source-failed")` + 记入模块级 `LAST_SOURCE_FAILURES`；`digest.run` 把失败清单写进 `digest_runs.log`，全挂与无新论文可区分。 |
| 13. cron 按 UTC 解释 | **修** | `BackgroundScheduler()` 去掉 `timezone="UTC"` → 按机器本地时区（个人本地工具符合直觉），代码注释说明。 |
| 14. 解析失败留无主 raw | **修** | `prepare` 记录 `is_new`，parse 抛错时删除本次新写的 raw（重复内容不删）再抛出。 |
| 15. 冲突锁 check-then-create + 非原子写 | **修** | 锁改 `open("x")` 原子创建；合并结果写 tmp + `os.replace`，与全库惯例一致。 |
| 16. git identity 写全局配置 | **指控不成立，仍加固** | 实测复现不了：`git config` 在仓库内默认写 **local** 作用域（`data/notes/.git/config`），不会碰用户 `~/.gitconfig`。但仍给写入加显式 `--local`，消除对默认作用域的隐式依赖。 |
| 17. LLM 调用无重试 | **修** | `chat()` 对 5xx / TransportError 重试 2 次（1.5s/3s 退避），4xx 不重试；响应体解析失败改为带日志的 `RuntimeError`（不再裸 KeyError）。 |
| 18. `put_settings` 脏校验 | **修** | 白名单严格化：仅 `_EDITABLE` 可写（去掉 `endswith("cron")` 放行）+ 类型 isinstance 校验，违规 400。`is_primary` 移出可编辑集（它必须是每机 `.env` 配置，落进同步的 `settings.json` 会造成双主，见 P4-2）。 |
| 19. token 无过期 | **修** | 30 天时间桶签名，校验接受当前+上一桶（约 30–60 天 TTL）；前端过期后走既有登录页。 |
| 20. SSE 断开后 worker 跑完 | **修** | `runtime.run`/`agent.ask`/`global_ask` 增加 `cancel: threading.Event`，每轮工具循环前检查；`api/qa.py` 在生成器 `finally` 里 set，断开后下一轮即停（已消耗的本轮 LLM 调用无法回滚，属可接受粒度）。 |

## P3 性能 / 可维护性

| # | 判定 | 处理 |
|---|---|---|
| `app.js` 1393 行超 1000 上限 | **修** | 拆为 3 个经典脚本（共享全局作用域，零 import 改造）：`app-core.js`（工具/路由/启动）、`app-views-main.js`（雷达/来源/笔记视图）、`app-views-extra.js`（分类/问答/研究/体检/设置），各 < 1000 行。 |
| mypy 28 错 | **修** | pyproject 加 `[tool.mypy]` 配置，对 fitz/pyarrow/pybtex/faster_whisper/apscheduler 设 `ignore_missing_imports`；真实隐患逐个修：pipeline meta 判空早退、`Embedder.dim` 基类属性、runtime messages 类型、bibtex Element 联合类型、llm MockLLM 收窄等。 |
| bibtex refresh 无界增长 | **修** | `resolve(refresh=True)`：存在 manual/verified 行时不覆盖（人工编辑保护，符合 PLAN）；否则先删该来源旧行再插新行，行数恒定。 |
| lint 矛盾检测采样有偏 | **修** | 改「每来源取末 15 段、合计上限 60」，多来源都能进入 LLM 采样。 |
| whisper 每次重载模型 | **修** | 进程级 `_MODEL_CACHE`（按 `whisper_model` 键）。 |
| `.ppt` 误映射 + 死分支 | **修** | `.ppt` 从映射表移除，`parse()` 显式抛「请转 .pptx」友好错误；`detect_type` 删除空 `pass` 分支。 |
| 死代码 | **修** | 删 `pdf.export_page_image`（无任何调用方）、`gitnotes.last_commit_hash` 未用 `rel` 参数；`prepare` 的 sha256 复用 raw 路径 basename，去掉重复计算。 |
| tasks 重启残留 + 研究饿死上传 | **修** | 启动时 `sweep_stale_jobs()` 把 queued/running 标 failed（`interrupted by restart`）；`research` 长任务走独立单线程池（`kblong`），不再占用 4 个上传 worker。 |
| LanceDB dim 绑定 | **文档** | README 提示：更换 `embed_model`（dim 变化）后需执行「重建索引」。 |

## P4 文档 / 架构一致性

| # | 判定 | 处理 |
|---|---|---|
| 1. PDF 阅读器 + segment 纠错 UI 未交付 | **修（补实现）** | 来源详情页新增「查看原件」按钮（`GET /api/sources/{id}/file?inline=1`，浏览器原生渲染 PDF，`?seg=N` 时带 `#page=` 跳转）；新增 `PUT /api/sources/{id}/segments/{seq}` 逐段纠错端点（改文本 + 重嵌入）+ 前端编辑弹窗。PLAN 中两处 ✅ 变为真实交付。 |
| 2. 同步边界自相矛盾 | **修** | admin 提示文案改为「同步整个 data/ 目录（忽略 data/cache）」；配合 P2-18（is_primary 不再可写进 settings.json），双主风险消除；README 明确「两机各自 .env 设 KB_IS_PRIMARY，一主一从」。 |
| 3. rebuild-index 不能从 raw 重建 sources | **修** | 新增 `app/sync/sidecar.py`：入库时把来源行元数据写 `state/sources/<id>.json`（state/ 本就在同步范围），删源/合并时删除 sidecar；`rebuild_all` 第 0 步扫 sidecar 恢复 sources/source_files 行（raw 缺失则跳过并计数），返回 `sources_restored`。从机空库 → rebuild → 来源表复原，双机故事闭环。 |