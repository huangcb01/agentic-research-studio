# AI 论文来源策略

本 skill 的外部来源注册表只覆盖人工智能和机器学习论文研究。

## 允许使用的来源

| 来源 | 主要用途 | 关键限制 |
|---|---|---|
| arXiv | 最新预印本、论文全文和版本 | 使用 AI/ML 类别过滤；预印本必须单独标注 |
| Semantic Scholar | 相关论文、引用关系、作者和开放获取链接 | 结果是发现线索，关键论断仍需回读原文 |
| OpenAlex | 元数据、主题、作者、机构和引用 | 用主题、年份和关键词控制范围 |
| Crossref | DOI、期刊/会议元数据和出版状态 | 不负责判断论文是否属于 AI |
| Hugging Face Papers | AI 论文补充发现和热度线索 | 热度不等于相关性或质量 |

## arXiv 类别

默认类别：

```text
cs.AI, cs.LG, cs.CL, cs.CV, cs.NE, stat.ML
```

当前项目不把 `cs.IR` 放入默认类别。用户明确指定其他类别时，可以在该次研究中临时加入，但必须记录类别变化。

## 记录要求

每次检索保留：来源名称、查询式、类别/过滤器、时间范围、访问时间、结果数量和分页信息。每条论文至少保留一个稳定标识符：DOI、arXiv ID、Semantic Scholar ID 或 OpenAlex ID。

## 质量标记

记录中区分：

- peer-reviewed conference paper；
- journal article；
- workshop paper；
- preprint；
- metadata-only 或 full-text-retrieved。

不要用引用数、热度或搜索排名替代全文证据和方法质量判断。
