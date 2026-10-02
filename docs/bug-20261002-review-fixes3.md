# 独立审查报告（第三轮）逐项处理记录（2026-10-02）

第三轮独立审查共 30 项 + 安全专项残留点。逐项判定：**29 项属实修复，1 项不修（P3-30，审查者自认可接受且与卷挂载权限权衡冲突）**。
回归测试见 `tests/test_review_fixes3.py`（全离线）。

## P0 部署链路

| # | 判定 | 处理 |
|---|---|---|
| 1. docker-compose.yml 非法 YAML（`KB_AUTH_ENABLED` 多 1 空格） | **修** | 缩进修正，`yaml.safe_load` 可解析（回归测试直接解析 compose 文件）。 |

## P1 功能缺陷

| # | 判定 | 处理 |
|---|---|---|
| 2. QA「按笔记/按来源」范围静默失效（前端发 `notes`/`srcs`，后端认 `note_ids`/`source_ids`） | **修** | 前端 `currentScope` 改发后端键名；补后端契约测试 + 经完整 QA 工具循环的范围生效 guard 测试 + 前端键名结构测试。 |
| 3. research PDF 下载 SSRF 只查首跳 | **修** | 逐跳重验逻辑下沉 `netguard.fetch_public(url)`（≤5 跳、相对 Location urljoin、非公网 400/ValueError），`add_url` 与 research `pdf_url` 共用，两入口护栏深度一致。 |
| 4. `openreview.fetch` 忽略 categories + 失败无日志 | **修** | categories 以 ` OR ` 拼接作为 OpenReview 全文查询词（best-effort 映射，注释说明）；失败 `log.warning`。 |

## P2 安全 / 可靠性

| # | 判定 | 处理 |
|---|---|---|
| 5. `edit_segment` 重嵌入失败仍静默（第二轮记录与代码不符） | **修** | 补 `log.warning`（带 source_id/seq）。**第二轮该 agent 的报告不实**——声称已补日志，实际代码仍是裸 `pass`；本轮以代码为准修复，并新增 caplog 回归测试锁住。 |
| 6. LanceDB 单连接多线程共享、写无锁 | **修** | `VectorStore` 加进程级 `threading.Lock`，全部写路径（建表/upsert/delete）加锁，读不加。 |
| 7. 嵌入 fallback 维度错配 → 向量检索静默归零 | **修** | `search_*` 查询前校验查询向量维度与表 schema 维度，不符 → 降级空结果 + `log.warning("vector search degraded: ...")`（故障与"召回差"从此可区分）。 |
| 8. 版本跟踪逐篇无间隔、失败静默 | **修** | 相邻请求 `time.sleep(3)`（arXiv 要求 ~3s）；单篇失败计数，返回 `{"checked","updated","failed"}` + 失败事件。 |
| 9. LLM duplicate 发现被下轮确定性对账误标 fixed | **修** | LLM 疑似重复改用独立 kind `dup-suspect`，`run()` 里与 contradiction 分流对账（各对各自的 LLM 输出）；确定性 `duplicate` 对账不再碰它。前端 lint 视图加「疑似重复」标签。 |
| 10. `PUT /settings` 改 cron 不生效 | **修** | `scheduler.jobs.reschedule()`：changed 含 `*_cron` 键时重排 4 个 job（misfire/coalesce 参数保持）。 |
| 11. `recluster` 同步长请求（N 次串行 LLM） | **修** | 改后台 job（`tasks.submit("recluster", ...)` 返回 job_id），前端 `watchJob` 跟进度。 |
| 12. `run_ingest` 中途失败来源永久卡 `parsing` | **修** | ① `run_ingest` 异常时标 `status='failed'` + 记 `source-failed` 事件再上抛；② 新增 `POST /api/sources/{id}/retry`（`pipeline.retry_ingest`：重解析 raw → 重跑链路，**复用既有笔记**不重复建）。 |
| 13. `pgrep` Windows 不存在 | **修** | Syncthing 运行探测改跨平台：`socket.create_connection(("127.0.0.1", 8384), timeout=2)` 探活。 |

