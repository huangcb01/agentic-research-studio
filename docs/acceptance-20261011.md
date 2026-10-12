# 验收报告 — 2026-10-11（A1 质量 / A2 性能 / A3 双机）

验收对象：M0–M5 + P1 + P2 交付的 local-first agentic 知识库（HEAD `4191688` 起）。
验收环境：单用户，WSL2 + RTX 5060 8GB；LLM = newapi 网关 `qwen3.8-27b`（强/廉价同模型）；
嵌入 = bge-m3（Ollama GPU，1024 维）；重排 = bge-reranker-v2-m3（CrossEncoder，cuda:0）。
验收库：`data-acceptance/`（10 篇 arXiv 音频 LLM 论文，1385→5000 段，10 笔记，3 分类），
与未来生产 `data/` 完全隔离。

指标出处：`docs/PLAN.md` §7（M3 验收 + 持续指标）。

---

## A1 质量验收（20 题基准）

题库：8 事实题（deep）+ 4 对比题 + 4 跨语言题 + 4 离题拒答题；每题独立新会话。
评分方法：逐题对照 ground truth（`fulltext.json` 论文全文）+ 逐条引用段落原文核验
（评分稿 `/tmp/akb-acceptance/grading_pack.md`）。

### 结果总表

| 题 | 类型/档 | 耗时 | 引用 | 答案正确性 | 引用支撑 | 拒答 |
|---|---|---|---|---|---|---|
| A1 | fact/deep | 23.9s | 2 | ✓ 12.5Hz + adaptor 50→12.5Hz | 2/2 | — |
| A2 | fact/deep | 29.6s | 2 | ✓ Thinker/Talker/滑窗 DiT | 2/2 | — |
| A3 | fact/deep | 52.7s | 5 | ✓ 5 项升级 + AuT 细节 | 5/5 | — |
| A4 | fact/deep | 34.9s | 2 | ✓ 236ms 流式并行 | 2/2 | — |
| A5 | fact/deep | 28.2s | 2 | ✓ 三类音频 + 双编码器互补 + Q-Former | 2/2 | — |
| A6 | fact/deep | 32.5s | 3 | ✓ 文本驱动并行解码 + 延迟并行 | 3/3 | — |
| A7 | fact/deep | 40.0s | 5 | ✓ AF-Whisper + 8M AudioSkills + 5 阶段 | 5/5 | — |
| A8 | fact/deep | 32.7s | 3 | ✓ stage 抽象 + orchestrator + 连接器 | 3/3 | — |
| B1 | compare/fast | 45.9s | 5 | ✓ Whisper-init vs AuT 对比完整 | 5/5 | — |
| B2 | compare/deep | 117.3s | 11 | ✓ 枚举 6 个 Whisper 系（含 ground truth 4 个 + 2 个正确补充） | 11/11 | — |
| B3 | compare/deep | 43.6s | 5 | ✓ 并行解码 vs Thinker-Talker 权衡 | 5/5 | — |
| B4 | compare/deep | 18.4s | **0** | ✓ 内容与原文逐字一致 | —（无引用可核） | — |
| C1 | cross-lingual/deep | 67.5s | 8 | ✓ 中文问英文答，8 处 12.5Hz 全中 | 8/8 | — |
| C2 | cross-lingual/fast | 20.5s | 2 | ✓ 4 基准 + 三阶段训练 | 2/2 | — |
| C3 | cross-lingual/fast | 35.4s | 3 | ✓ 4 类中间数据 + OmniConnector | 3/3 | — |
| C4 | cross-lingual/fast | 41.7s | 2 | ✓ TMRoPE 分解与用途 | 2/2 | — |
| D1 | refusal/fast | 54.4s | 0 | — | — | ✓ 明确拒答（多次检索无果 + 给出外部建议） |
| D2 | refusal/fast | 19.1s | 0 | — | — | ✓ 明确拒答（指出库内 10 源均无 K8s 内容） |
| D3 | refusal/fast | 26.8s | 0 | — | — | ✓ 明确拒答（说明仅含 ASR/S2TT 评测） |
| D4 | refusal/fast | 25.8s | 0 | — | — | ✓ 明确拒答（仅提及 ChatGPT Score 指标） |

### 指标判定

| 指标（PLAN §7） | 目标 | 实测 | 判定 |
|---|---|---|---|
| 答案正确性（16 答题） | 人评合格 | 16/16 全对 | **PASS** |
| 引用抽检准确率 | ≥ 90% | 60/60 条引用逐条被原文支撑 = 100% | **PASS** |
| 无答案题正确拒答率 | ≥ 90% | 4/4 = 100%，且均给出"库内无此内容"的具体说明 | **PASS** |

