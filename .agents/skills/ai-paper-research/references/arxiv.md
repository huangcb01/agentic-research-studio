# arXiv 检索

## 查询结构

AI 论文检索优先使用 arXiv export API。常用查询结构：

```text
all:"<关键词>" AND (cat:cs.AI OR cat:cs.LG OR cat:cs.CL OR cat:cs.CV OR cat:cs.NE OR cat:stat.ML)
```

需要日期限制时加入：

```text
AND submittedDate:[YYYYMMDD0000 TO YYYYMMDD2359]
```

按 `submittedDate` 倒序获取最新论文；研究经典工作时改用相关性排序，并通过标题、作者和引用关系补充。

## 字段

保留：

- arXiv ID 和版本号；
- 标题、作者、摘要；
- published / updated 日期；
- primary category 和全部 categories；
- abstract URL、PDF URL；
- 检索日期和使用的 query。

## 版本与证据

同一 arXiv ID 的不同版本不应作为不同论文重复计算。使用最新版本全文时，记录版本号；如果综述讨论版本变化，单独说明变化来源。

arXiv 是预印本来源。若存在会议或期刊版本，优先用出版版本确认最终结果，并在报告中保留 arXiv 与正式版本的对应关系。
