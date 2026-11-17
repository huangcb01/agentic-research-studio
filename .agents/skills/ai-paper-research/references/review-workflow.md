# AI 论文综述工作流

## 阶段

1. **问题和范围**：确定 AI 子领域、任务、时间、论文类型和纳入标准；
2. **检索**：使用至少两个互补的 AI 学术来源，记录查询式、过滤器、日期和结果数量；
3. **筛选**：标题 → 摘要 → 全文，记录排除理由；
4. **提取**：问题、方法、数据、训练/推理设置、指标、结果、局限、代码和数据集；
5. **质量评价**：区分预印本和正式发表版本，检查实验是否足以支持结论；
6. **综合**：按方法路线、任务或证据主题比较，不按单篇论文堆叠摘要；
7. **核验和保存**：逐条核对引用支持，并将研究笔记写入知识库。

## 证据矩阵

建议字段：

```text
paper_id, title, authors, year, venue, peer_reviewed, task,
method_family, model_or_system, datasets, metrics, main_result,
limitations, code_url, data_url, evidence_segments, confidence
```

对关键结果保留原文片段、页码/章节或可访问 URL。没有全文时，把相应字段标记为 unavailable 或 abstract-only。

## 输出结构

研究笔记至少包含：问题定义、范围和检索方法、主线分类、方法比较、实验与证据、局限和开放问题、参考论文。所有库内论断都要能回到真实的 `[[@src:SOURCE_ID#SEQ]]` 锚点。