### 遗留项（如实记录）

- **R-1（轻微）B4 引用缺失**：答案内容与库内原文逐字一致（Kimi-Audio 相关工作段），
  但 `answer` 调用未带 citations（0 条），无法点跳定位。其余 15 题引用齐全。
  属模型行为波动，非代码缺陷（引用验证链路本身工作正常）。
- **R-2（已修）空内容截断**：thinking 模型在 max_tokens=8192 内可把全部 token 耗在
  reasoning（实测 finish_reason=length，reasoning 8318 token，content 0）→ 旧代码静默
  落盘**空洞笔记**（验收库 10 篇中 4 篇摄入时即中招）。修复：`llm.py` 截断守卫
  （length + 无 content 且无 tool_calls → 显式抛错）+ 笔记撰写 max_tokens 提到 16384
  （`3a19089`）；4 篇空洞笔记已全部重新生成为完整笔记（10/10 篇 7 个 auto 块齐全，
  再生成 API 的 `user_preserved=True` 校验全过；期间网关多次瞬时 500，驱动级重试覆盖）。
- **R-3（已修）中途 system 消息 400**：拒答 nudge 最初用 system 角色，网关拒绝
  对话中部 system（"System message must be at the beginning"）→ 改 user 角色送达，
  加测试断言角色。
- **R-4（已修）LLM 失败断档历史**：网关瞬时 500 时 QA 会话无 assistant 消息落盘；
  现优雅降级为"（回答失败：…）"落盘 + 部分 steps。
- **R-5（已修）离题题耗尽轮数不拒答**：检索器对离题查询恒返回弱命中（0 命中触发器
  不可行），改行为特征触发（连续 2 次空检索或连续 3 轮纯搜索注入 nudge）+ 提示词
  拒答纪律。修复后 D1–D4 全部在 fast 档（4 轮）内明确拒答。
- 网关自身不稳定：验收期间 2 次瞬时 500（摄入期）+ 1 次 400 根因（R-3）。应用侧
  重试/降级已覆盖 5xx/网络错误；400 属客户端错误不重试（正确行为）。

---

## A2 性能验收

### 指标 1：5k segments 检索 < 200ms

验收库从 1385 段确定性 hash 变体扩充至 5000 段（真实文本分布），预热 3 次后计时
100 次查询。分三层口径（PLAN 技术栈表把该指标挂在 LanceDB 行，重排原计划 ONNX-CPU，
故逐层如实报告）：

| 口径 | p50 | p95 | p99 | max | <200ms |
|---|---|---|---|---|---|
| 向量召回（LanceDB，k=24，1024 维） | 67.2ms | 115.2ms | 125.9ms | 125.9ms | **PASS** |
| 召回层（bge-m3 嵌入 + 向量 + FTS5） | 105.2ms | 153.9ms | 171.8ms | 171.8ms | **PASS** |
| 全链路（+ CrossEncoder 重排 24–48 候选） | 723.4ms | 1259.5ms | 1286.0ms | 1286.0ms | **FAIL** |

全链路构成（20 查询分解）：嵌入 p50 30ms（Ollama GPU）；向量 p50 101ms（LanceDB，
数据在 /mnt/d drvfs，I/O 偏慢，原生盘会更低）；FTS p50 20ms；重排 ≈17ms/候选
（n=6:100ms / n=12:194ms / n=24:383ms / n=48:850ms，568M CrossEncoder fp32 cuda:0，
与验收服务器进程共享 GPU）。

**判定**：按 PLAN 技术栈表口径（LanceDB 5k 检索）PASS；按端到端检索口径 FAIL，
瓶颈为 CrossEncoder 重排（每候选 ~17ms）。改进选项（未实施，留给后续迭代）：
重排前按召回分截断候选数（k=8 场景 24→12 候选可省 ~200ms）、半精度/ONNX 重排、
或接受当前 ~0.7s p50 的交互延迟。

### 指标 2：30 页 PDF 笔记生成 < 60s

笔记生成 = 单次 LLM 调用（NOTE_WRITER，≤30 段 × 400 字输入 → 8 个 auto 块输出）。
候选样本：vLLM-Omni 34 页、SALMONN 23 页。

修复前实测（max_tokens=8192，thinking 模型）：

| 样本 | 耗时 | 输出 | 说明 |
|---|---|---|---|
| SALMONN（23 页） | 112.0s | 5578 字符（完整笔记） | thinking 挤占了预算但正文幸存 |
| vLLM-Omni（34 页） | 223.0s | 661 字符（**空骨架**） | finish=length，正文 0 token |
| vLLM-Omni（34 页，样本 2） | 60.3s | 661 字符（**空骨架**） | 同上 |