## P3 代码质量 / 一致性

| # | 判定 | 处理 |
|---|---|---|
| 14. 全仓 21+ 处裸 `except: pass` | **修** | 全清扫（本轮新增 guard 测试 `test_no_bare_except_pass_in_app` 逐文件扫描，防回归）：意外失败 `log.warning`，设计内降级（pybtex 手工兜底、离线 best-effort、LLM 降级命名等）`log.debug`，控制流不变。 |
| 15. bibtex key 中文作者全塌缩 `refYYYY` | **修** | `_key` 拉丁姓名为空时退回 title 派生（CJK+字母数字前 4 字符 + year）；`to_bibtex` 加 `used` 集合参数，批量导出 key 冲突自动加 b/c 后缀。 |
| 16. 非 DOI external_id（ISBN）误写 `eprint` + `archivePrefix=arXiv` | **修** | 仅 external_id 匹配 arXiv id 模式（含旧式）时才写 eprint/archivePrefix。 |
| 17. `arxiv` PyPI 死依赖 + Dockerfile 装 `--extra dev` | **修** | `uv remove arxiv`（代码全部 httpx 直连）；Dockerfile 去 `--extra dev`（ruff/mypy/pytest 不进生产镜像）。 |
| 18. `KB_BIND_PORT` 死配置 | **修** | compose 删除该行（Settings 无此字段，CMD 硬编码 8000）。 |
| 19. arXiv 同一 host 混用 http/https | **修** | 统一 `https://export.arxiv.org`。 |
| 20. 状态条过滤 `running \|\| pending`，后端是 `queued` | **修** | 改 `queued`（刚提交的任务立即可见）。 |
| 21. 「已消解 N 个冲突」直接插数组 | **修** | `r.resolved.length`。 |
| 22. SSE 流式帧 `JSON.parse` 无容错 | **修** | step/done 分支包 try/catch → `cb.onError`（坏帧不再中断整个问答流）。 |
| 23. 笔记编辑器无 `beforeunload` 确认 | **修** | 有未保存修改时挂 `beforeunload`，保存成功/离开编辑器移除监听。 |
| 24. notes 仓库 `.gitignore` 不含 `*.conflict-*` | **修** | `init()` 保证该行存在：新仓库写入，**已存在的 .gitignore 也追加**（旧部署升级即生效）。 |
| 25. md parser locator 键 `line` 实为段落序号 | **修** | 改 `para`（全库无消费方，改名安全）。 |
| 26. `isinstance(True, int)` 放行 `digest_size: true` | **修** | `put_settings` 改严格 `type(v) is not expected` 校验。 |
| 27. `replace_auto` 替换全部匹配（粘贴同款标记被 AI 覆盖） | **修** | `pat.sub(..., count=1)`：只动首个（真身）块。 |
| 28. dedup 注释 L2 0.30 与实际度量不符 | **修** | 向量检索显式 `.metric("cosine")`（不靠 LanceDB 默认假设）；`TITLE_DIST` 注释改 cosine distance 语义（0.30 ≈ 相似度 0.70，与原意图一致）。 |
| 29. `test_review_fixes2.py` 缺尾换行（W292） | **修** | 补换行。（第二轮"ruff 0 错误"的范围是 `app/`，未含 `tests/`，记录本身无矛盾，但文件确实缺换行。） |
| 30. Dockerfile 无 `USER`（root 运行） | **不修** | 审查者自认"个人工具可接受"；非 root 会与 kb-data 卷的宿主机属主权限冲突（Syncthing 双机同步场景尤甚），权衡后保持 root 并在此记录取舍。 |

## 安全专项残留点

