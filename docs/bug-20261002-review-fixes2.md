# 独立审查报告（第二轮）逐项处理记录（2026-10-02）

第二轮独立审查共 22 项，逐项判定：**全部属实，全部修复**（无一项被驳回）。
回归测试见 `tests/test_review_fixes2.py`（全离线，19 个 RED + 1 guard）。

## P1 功能缺陷

| # | 判定 | 处理 |
|---|---|---|
| 1. `compile._collect` 占位符数量错配 | **修** | `marks` 只按 `len(cids)` 生成，却被 srcs/notes 查询绑定 `sids`/`nids` → 1 分类挂 2 来源必 `ProgrammingError`。改为每条查询各自生成占位符串。回归测试：1 分类 + 2 来源编译必须成功。 |
| 2. `recluster` 清 auto 归属不清分类 + 打回手动移动 | **修** | 清空 auto 归属后，删除「无条目且未锁定」的旧分类（防空壳堆积）；更新 `notes.category_id` 前查该 note 是否有 `origin='user'` 归属行，有则跳过（手动移动过的笔记不被打回）。回归测试覆盖两条。 |
| 3. 上传同步跑 CPU 密集的 `prepare`，阻塞事件循环 | **修** | `upload` 端点（async def）内改 `await asyncio.to_thread(pipeline.prepare, ...)`，解析进线程池；chunk 累积同时从 `bytes +=` 改 `bytearray`（见 #22）。回归测试用线程名断言（`ThreadPoolExecutor-*`）。 |

## P2 安全 / 可靠性

| # | 判定 | 处理 |
|---|---|---|
| 4. SSRF 校验只查首跳（302 可绕过） | **修** | 公网校验抽到 `app/core/netguard.py::assert_public_url`（抛 `ValueError`），API 层 `_assert_public_url` 变 400 薄封装。`add_url` 改手动重定向循环：`follow_redirects=False`，逐跳重验公网（≤5 跳，相对 Location 用 `urljoin`），非公网目标 400。 |
| 5. research 下载的 `pdf_url` 来自外部 API，未校验 | **修** | `_ingest_papers` 下载前过 `netguard.assert_public_url`；拒绝时记 `research-ingest-fail` 事件并跳过该篇（不炸整个循环）。 |
| 6. `load_overrides` 白名单只拦写入不拦读取 | **修** | 启动加载 `settings.json` 时同样只应用 `_EDITABLE` 白名单内的键（`hasattr` 仍保留），其余键 `log.warning` 跳过。`auth_enabled`/`data_dir`/`is_primary` 等无法再被同步文件改写（配合第一轮 P2-18 的写入侧白名单闭环）。 |
| 7. `resolving.lock` 无 TTL，一端崩溃锁永久卡死 | **修** | 锁内容改 JSON `{pid, ts}`；`_acquire_lock` 遇已存在锁时解析：`ts` 超过 600s 判定陈旧 → unlink 抢占（循环创建防竞态）；内容不可读/缺 ts → 保守视为新鲜。 |

## P3 性能 / 可维护性

| # | 判定 | 处理 |
|---|---|---|
| 8. `list_sources` 每来源 3 次查询（N+1） | **修** | 改 3 次批量查询（notes 走 `json_each` + IN、categories IN、segments IN + GROUP BY COUNT），Python 侧按 source_id 组装，响应 shape 不变。guard 测试断言多来源下分类/片段计数正确。 |
| 9. 调度器 `misfire_grace_time=1s`：休眠/卡顿丢任务 | **修** | 4 个 job 统一 `misfire_grace_time=3600, coalesce=True`（1 小时内补跑、合并触发）。 |
| 10. 工具执行异常炸掉整个 agent 循环 | **修** | `runtime.run` 里 `execute` 包 try/except：`log.warning` + 回喂 `{"error": "<tool> 执行失败: ..."}` 给模型自愈，循环继续。回归测试：首个工具抛异常，第二轮仍得出最终答案。 |
| 11. 5 处裸 `except: pass` 静默吞错 | **修** | `edit_segment` 重嵌入、`persist_vector`、`rebuild` 逐源 reindex 循环、`_store_title`、`note_file_sync_hook` 全部补 `log.warning`（带 id 与异常）。 |
| 12. `qa_messages ORDER BY ts` 同秒乱序 | **修** | 改 `ORDER BY ts, rowid`（ts 秒级精度，同秒多条需 rowid 兜底）。 |
| 13. 分类 LLM 失败 → 每次入库各建一个分类（雪崩） | **修** | `on_ingest` 区分「LLM 失败」（chat 抛错/非法 JSON）与「LLM 回答 NEW/未命中」：前者落固定「待分类」桶（find-or-create 同一分类，不消耗 LLM 命名）；后者保持原行为（新建主题）。回归测试：连续 2 次失败入库，分类数不增长。 |

## P4 一致性 / 打磨

| # | 判定 | 处理 |
|---|---|---|
| 14. 前端两处未转义/未容错 | **修** | `openModal` 的 title 过 `esc()`；`viewQA` 载入历史消息的 `JSON.parse(steps/citations)` 包 try/catch 降级 `[]`（历史数据被外部破坏不再白屏整个问答视图）。 |
| 15. PDF authors 只在 meta title 里找，几乎永远落空 | **修** | 改为优先在前 3 个 segment 文本里匹配 `authors?:` 正则，找不到再退回原 meta title 搜索。 |
| 16. 旧式 arXiv id（`cs/0301001`）两处正则不认 | **修** | `versiontrack._ARXIV_ID` 与 `bibtex.fetch_fields` 的 arXiv 分支都加旧式模式 `[a-z\-]+(\.[A-Z]{2})?/\d{7}`（IGNORECASE）；`_arxiv` 用完整旧式 id 调用（export API 的 `id_list` 两种格式都接受）。 |
| 17. gitnotes `subprocess text=True` 在 Windows GBK 控制台解码崩溃 | **修** | `_git` 加显式 `encoding="utf-8"`。 |
| 18. `s2_api_key` / `push_feishu_webhook` 未脱敏外泄 | **修** | 加入 `_MASKED`（GET /settings 一律掩码）。 |
| 19. `?token=` 查询参数兜底开在所有 /api 端点 | **修** | 收窄到 `path.endswith("/file")`（PDF iframe 子资源场景，无法带 Authorization 头）；其余端点一律只认 header。回归测试双断言。 |
| 20. 缓存 DB 无界增长 | **修** | 新增 `db.apply_retention()`（jobs 留 200 / events 留 5000 / note_versions 每 note 留 20，按 rowid），`init_db()` 末尾 best-effort 调用。 |
| 21. `utcnow` 双份实现 + 未知扩展名兜底成 paper | **修** | `db.utcnow` 改 `util.utcnow` 别名（单一实现）；`_detect_stype` 未知扩展名兜底 `text`（而不是按 PDF 解析必失败）。 |
| 22. 上传 `data += chunk` O(n²) 拷贝 | **修** | 改 `bytearray.extend` 累积，最后一次性 `bytes()`。 |

## 验证

- 全量 `uv run pytest -q`：79（第一轮）+ 20（第二轮）全绿
- `uv run ruff check app/ tests/` 0 错误；`uv run mypy app/` 0 错误
- `node --check web/*.js`（3 个 JS）通过
- 本地起服冒烟（KB_DATA_DIR 临时目录、全新库）：init_db retention 无报错、`GET /api/sources` 200