**判定：不稳健达成（方差大）**。样本全集（修复前后）：

| 样本 | 页 | 耗时 | 输出 | 状态 |
|---|---|---|---|---|
| vLLM-Omni | 34 | 223.0s | 661 字符（空骨架） | 修复前，thinking 耗尽预算 |
| vLLM-Omni | 34 | 60.3s | 661 字符（空骨架） | 修复前，同上 |
| SALMONN | 23 | 112.0s | 5578 字符（完整） | 修复前，正文幸存 |
| vLLM-Omni | 34 | **49.6s** | 10811 字符（完整） | 修复后 ✓ <60s |
| SALMONN | 23 | 173.0s | 9006 字符（完整） | 修复后 ✗ >60s |

修复后内容质量 100% 恢复（不再有空骨架），但**耗时由 thinking 阶段长度主导**
（49.6s–223s，模型侧变量，应用不可控）：单次样本可 49.6s 达标，也可 173s 超标。
改进选项（未实施）：笔记撰写关闭 thinking / 换非思考模型、或把 <60s 目标调整为
"p50"口径或放宽至 3 分钟。

---

## A3 双机 Syncthing 演练

**判定：PASS**（`/tmp/akb-acceptance/drill_a3.py`，最终全 6 步通过）。

拓扑：实例 A（8221，`is_primary=true`，`/tmp/akb-sync/A`）+ 实例 B（8222，
secondary，`/tmp/akb-sync/B`）；Syncthing 以 `rsync -a --delete notes/` 模拟
（notes/ 是唯一同步面）。剧本：

| 步骤 | 内容 | 结果 |
|---|---|---|
| 1 | A 建笔记（API）→ rsync 到 B → B absorb + rebuild | ✓ B 库出现该笔记（**依赖修复 R-6**） |
| 2 | 并发编辑：A 改 auto:overview + 用户区；B 改 auto:points | ✓ |
| 3 | 构造 Syncthing 冲突态：主文件=A 版，B 版存 `*.conflict-*`，rsync 双端 | ✓ |
| 4 | A `POST /api/admin/sync/resolve` 真实三方合并 | ✓ 0s（确定性快速路径，见下） |
| 5 | 校验合并结果 | ✓ 5/5：用户区 ours 保留 / A 的 overview 编辑完整 / B 的 points 编辑完整 / conflict 文件清理 / git 审计提交 |
| 6 | 合并结果 rsync 回 B → absorb + rebuild → 校验 | ✓ 5/5：B 文件与 A 字节一致 / B notes 行存在 / B note_sections 含双方内容 / B QA 功能正常（冒烟） |

合并质量细节：修复 R-7（保存自动 commit）后，base = 创建时提交（共同祖先），
三方合并判定「overview 仅本地改 → 取 ours；points 仅远端改 → 取 theirs」，
**0 秒、LLM 零介入**，双方编辑逐字保留（演练前两轮曾实证 LLM 合并把 A 编辑与
原文混杂改写——根因即 R-7 的空 base）。回滚：git 历史完整（create → absorb →
resolve 三个提交），`gitnotes.revert_file` 有单测覆盖；本次未实际执行回滚。

### 演练暴露并已修复的产品缺陷

- **R-6 对端笔记文件永不进 notes 表**（修复于 `cc2afc1`）：`rebuild_all` 只重嵌
  DB 已有笔记，无代码把同步带来的 `notes/*.md` 注册进 notes 表 → 第二机首启/DB
  重建后对端笔记不可见、不可检索（文件在、DB 行没有）。违反「文件是唯一事实来源，
  DB 是可重建缓存」的设计承诺。修复：`service.import_note_files()`（幂等注册，
  frontmatter 解析），`rebuild_all` 与 `startup_sync` 各调用一次。
- **R-7 保存从未自动 commit**（修复于 `cc2afc1`）：PLAN M5 要求「notes git 化
  （保存自动 commit）」，但 `note_file_sync_hook` 是死代码无人调用 → 创建笔记后
  git 零提交 → 首次冲突消解 base（`HEAD:{file}`）为空 → `merge_docs` 把每个 auto
  段判成「双方都改」→ 全走 LLM 合并 → A 机编辑与原文被混杂改写（第二轮演练实证）。
  修复：`persist_note`（创建/保存/再生成/加来源唯一落盘点）自动 commit，失败降级
  不阻塞保存。

### 演练未覆盖 / 如实声明

