# Semantic Scholar 检索

Semantic Scholar 适合做相关性发现、引用图扩展和开放获取链接补充。API 搜索时应明确年份、领域和返回字段，并保存 query 与访问日期。

## 推荐字段

```text
title,authors,abstract,year,venue,publicationTypes,externalIds,
openAccessPdf,citationCount,referenceCount,citationStyles
```

可以使用 `Computer Science` 领域和年份过滤作为召回约束，但领域字段不能替代对标题、摘要和方法的人工/agent 判断。

## 引用图

对核心论文可以继续读取 references、citations 和 related papers，寻找：

- 先驱工作；
- 后续改进；
- 反例和批评；
- 不同版本或同一工作的重复记录。

引用关系用于扩展检索，不代表被引用论文支持当前论断。最终论断必须回到实际论文内容。