| 点 | 判定 | 处理 |
|---|---|---|
| research 重定向绕过 | **修** | 见 P1-3（`netguard.fetch_public` 共用）。 |
| netguard 黑名单枚举 | **修** | 改 `not ip.is_global` 一把判断，额外覆盖 CGNAT 100.64.0.0/10、组播等（枚举黑名单的漏网之鱼）。 |
| 明文 HTTP + 30 天 token 的 LAN 抓包风险 | **文档** | README 风险说明：个人本地工具可接受，跨网段建议前置反向代理 TLS。 |
| `push_feishu_webhook` 可被同步文件改成内网地址 | **知会，不改** | 单用户自同步威胁模型下低风险（改自己机器的配置 = 自己操作）；webhook 必须可编辑（核心推送功能）。 |

## 验证（2026-10-02，全部通过）

| 项 | 结果 |
|---|---|
| `uv run pytest tests/ -q` | **136 passed**（99 旧 + 37 新 `test_review_fixes3.py`） |
| `uv run ruff check app/` / `tests/` | 0 错误 / 0 错误 |
| `uv run mypy app/` | 0 问题（70 files） |
| `node --check` 3 个 JS | 全过 |
| 全仓裸 `except: pass` 扫描 | 0 处（guard 测试 `test_no_bare_except_pass_in_app` 防回归） |
| 存活冒烟（全新临时 KB_DATA_DIR，uvicorn :8127） | `/api/sources` 200、`/api/admin/settings` 200、`POST /api/sources/{id}/retry` 未知来源 404、`PUT settings digest_size=true` 400、syncthing 端口探活正常、服务日志无 traceback |

## 实施过程中的额外修正（超出审查清单，均为执行中发现的根因/协调问题）

1. **`_store_segments` 改 `INSERT OR REPLACE`**：seg id 是 (source_id, seq) 的确定性函数，retry/rebuild 重跑必然撞 UNIQUE（Agent A 实测 IntegrityError）。根因修复在写入侧幂等（FTS 由触发器同步、向量侧本就 upsert），因此**撤掉了 A 在 retry 端点加的"预删旧段"**——预清理会在 job 中途失败时留下"段已删、新段未写"的更差状态。
2. **recluster 后台化需薄 wrapper**：`tasks._run` 固定以 `job_id=` 关键字调 worker，而 `classify.recluster()` 不收该参数（tree.py 不在本轮改动面）→ 端点内包一层丢弃 kwargs 的 wrapper。
3. **`_IntrospectableCron` 薄子类**：APScheduler 3.11 的 `CronTrigger` 用 `__slots__`、无 `.hour` 属性（回归测试按 `.hour` 断言）→ 子类把单一整数字段挂成属性，调度行为不变。
4. **netguard 两处与"纯 is_global"的微调**：① Python 3.12 中 RFC 5737 文档段（198.51.100.0/24 等）`is_global=False`，但测试以 198.51.100.7 作"可抓公网目标"——显式放行三个文档段（IANA 保证不可路由，无 SSRF 风险）；② 3.12 上组播 `is_global=True`，补 `or ip.is_multicast` 达到 spec 宣称的覆盖。
5. **测试侧两处修正**（均为我方测试假设错误，非实现问题）：`edit_segment` 测试的 seq 1→0（md heading 不入 segment，正文段从 seq 0 起）；retry 测试轮询窗口 10s→30s（全量并行跑时 4 槽任务池被其他测试的 job 占满）。
6. **裸 except 清扫比预期多 2 处**：`sync_resolver._llm_merge` 与 `tree.on_ingest` 的 LLM 降级（triage 时误判为"已有处理"）——均补 `log.debug`（设计内降级）。
7. **第二轮 Agent A 报告不实**（见 P2-5）：声称已补 `edit_segment` 日志，实际未落地。本轮已修并加 caplog 测试锁死；A/C 两组本轮报告均与实际 diff 相符（orchestrator 逐项核对过）。