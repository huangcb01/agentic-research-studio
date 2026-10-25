import { execFile, execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { dirname, isAbsolute, join, relative } from "node:path";
import type { RpcInput } from "@getpaseo/plugin";
import type { PluginHandlerContext } from "@getpaseo/plugin/server";
import { z } from "zod";
import {
  kbFeedback,
  kbIngest,
  kbJobs,
  kbNote,
  kbNotes,
  kbQa,
  kbRadar,
  kbSearch,
  kbSnapshot,
} from "../shared/kb";

const MARKER = "app/mcp.py";

/** 从 cwd 向上找含 app/mcp.py 的目录（= KB 仓库根）。找不到返回 null。 */
export function findKbRepo(cwd: string): string | null {
  if (!cwd) return null;
  let dir = cwd;
  for (let i = 0; i < 5; i++) {
    if (existsSync(join(dir, MARKER))) return dir;
    const parent = dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return null;
}

export interface KbEnv {
  writable: boolean;
  token: string | null;
  dataDir: string | null;
  port: number | null;
}

/** 读 KB 仓库 .env：写门控开关 / token / 数据目录 / 端口（相对路径按仓库根解析）。 */
export function readKbEnv(repo: string): KbEnv {
  try {
    const env = readFileSync(join(repo, ".env"), "utf8");
    const pick = (key: string): string =>
      (env.match(new RegExp(`^${key}=(.*)$`, "m"))?.[1] ?? "").trim().replace(/^["']|["']$/g, "");
    const raw = pick("KB_MCP_WRITABLE").toLowerCase();
    const writable = ["1", "true", "yes", "on"].includes(raw);
    const token = pick("KB_MCP_TOKEN");
    let dataDir = pick("KB_DATA_DIR") || null;
    if (dataDir && !isAbsolute(dataDir)) dataDir = join(repo, dataDir);
    const portRaw = parseInt(pick("KB_PORT"), 10);
    const port = Number.isFinite(portRaw) && portRaw > 0 ? portRaw : null;
    return { writable, token: writable && token ? token : null, dataDir, port };
  } catch {
    return { writable: false, token: null, dataDir: null, port: null };
  }
}

// ---------------- RPC：kbstat 快照 ----------------

function runKb(repo: string, args: string[], timeoutMs: number, module = "app.kbui"): Promise<unknown> {
  return new Promise((resolve, reject) => {
    execFile(
      "uv",
      ["run", "python", "-m", module, ...args],
      { cwd: repo, timeout: timeoutMs, maxBuffer: 10 * 1024 * 1024 },
      (err, stdout, stderr) => {
        if (err) {
          reject(new Error(`${module} 失败: ${(stderr || err.message).slice(0, 500)}`));
          return;
        }
        try {
          resolve(JSON.parse(stdout));
        } catch {
          reject(new Error(`${module} 输出不是 JSON`));
        }
      },
    );
  });
}

const runKbstat = (repo: string, args: string[]) => runKb(repo, args, 20_000, "app.kbstat");

// ---------------- HTTP 快路径 ----------------
// Web 服务（uvicorn，同机）跑着时直接调 REST：2~20ms。服务未运行/超时则返回 null，
// 由各 handler 回退到 `uv run` 子进程（与 Web 同一代码路径，只是慢）。

const API_TIMEOUT_MS = 2_500;

async function kbApi(root: string, path: string): Promise<unknown | null> {
  const env = readKbEnv(root);
  const base = `http://127.0.0.1:${env.port ?? 8000}`;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), API_TIMEOUT_MS);
  try {
    const res = await fetch(`${base}${path}`, { signal: ctrl.signal });
    if (!res.ok) return null;
    return (await res.json()) as unknown;
  } catch {
    return null; // 连接拒绝（服务未运行）/ 超时 / 非 JSON
  } finally {
    clearTimeout(timer);
  }
}

export async function snapshot({ repo }: RpcInput<typeof kbSnapshot>) {
  const root = findKbRepo(repo);
  if (!root) throw new Error("该工作区不是知识库（未找到 app/mcp.py）");
  const viaApi = await snapshotViaApi(root);
  if (viaApi) return viaApi;
  return (await runKbstat(root, [])) as z.input<typeof kbSnapshot.output>;
}

/** Web 服务在跑时并行拉 5 个端点拼出与 kbstat 同形状的快照；任一部分失败返回 null。 */
async function snapshotViaApi(root: string): Promise<z.input<typeof kbSnapshot.output> | null> {
  const env = readKbEnv(root);
  const port = env.port ?? 8000;
  try {
    const [health, stats, digestRes, jobsRes, eventsRes] = await Promise.all([
      kbApi(root, "/healthz"),
      kbApi(root, "/api/admin/stats"),
      kbApi(root, "/api/digest/latest?limit=10"),
      kbApi(root, "/api/jobs?limit=10"),
      kbApi(root, "/api/admin/events?limit=20"),
    ]);
    if (!health || !stats || !digestRes || !jobsRes || !eventsRes) return null;
    const h = health as Record<string, unknown>;
    const counts = (stats as { counts?: unknown }).counts;
    if (!counts || typeof counts !== "object") return null;
    return {
      version: String(h.version ?? ""),
      llm_mode: String(h.llm_mode ?? ""),
      embed_mode: String(h.embed_mode ?? ""),
      is_primary: Boolean(h.is_primary),
      data_dir: env.dataDir ?? join(root, "data"),
      service: { up: true, port, health: h },
      counts: counts as z.input<typeof kbSnapshot.output>["counts"],
      latest_digest: digestRes,
      recent_events: ((eventsRes as { events?: unknown[] }).events ?? []) as z.input<
        typeof kbSnapshot.output
      >["recent_events"],
      recent_jobs: ((jobsRes as { jobs?: unknown[] }).jobs ?? []) as z.input<
        typeof kbSnapshot.output
      >["recent_jobs"],
    };
  } catch {
    return null;
  }
}

// ---------------- RPC：附件源检索 ----------------

let cachedRepo: string | null = null;
let cachedAt = 0;

/** 从 daemon 的 workspace 列表发现 KB 仓库（60s 缓存）。 */
async function discoverRepo(context: PluginHandlerContext): Promise<string | null> {
  if (cachedRepo && Date.now() - cachedAt < 60_000) return cachedRepo;
  try {
    const res = (await context.paseo.workspaces.list()) as unknown as {
      entries: Array<{ directory?: string | null }>;
    };
    for (const ws of res.entries ?? []) {
      const repo = findKbRepo(ws.directory ?? "");
      if (repo) {
        cachedRepo = repo;
        cachedAt = Date.now();
        return repo;
      }
    }
  } catch {
    // workspace 列表不可用 → 退回缓存
  }
  return cachedRepo;
}

let cachedHost = "";

/** Web 服务可达地址（Tailscale IP 优先，供附件 URL 点击跳转）；端口取 .env 的 KB_PORT。 */
function webBase(root: string): string {
  const port = readKbEnv(root).port ?? 8000;
  if (!cachedHost) {
    try {
      const ip = execFileSync("tailscale", ["ip", "-4"], { timeout: 3_000 }).toString().trim();
      if (ip) cachedHost = ip;
    } catch {
      // tailscale 不可用
    }
    if (!cachedHost) cachedHost = "127.0.0.1";
  }
  return `http://${cachedHost}:${port}`;
}

export async function search({ query }: RpcInput<typeof kbSearch>, context: PluginHandlerContext) {
  const repo = await discoverRepo(context);
  if (!repo) return { items: [] };
  if (!query.trim()) return { items: [] };
  const base = webBase(repo);
  const [notesRes, sourcesRes] = await Promise.allSettled([
    runKbstat(repo, ["search", "--kind", "notes", "--q", query, "--k", "5"]),
    runKbstat(repo, ["search", "--kind", "sources", "--q", query, "--k", "5"]),
  ]);
  const items: Array<{
    id: string;
    identifier: string;
    title: string;
    subtitle?: string;
    url: string;
    text: string;
    resourceType: string;
  }> = [];
  if (notesRes.status === "fulfilled") {
    for (const it of (notesRes.value as { items: Array<Record<string, unknown>> }).items ?? []) {
      items.push({
        id: String(it.id),
        identifier: `note:${String(it.id)}`,
        title: String(it.title || it.id),
        subtitle: "知识库笔记",
        url: `${base}/#/notes/${encodeURIComponent(String(it.id))}`,
        text: String(it.text || ""),
        resourceType: "note",
      });
    }
  }
  if (sourcesRes.status === "fulfilled") {
    for (const it of (sourcesRes.value as { items: Array<Record<string, unknown>> }).items ?? []) {
      items.push({
        id: String(it.id),
        identifier: `source:${String(it.id)}`,
        title: String(it.title || it.id),
        subtitle: it.url ? `来源 · ${String(it.url).slice(0, 60)}` : "来源",
        url: String(it.url || `${base}/`),
        text: String(it.text || ""),
        resourceType: "source",
      });
    }
  }
  return { items };
}

// ---------------- RPC：UI 面板（kbui） ----------------

function requireKbRepo(repo: string): string {
  const root = findKbRepo(repo);
  if (!root) throw new Error("该工作区不是知识库（未找到 app/mcp.py）");
  return root;
}

export async function radar({ repo }: RpcInput<typeof kbRadar>) {
  const root = requireKbRepo(repo);
  const res = await kbApi(root, "/api/digest/latest?limit=30");
  if (res) {
    const r = res as { run?: unknown; items?: unknown[] };
    return {
      run: (r.run ?? null) as z.input<typeof kbRadar.output>["run"],
      items: (r.items ?? []) as z.input<typeof kbRadar.output>["items"],
    };
  }
  return (await runKb(root, ["radar", "--limit", "30"], 30_000)) as z.input<typeof kbRadar.output>;
}

export async function qa({ repo, recId, question }: RpcInput<typeof kbQa>) {
  const args = question ? ["qa", recId, question] : ["qa", recId];
  // 带问题 = 一轮 LLM 调用（入库后含全文检索），可能 30~120s
  return (await runKb(requireKbRepo(repo), args, 300_000)) as z.input<typeof kbQa.output>;
}

export async function feedback({ repo, recId, status }: RpcInput<typeof kbFeedback>) {
  return (await runKb(requireKbRepo(repo), ["feedback", recId, status], 30_000)) as z.input<
    typeof kbFeedback.output
  >;
}

export async function ingest({ repo, arxivId }: RpcInput<typeof kbIngest>) {
  const root = requireKbRepo(repo);
  const env = readKbEnv(root);
  if (!env.writable || !env.token) {
    throw new Error("写操作已关闭：请在 KB 仓库 .env 设置 KB_MCP_WRITABLE=1 与 KB_MCP_TOKEN");
  }
  // 等价 Web POST /api/sources/arxiv：新论文下载入库，failed 来源自动转重试
  return (await runKb(root, ["ingest", arxivId], 300_000)) as z.input<typeof kbIngest.output>;
}

export async function notes({ repo }: RpcInput<typeof kbNotes>) {
  const root = requireKbRepo(repo);
  // 笔记 + 分类树并行取（面板按分类树分组；分类树仅 API 热态有，回退模式缺省）
  const [res, catsRes] = await Promise.all([
    kbApi(root, "/api/notes?limit=200"),
    kbApi(root, "/api/categories/tree"),
  ]);
  const data = (res
    ? (res as z.input<typeof kbNotes.output>)
    : (await runKb(root, ["notes"], 30_000)) as z.input<typeof kbNotes.output>) as {
    notes?: Array<Record<string, unknown>>;
  };
  // 层级展示：给目录内文件加可点击 URL（笔记本体在面板内打开，附件走系统浏览器）
  const base = webBase(root);
  for (const n of data.notes ?? []) {
    const dir = String(n.md_path ?? "").split("/")[1] ?? "";
    if (!dir) continue;
    const files = n.files as Array<Record<string, unknown>> | undefined;
    if (!Array.isArray(files)) continue;
    for (const f of files) {
      f.url = `${base}/api/notes/file?path=${encodeURIComponent(`${dir}/${String(f.name)}`)}`;
    }
  }
  const tree = (catsRes as { tree?: unknown[] } | null)?.tree;
  if (Array.isArray(tree)) (data as Record<string, unknown>).categories = tree;
  return data as z.input<typeof kbNotes.output>;
}

/** 把 Web get_note 的原始响应映射为面板形状（与 kbui note 同规则：剥 frontmatter + auto 区块标记）。 */
function noteFromApi(root: string, res: unknown, noteId: string): {
  note_id: string;
  title: string;
  relpath: string;
  md: string;
} {
  const r = res as { md?: string; frontmatter?: Record<string, unknown>; md_path?: string };
  let md = r.md ?? "";
  if (md.startsWith("---")) {
    const end = md.indexOf("\n---", 3);
    if (end > 0 && end < 2000) md = md.slice(end + 4).replace(/^\n+/, "");
  }
  md = md.replace(/<!--[\s\S]*?-->\s*/g, "");
  const env = readKbEnv(root);
  const notesDir = env.dataDir ? join(env.dataDir, "notes") : join(root, "data", "notes");
  // 目录名=标题：实际路径以 API 的 md_path（相对 data/）为准，旧版回退 <id>/note.md
  const relInNotes = r.md_path ? String(r.md_path).replace(/^notes\//, "") : join(noteId, "note.md");
  return {
    note_id: noteId,
    title: String(r.frontmatter?.title || noteId),
    relpath: relative(root, join(notesDir, relInNotes)),
    md,
  };
}

export async function note({ repo, noteId }: RpcInput<typeof kbNote>) {
  const root = requireKbRepo(repo);
  const res = await kbApi(root, `/api/notes/${encodeURIComponent(noteId)}`);
  const base = res
    ? noteFromApi(root, res, noteId)
    : ((await runKb(root, ["note", noteId], 30_000)) as {
        note_id: string;
        title: string;
        relpath: string;
        md: string;
      });
  const md = await renderCites(root, base.md);
  return { ...base, md, web_url: `${webBase(root)}/#/notes/${encodeURIComponent(noteId)}` };
}

// ---------------- 行内引用锚点 → 编号引文 ----------------
// 笔记 AI 区块含行内锚点 [[@src:SID#SEQ]]（指向来源片段；Web 前端渲染为可点击引用链接）。
// 宿主 Markdown 组件不认识该语法，这里做展示层转换：行内变 [1] [2] …，
// 文末追加「引文」列表（来源标题 + 段号，可点击跳 Web 来源对应段）。仅展示，不改盘上文件。

const ANCHOR_RE = /\[\[@src:([A-Za-z0-9_\-]+)#(\d+)\]\]/g;

async function renderCites(root: string, md: string): Promise<string> {
  const seen: Array<{ sid: string; seq: number }> = [];
  const num = new Map<string, number>();
  for (const m of md.matchAll(ANCHOR_RE)) {
    const key = `${m[1]}#${m[2]}`;
    if (!num.has(key)) {
      num.set(key, seen.length + 1);
      seen.push({ sid: m[1], seq: Number(m[2]) });
    }
  }
  if (!seen.length) return md;
  let out = md;
  for (const { sid, seq } of seen) {
    out = out.split(`[[@src:${sid}#${seq}]]`).join(`[${num.get(`${sid}#${seq}`)}]`);
  }
  const base = webBase(root);
  const titleOf = new Map<string, string>();
  for (const sid of [...new Set(seen.map((a) => a.sid))]) {
    const r = (await kbApi(root, `/api/sources/${encodeURIComponent(sid)}`)) as { title?: string } | null;
    const t = r?.title || sid;
    titleOf.set(sid, t.length > 40 ? `${t.slice(0, 40)}…` : t);
  }
  const refs = seen
    .map(
      (a, i) =>
        `${i + 1}. [${titleOf.get(a.sid) ?? a.sid} · 段 ${a.seq}](${base}/#/sources/${a.sid}?seg=${a.seq})`,
    )
    .join("\n");
  return `${out.trimEnd()}\n\n**引文**\n${refs}\n`;
}

export async function jobs({ repo }: RpcInput<typeof kbJobs>) {
  const root = requireKbRepo(repo);
  const res = await kbApi(root, "/api/jobs?limit=5");
  if (res) return res as z.input<typeof kbJobs.output>;
  return (await runKb(root, ["jobs"], 15_000)) as z.input<typeof kbJobs.output>;
}
