import { defineAttachmentSource, defineRpc } from "@getpaseo/plugin";
import { z } from "zod";

// kbstat 状态快照（面板数据源）。digest/事件/任务结构较松散，用 unknown 防御。
export const kbSnapshot = defineRpc({
  name: "kb.snapshot",
  input: z.object({ repo: z.string() }),
  output: z.object({
    version: z.string(),
    llm_mode: z.string(),
    embed_mode: z.string(),
    is_primary: z.boolean(),
    data_dir: z.string(),
    service: z.object({
      up: z.boolean(),
      port: z.number(),
      health: z.record(z.string(), z.unknown()).optional(),
    }),
    counts: z.object({
      sources: z.number(),
      sources_by_status: z.record(z.string(), z.number()),
      notes: z.number(),
      segments: z.number(),
      categories: z.number(),
      conflict_files: z.number(),
    }),
    latest_digest: z.unknown(),
    recent_events: z.array(z.unknown()),
    recent_jobs: z.array(z.unknown()),
  }),
});

// 附件源检索：picker 只能传 query；repo 由服务端从 daemon workspace 列表自行发现。
const kbItemSchema = z.object({
  id: z.string(),
  identifier: z.string(),
  title: z.string(),
  subtitle: z.string().optional(),
  url: z.url(),
  text: z.string(),
  resourceType: z.string(),
});

export const kbSearch = defineRpc({
  name: "kb.search",
  input: z.object({ query: z.string() }),
  output: z.object({ items: z.array(kbItemSchema) }),
});

export const kbAttach = defineAttachmentSource({
  id: "kb",
  title: "KB 笔记 / 来源",
  icon: "BookOpen",
  pickerTitle: "附加知识库条目",
  searchPlaceholder: "搜索笔记与来源…",
  search: kbSearch,
});
