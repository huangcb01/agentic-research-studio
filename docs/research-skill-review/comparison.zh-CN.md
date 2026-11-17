# 两个深度研究 Skill 对比审阅

审阅对象：

- [Weizhena `research-deep`](./weizhena-research-deep.zh-CN.md)
- [K-Dense `literature-review`](./kdense-literature-review.zh-CN.md)

原文分别来自：

- <https://github.com/Weizhena/Deep-Research-skills/blob/master/skills/research-codex-zh/research-deep/SKILL.md>
- <https://github.com/K-Dense-AI/scientific-agent-skills/blob/main/skills/literature-review/SKILL.md>

## 核心定位

Weizhena 是一个“按条目并行执行”的调研流水线。它假设已经存在 `outline.yaml`，每个条目有一组字段，然后为每个条目启动独立 agent，输出结构化 JSON。它更像批处理编排器。

K-Dense 是一套“方法学约束”。它把文献综述拆成规划、检索、筛选、提取与质量评价、综合、引用核验、文档生成七个阶段，重点是搜索可复现、记录/报告/研究的区分、PRISMA 计数和证据质量。

## 主要差异

| 方面 | Weizhena `research-deep` | K-Dense `literature-review` |
|---|---|---|
| 输入 | `outline.yaml`、条目、字段定义 | 综述问题、范围、纳入/排除标准、数据库和时间限制 |
| 研究单位 | 一个条目一个 JSON 文件 | 一个综述问题及其记录、报告、研究集合 |
| 并行方式 | 按 `batch_size` 和 `items_per_agent` 启动独立 agent | 文档描述的是方法阶段，并不强制一个具体并行拓扑 |
| 结果格式 | JSON、`uncertain` 数组、每条目独立输出 | Markdown/PDF 综述、完整参考文献、搜索和筛选记录 |
| 证据规则 | 要求不确定字段标记，并运行 JSON 完整性验证 | 要求记录检索式、日期、结果数、排除理由、全文获取状态、质量评价和引用支持 |
| 论文研究 | 有 academic-papers 搜索模块，可接 arXiv、Semantic Scholar 等 | 能使用 arXiv、Semantic Scholar 等，但更偏系统综述方法，不专门限定 AI |
| 续跑 | 检查已完成 JSON，跳过已完成条目 | 原文强调可复现记录和证据覆盖，没有同样具体的批处理续跑协议 |
| 人工参与 | 批次之间需要批准 | 系统综述中要求独立资格判断和分歧记录 |
| 适合当前 KB MCP | 需要把 JSON/文件输出改成 MCP 工具调用 | 更容易把 `kb_search`、`kb_read_segment` 映射为证据来源，但报告保存仍需适配 `kb_create_note` |

## 对 AI 论文调研的判断

Weizhena 更适合“列出一批 AI 系统、论文或方法，逐个填字段并并行调查”。例如比较不同 agent 框架、模型、benchmark 或产品。它对输出结构很强，但默认的字段值必须是英文，且验证脚本路径写死为 `~/.codex/skills/research/validate_json.py`，接入 Paseo 前需要改造。

K-Dense 更适合“围绕一个 AI 研究问题做可复现的文献综述”。例如：

- 某一类 RAG 方法的演进；
- test-time scaling 方法的系统比较；
- 多模态 agent 的 benchmark 综述；
- 某个训练方法的研究空白和证据质量评估。

它对“检索到什么、为什么纳入、哪些全文没有获取、某条论断由哪个来源支持”约束得更清楚，比较适合接入个人知识库。

## 是否一起使用

不建议把两套完整 skill 同时安装并暴露给 agent。两者都会定义研究规划、搜索、并行执行和报告输出，可能造成：

- 两个 `/research` 或相似命令冲突；
- 同一主题重复搜索；
- `outline.yaml`/JSON 输出和 Markdown/PRISMA 输出互相竞争；
- 两套完成条件和引用规则不一致；
- agent 在不同阶段切换工作流，导致结果不稳定。

可以采用“一个主流程 + 一组方法规则”的组合，但不要把两个完整流程叠加：

1. 以 K-Dense 的检索记录、筛选、证据质量和引用核验作为主规则；
2. 只借鉴 Weizhena 的批处理并行和阶段性续跑；
3. 当前 Paseo agent 只暴露一组 KB MCP 工具；
4. 最终报告通过 `kb_create_note(note_type=research)` 和 `kb_write_note` 保存；
5. 外部论文只有在 agent 主动调用 `kb_ingest_file` 后才会保存 PDF 或其他原件。

## 对当前项目的建议

如果目标是“当前 Paseo agent 完成 AI 论文综述，并把证据和研究笔记写回知识库”，建议选择 K-Dense 的 `literature-review` 作为主 skill，再把 Weizhena 的以下做法作为可选扩展：

- 研究前先生成问题和子问题大纲；
- 将大量论文按批次分派给独立 agent；
- 每个条目保留结构化中间结果；
- 支持中断后续跑。

不应直接照搬 Weizhena 的文件路径、独立 web researcher agent 或 JSON 输出协议。它们应该改成：

```text
本地检索       → kb_search / kb_read_segment
论文元数据     → agent 的论文搜索工具
论文入库       → kb_ingest_file
研究笔记       → kb_create_note(note_type=research) + kb_write_note
引用核验       → kb_read_segment + 外部来源回读
```

这两份译稿和对比稿只是审阅材料，目前没有安装或启用任何外部 skill。
