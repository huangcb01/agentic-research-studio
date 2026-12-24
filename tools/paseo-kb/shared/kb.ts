import { defineAttachmentSource, defineRpc, defineSubscription } from "@getpaseo/plugin";
import { z } from "zod";

/** 「知识库笔记」标签页的调用参数（与 addWorkspacePanel({ params }) 及 workspaceLayout.open 共享）。 */
export const kbNotePanelParams = z.object({
  noteId: z.string().optional(),
  title: z.string().optional(),
});
export type KbNotePanelParams = z.infer<typeof kbNotePanelParams>;

/** Agent 回合结束且创建/写入了调研笔记（type=research）时，服务端向客户端推送右侧分屏打开事件。 */
export const kbResearchNoteReady = defineSubscription({
  name: "kb.research_note_ready",
  input: z.object({}),
  event: z.object({
    workspaceId: z.string(),
    agentId: z.string(),
    turnId: z.string().nullable(),
    noteId: z.string(),
    title: z.string(),
    relPath: z.string().optional(),
  }),
});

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

// 暂存选中内容：笔记编辑区「附加到消息」→ 服务端暂存 30 分钟 →
// 附件 picker（kb.search）顶部置顶展示，无需搜索词即可附加进 composer 消息。
export const kbStage = defineRpc({
  name: "kb.stage",
  input: z.object({
    repo: z.string(),
    noteId: z.string(),
    title: z.string(),
    text: z.string().min(1),
  }),
  output: z.object({ ok: z.literal(true), label: z.string() }),
});

// ---------------- UI 面板数据源（kbui CLI） ----------------
// 面板数据结构与 Web API 同源，字段较松散，用 unknown / passthrough 防御。

export const kbRadar = defineRpc({
  name: "kb.radar",
  input: z.object({ repo: z.string() }),
  output: z.object({
    run: z.record(z.string(), z.unknown()).nullable().optional(),
    items: z.array(z.record(z.string(), z.unknown())),
  }),
});

export const kbQa = defineRpc({
  name: "kb.qa",
  input: z.object({ repo: z.string(), recId: z.string(), question: z.string().optional() }),
  output: z.object({
    session_id: z.string(),
    messages: z.array(
      z.object({ role: z.string(), content: z.string(), ts: z.string().optional() }),
    ),
    answer: z.string().optional(),
  }),
});

export const kbFeedback = defineRpc({
  name: "kb.feedback",
  input: z.object({ repo: z.string(), recId: z.string(), status: z.string() }),
  output: z.object({ ok: z.boolean() }),
});

export const kbIngest = defineRpc({
  name: "kb.ingest",
  input: z.object({ repo: z.string(), arxivId: z.string() }),
  output: z.object({
    source_id: z.string().optional(),
    job_id: z.string().optional(),
    status: z.string().optional(),
    retried: z.boolean().optional(),
    duplicate_of: z.string().optional(),
    title: z.string().optional(),
    authors: z.string().optional(),
  }),
});

export const kbNotes = defineRpc({
  name: "kb.notes",
  input: z.object({ repo: z.string() }),
  output: z.object({
    notes: z.array(z.record(z.string(), z.unknown())),
    // 分类树（/api/categories/tree 的 tree）：面板按它分组笔记。
    // 仅 API 热态可用（kbui 回退路径缺失 → 可选，客户端全归「未分类」）。
    categories: z.array(z.record(z.string(), z.unknown())).optional(),
  }),
});

export const kbNote = defineRpc({
  name: "kb.note",
  input: z.object({ repo: z.string(), noteId: z.string() }),
  output: z.object({
    note_id: z.string(),
    title: z.string(),
    relpath: z.string(),
    abspath: z.string().optional(),
    md: z.string(),
  }),
});

export const kbJobs = defineRpc({
  name: "kb.jobs",
  input: z.object({ repo: z.string() }),
  output: z.object({ jobs: z.array(z.record(z.string(), z.unknown())) }),
});

// ---------------- 通用 API 透传（Web 功能迁移到面板的数据通道） ----------------
// 插件热态依赖本机 KB 服务（:KB_PORT）。panel 组件经此直打 /api/*，
// 免为每个端点写单独 RPC。守卫：path 必须以 /api/ 开头（base 固定 127.0.0.1）。

export const kbApi = defineRpc({
  name: "kb.api",
  input: z.object({
    repo: z.string(),
    path: z.string().startsWith("/api/"),
    method: z.enum(["GET", "POST", "PUT", "DELETE"]).default("GET"),
    body: z.record(z.string(), z.unknown()).optional(),
  }),
  output: z.object({
    status: z.number(),
    data: z.unknown(),
  }),
});

// 本地文件路径入库（面板无文件选择器：用户给路径，server 端读文件 multipart 上传）
export const kbIngestPath = defineRpc({
  name: "kb.ingest_path",
  input: z.object({ repo: z.string(), path: z.string() }),
  output: z.object({
    source_id: z.string().optional(),
    job_id: z.string().optional(),
    status: z.string().optional(),
    duplicate_of: z.string().optional(),
    reason: z.string().optional(),
    title: z.string().optional(),
    filename: z.string().optional(),
  }),
});

// 导出（BibTeX / 笔记 zip / 全量备份）：server 端请求 /api/export/*，
// 把 blob 写到临时文件并返回路径（面板无下载语义）。
export const kbExportFile = defineRpc({
  name: "kb.export_file",
  input: z.object({
    repo: z.string(),
    what: z.enum(["bib", "notes", "backup"]),
    scope: z.record(z.string(), z.unknown()).optional(),
  }),
  output: z.object({ file_path: z.string(), size: z.number() }),
});

// ---------------- 文件定位（用 Paseo 内置文件查看器打开） ----------------
// 插件 API 没有 openFile：面板用宿主 Markdown 的文件链接把磁盘文件交给 Paseo 的文件标签页
// （见 client/kb-file.tsx）。这里把 KB 资源定位到磁盘，返回适合做链接的路径
// （KB 仓库根内用相对路径，否则绝对路径）；文件不存在或无法定位时 path 为 null，面板回退浏览器。

export const kbFilePath = defineRpc({
  name: "kb.file_path",
  input: z.discriminatedUnion("kind", [
    // 论文雷达的图：返回图所在目录（调用方再拼 filename）
    z.object({ kind: z.literal("figure-dir"), repo: z.string(), recId: z.string() }),
    // 雷达里一篇论文的 PDF：已入库是来源原件，否则 KB 服务按需下载到缓存（首次较慢）
    z.object({ kind: z.literal("paper-pdf"), repo: z.string(), recId: z.string() }),
    // 来源最新版本的原件
    z.object({ kind: z.literal("source-file"), repo: z.string(), sourceId: z.string() }),
  ]),
  output: z.object({ path: z.string().nullable() }),
});

// Web 服务可达地址（面板内「打开原件」跳系统浏览器用；端口取 .env KB_PORT）
export const kbWebBase = defineRpc({
  name: "kb.web_base",
  input: z.object({ repo: z.string() }),
  output: z.object({ base: z.string() }),
});

// 面板打开时静默探活；服务未运行时由插件后台拉起，不显示首次启动向导。
export const kbEnsureService = defineRpc({
  name: "kb.ensure_service",
  input: z.object({ repo: z.string() }),
  output: z.object({ up: z.boolean(), started: z.boolean(), port: z.number(), error: z.string().optional() }),
});
