# OpenAlex 检索

OpenAlex 适合补充论文元数据、主题、作者、机构、引用和相关工作。使用 Works API 时保留原始查询 URL、过滤器、分页和访问日期。

## 常用查询

```text
https://api.openalex.org/works?search=<query>&per-page=100
```

可组合的过滤方向：

- `from_publication_date` / `to_publication_date`；
- 论文类型和开放获取状态；
- 作者、机构、venue；
- OpenAlex topic/concept ID；
- DOI 或其他外部 ID。

OpenAlex 的主题分类用于召回和排序，不足以单独证明一篇论文属于某个 AI 子领域。应结合标题、摘要、venue 和论文正文判断。

## 记录字段

至少保存：OpenAlex ID、DOI、标题、作者、publication year、primary topic、venue、引用数、开放获取 URL、landing page URL 和原始 query。