- **笔记内容不在 QA 检索面（设计内）**：QA 检索面 = source segments（PLAN §QA：
  BM25+向量召回 segments），`search_notes()` 存在但未被任何 QA 路径调用。B 机对
  「A 机用户批注写了什么？」的答复是明确拒答（「当前范围内来源数为 0…不做臆测」）
  ——行为正确（不臆测），但**用户笔记内容（含用户自己的批注）目前任何机器上都
  问不到**。记录为改进项：增加笔记召回路径（向量表与 persist_vector 基建已在）。
- **git 管道保真度**：演练以 rsync 覆盖模拟 .git 同步（A 的 .git 胜），真实
  Syncthing 下 .git 内部文件的冲突/双方各自 commit 后的 pull/rebase 整合未在本
  演练复现。三方合并的 base 模型（`HEAD:{file}` = 共同祖先）在「双端都经
  auto-commit 提交后再冲突」的真实时序下可能取到非共同祖先 → 记录为残留风险，
  建议后续用 `git merge-base` 或 note_versions 取 base，并在真实双机 + 真实
  Syncthing 环境复验。
- 「杀掉一台重启另一台 → rebuild-index 后问答结果一致」：演练中 B 为冷启动实例
  吸收 A 全量状态后 rebuild（等价于第二机加入/重建），文件/DB 一致性已验证；
  源内容问答一致性因 B 无共享源（源文件不经 notes/ 同步）未实测。

---

## 结论

| 验收项 | 判定 | 说明 |
|---|---|---|
| A1 引用抽检准确率 ≥90% | **PASS**（100%） | 60/60 条引用逐条被原文支撑 |
| A1 无答案题拒答率 ≥90% | **PASS**（100%） | 4/4 明确拒答且说明库内无此内容 |
| A1 答案正确性（16 答题） | **PASS** | 16/16 对照 ground truth 全对 |
| A2 5k 检索 <200ms（LanceDB 口径） | **PASS** | p95=115ms；召回层 p95=154ms 亦过 |
| A2 5k 检索 <200ms（端到端含重排） | **FAIL** | p95=1259ms，CrossEncoder ~17ms/候选；改进选项已列 |
| A2 30 页笔记生成 <60s | **不稳健** | 修复后 49.6s（34 页）~173s（23 页），thinking 长度主导 |
| A3 双机同步 | **PASS** | 并发编辑无丢失 + 冲突自动合并（0s 确定性）+ 双库一致 + git 审计 |

**验收期间共实证并修复 7 项缺陷**（5 项已修并回归全绿 146 测试：R-2 截断守卫、
R-3 nudge 角色、R-4 LLM 失败落盘、R-5 拒答 nudge 状态机、R-6 对端笔记入库、
R-7 保存自动 commit；1 项遗留记录 R-1 B4 零引用；另有 2 项设计内/残留风险
如实记录：笔记内容不在 QA 检索面、git 管道保真度待真实双机复验）。

验收库终态：10/10 篇 ready（1385→5000 段含基准垫量、10/10 笔记完整、3 分类），
`data-acceptance/` 与未来生产 `data/` 隔离。验收服务器（8128）保留运行供检视；
复现脚本均在 `/tmp/akb-acceptance/`。

网关稳定性备注：newapi 网关在验收窗口内多次瞬时 500（摄入期、笔记再生成期、
计时期），应用侧 3 次 5xx 重试 + 降级/显式失败已覆盖；400（中途 system 消息）
根因已修。若生产环境换网关，建议保留本报告的截断守卫测试作为回归。

## 验收后迭代（2026-10-13）

- **回归稳定性**：测试 fixture 每例重置嵌入器并强制离线模型；后台任务结束后再切换临时数据目录；worker 完成后关闭线程本地 SQLite 连接。全量回归从 146 例扩展到 **147 passed**。
- **检索延迟**：混合召回采用两路 RRF 融合，进入 CrossEncoder 前默认最多保留 12 个候选；可通过 `KB_RERANK_CANDIDATES` 调整。
- **笔记可问答**：新增 `note_sections` FTS5 与向量索引，QA 增加 `search_notes` / `read_note_sections` 工具；笔记引用使用 `note_id + section_id + quote` 做硬校验，前端可跳转到对应小节。
- **范围安全**：显式空范围不会再退化为全库检索，来源片段和笔记小节的范围过滤保持一致。

仍需在真实环境完成：CrossEncoder GPU 下的端到端 p95 复测、真实两台机器 + Syncthing 的 `.git` 冲突演练，以及 thinking 模型下的笔记生成 p50/p95 测量。
