import { execFile, spawn } from "node:child_process";
import { closeSync, existsSync, mkdirSync, openSync, readFileSync, statSync, unlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from "node:path";
import type { RpcInput } from "@getpaseo/plugin";
import type { PluginHandlerContext } from "@getpaseo/plugin/server";
import { z } from "zod";
import {
  kbApi,
  kbExportFile,
  kbFeedback,
  kbEnsureService,
  kbFilePath,
  kbIngest,
  kbIngestPath,
  kbJobs,
  kbNote,
  kbNotes,
  kbQa,
  kbRadar,
  kbSearch,
  kbSnapshot,
  kbStage,
  kbWebBase,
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
// 雷达里未入库论文的 PDF：首次要下载，其余调用用不到这么久
const PDF_TIMEOUT_MS = 60_000;

async function httpGet(root: string, path: string, timeoutMs = API_TIMEOUT_MS): Promise<unknown | null> {
  const env = readKbEnv(root);
  const base = `http://127.0.0.1:${env.port ?? 8000}`;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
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
      httpGet(root, "/healthz"),
      httpGet(root, "/api/admin/stats"),
      httpGet(root, "/api/digest/latest?limit=10"),
      httpGet(root, "/api/jobs?limit=10"),
      httpGet(root, "/api/admin/events?limit=20"),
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

/** Web 服务可达地址（个人模式固定回环地址）；端口取 .env 的 KB_PORT。 */
function webBase(root: string): string {
  const port = readKbEnv(root).port ?? 8000;
  return `http://127.0.0.1:${port}`;
}

// 暂存选中内容（30 分钟有效）：笔记编辑区「附加到消息」→ 附件 picker 置顶展示，无需搜索词
interface StagedItem {
  id: string;
  identifier: string;
  title: string;
  subtitle: string;
  url: string;
  text: string;
  resourceType: string;
  ts: number;
}
let staged: StagedItem | null = null;
const STAGED_TTL = 30 * 60_000;

export async function stage({ repo, noteId, title, text }: RpcInput<typeof kbStage>) {
  const root = requireKbRepo(repo);
  const base = webBase(root);
  // URL 指向笔记源文件（附加后可在系统浏览器打开）；/api/notes/file 要 notes 目录内的相对路径
  let url = `${base}/`;
  try {
    const n = (await httpGet(root, `/api/notes/${encodeURIComponent(noteId)}`)) as { md_path?: string } | null;
    const mdPath = (n?.md_path ?? "").replace(/^notes\//, "");
    if (mdPath) url = `${base}/api/notes/file?path=${encodeURIComponent(mdPath)}`;
  } catch {
    // API 不可达时退回站点根
  }
  staged = {
    id: `stage-${noteId}-${Date.now()}`,
    identifier: `stage:${noteId}`,
    title: `《${title}》选中`,
    subtitle: `笔记选中内容 · ${text.length} 字`,
    url,
    text,
    resourceType: "selection",
    ts: Date.now(),
  };
  return { ok: true as const, label: staged.title };
}

export async function search({ query }: RpcInput<typeof kbSearch>, context: PluginHandlerContext) {
  const repo = await discoverRepo(context);
  if (!repo) return { items: [] };
  const base = webBase(repo);
  const items: Array<{
    id: string;
    identifier: string;
    title: string;
    subtitle?: string;
    url: string;
    text: string;
    resourceType: string;
  }> = [];
  // 暂存选中置顶（无搜索词时也返回，picker 打开即可见）
  if (staged && Date.now() - staged.ts < STAGED_TTL) {
    const { ts, ...item } = staged;
    items.push(item);
  }
  if (!query.trim()) return { items };
  // 笔记项 URL 指向笔记本体的裸文件（Web 已移除；系统浏览器可读 md 文本）
  const notesRes = (await httpGet(repo, "/api/notes?limit=200")) as
    | { notes?: Array<{ id?: string; md_path?: string }> }
    | null;
  const mdPathOf = new Map<string, string>();
  for (const n of notesRes?.notes ?? []) mdPathOf.set(String(n.id), String(n.md_path ?? ""));
  const [notesSearchRes, sourcesRes] = await Promise.allSettled([
    runKbstat(repo, ["search", "--kind", "notes", "--q", query, "--k", "5"]),
    runKbstat(repo, ["search", "--kind", "sources", "--q", query, "--k", "5"]),
  ]);
  if (notesSearchRes.status === "fulfilled") {
    for (const it of (notesSearchRes.value as { items: Array<Record<string, unknown>> }).items ?? []) {
      // /api/notes/file 要 notes 目录内的相对路径（md_path 带 notes/ 前缀，剥掉）
      const mdPath = (mdPathOf.get(String(it.id)) ?? "").replace(/^notes\//, "");
      items.push({
        id: String(it.id),
        identifier: `note:${String(it.id)}`,
        title: String(it.title || it.id),
        subtitle: "知识库笔记",
        url: mdPath
          ? `${base}/api/notes/file?path=${encodeURIComponent(mdPath)}`
          : `${base}/api/notes/${encodeURIComponent(String(it.id))}`,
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
  const res = await httpGet(root, "/api/digest/latest?limit=50");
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
  if (!env.writable) {
    throw new Error("写操作已关闭：请在 KB 仓库 .env 设置 KB_MCP_WRITABLE=1");
  }
  // 等价 Web POST /api/sources/arxiv：新论文下载入库，failed 来源自动转重试
  return (await runKb(root, ["ingest", arxivId], 300_000)) as z.input<typeof kbIngest.output>;
}

export async function notes({ repo }: RpcInput<typeof kbNotes>) {
  const root = requireKbRepo(repo);
  // 笔记 + 分类树并行取（面板按分类树分组；分类树仅 API 热态有，回退模式缺省）
  const [res, catsRes] = await Promise.all([
    httpGet(root, "/api/notes?limit=200"),
    httpGet(root, "/api/categories/tree"),
  ]);
  const data = (res
    ? (res as z.input<typeof kbNotes.output>)
    : (await runKb(root, ["notes"], 30_000)) as z.input<typeof kbNotes.output>) as {
    notes?: Array<Record<string, unknown>>;
  };
  // 层级展示：给目录内文件加可点击 URL（笔记本体在面板内打开，附件走浏览器）；
  // 附件原件另给磁盘路径（Paseo 文件标签页用），文件不在了就不给。
  const base = webBase(root);
  const notesDir = join(kbDataDir(root), "notes");
  for (const n of data.notes ?? []) {
    const dir = String(n.md_path ?? "").split("/")[1] ?? "";
    if (!dir) continue;
    const files = n.files as Array<Record<string, unknown>> | undefined;
    if (!Array.isArray(files)) continue;
    for (const f of files) {
      f.url = `${base}/api/notes/file?path=${encodeURIComponent(`${dir}/${String(f.name)}`)}`;
      const abs = inside(notesDir, resolve(notesDir, dir, String(f.name)));
      f.path = f.kind !== "note" && abs && isFile(abs) ? linkPath(root, abs) : null;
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
  abspath: string;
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
  const abs = join(notesDir, relInNotes);
  return {
    note_id: noteId,
    title: String(r.frontmatter?.title || noteId),
    relpath: relative(root, abs),
    abspath: abs,
    md,
  };
}

export async function note({ repo, noteId }: RpcInput<typeof kbNote>) {
  const root = requireKbRepo(repo);
  const res = await httpGet(root, `/api/notes/${encodeURIComponent(noteId)}`);
  const base = res
    ? noteFromApi(root, res, noteId)
    : ((await runKb(root, ["note", noteId], 30_000)) as {
        note_id: string;
        title: string;
        relpath: string;
        abspath?: string;
        md: string;
      });
  const abspath = base.abspath ?? (isAbsolute(base.relpath) ? base.relpath : resolve(root, base.relpath));
  const md = await renderCites(root, base.md);
  return { ...base, abspath, md };
}

// ---------------- 行内引用锚点 → 编号引文 ----------------
// 笔记 AI 区块含行内锚点 [[@src:SID#SEQ]]（指向来源片段；旧版 Web 前端渲染为可点击引用链接）。
// 宿主 Markdown 组件不认识该语法，这里做展示层转换：行内变 [1] [2] …，
// 文末追加「引文」列表（来源标题 + 段号，纯文本——Web 已移除，不再给链接）。仅展示，不改盘上文件。

const ANCHOR_RE = /\[\[@src:([A-Za-z0-9_\-]+)#(\d+)\]\]/g;

async function renderCites(root: string, md: string): Promise<string> {
  const base = webBase(root);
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
  const details = await Promise.all(
    seen.map(async (a) => {
      const [src, seg] = await Promise.all([
        httpGet(root, `/api/sources/${encodeURIComponent(a.sid)}`),
        httpGet(root, `/api/sources/${encodeURIComponent(a.sid)}/segments/${a.seq}`),
      ]);
      const title = String((src as { title?: string } | null)?.title || a.sid);
      const loc = (seg as { locator?: string } | null)?.locator || "{}";
      let page = 0;
      try { page = Number((JSON.parse(loc) as { page?: number }).page || 0); } catch { page = 0; }
      return { ...a, title: title.length > 40 ? `${title.slice(0, 40)}…` : title, page };
    }),
  );
  for (const [i, a] of details.entries()) {
    const marker = `[[@src:${a.sid}#${a.seq}]]`;
    const href = `${base}/api/sources/${encodeURIComponent(a.sid)}/file?inline=1${a.page ? `#page=${a.page}` : ""}`;
    out = out.split(`\`${marker}\``).join(`[${i + 1}](<${href}>)`);
    out = out.split(marker).join(`[${i + 1}](<${href}>)`);
  }
  const refs = details
    .map((a, i) => `${i + 1}. [${a.title}](<${base}/api/sources/${encodeURIComponent(a.sid)}/file?inline=1${a.page ? `#page=${a.page}` : ""}>) · 段 ${a.seq}${a.page ? ` · p${a.page}` : ""}`)
    .join("\n");
  return `${out.trimEnd()}\n\n**引文**\n${refs}\n`;
}

export async function jobs({ repo }: RpcInput<typeof kbJobs>) {
  const root = requireKbRepo(repo);
  const res = await httpGet(root, "/api/jobs?limit=5");
  if (res) return res as z.input<typeof kbJobs.output>;
  return (await runKb(root, ["jobs"], 15_000)) as z.input<typeof kbJobs.output>;
}

// ---------------- RPC：通用 API 透传 / 文件入库 / 导出 ----------------
// Paseo-only 个人模式：panel 经 kb.api 直打本机 /api/*，不走登录流程。

export async function api({ repo, path, method, body }: RpcInput<typeof kbApi>) {
  const root = requireKbRepo(repo);
  await ensureService({ repo });
  const env = readKbEnv(root);
  const base = `http://127.0.0.1:${env.port ?? 8000}`;
  // 长任务（regenerate / add-source / recluster 等走 LLM）放宽到 3 分钟
  const timeoutMs = method === "GET" ? 10_000 : 180_000;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(`${base}${path}`, {
      method,
      signal: ctrl.signal,
      headers: body ? { "content-type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    const text = await res.text();
    let data: unknown = null;
    try {
      data = text ? JSON.parse(text) : null;
    } catch {
      data = text;
    }
    if (!res.ok) {
      const detail =
        data && typeof data === "object" && "detail" in (data as Record<string, unknown>)
          ? String((data as Record<string, unknown>).detail)
          : `HTTP ${res.status}`;
      throw new Error(detail);
    }
    return { status: res.status, data };
  } catch (e) {
    if (e instanceof Error && e.name === "AbortError") {
      throw new Error(`请求超时（${Math.round(timeoutMs / 1000)}s）`);
    }
    if (e instanceof Error && !(e.message && e.message !== "fetch failed")) {
      throw e; // 上面已构造的业务错误原样抛
    }
    throw new Error(`KB 服务不可达（127.0.0.1:${env.port ?? 8000}）：请确认服务在运行`);
  } finally {
    clearTimeout(timer);
  }
}

type ServiceResult = { up: boolean; started: boolean; port: number; error?: string };
let ensureInFlight: Promise<ServiceResult> | null = null;

/** 探活并按需启动本机 FastAPI。无向导、无登录：Paseo 面板打开时自动准备后台。 */
export function ensureService({ repo }: RpcInput<typeof kbEnsureService>): Promise<ServiceResult> {
  if (ensureInFlight) return ensureInFlight;
  ensureInFlight = ensureServiceOnce(repo).finally(() => {
    ensureInFlight = null;
  });
  return ensureInFlight;
}

async function ensureServiceOnce(repo: string): Promise<ServiceResult> {
  const root = requireKbRepo(repo);
  const env = readKbEnv(root);
  const port = env.port ?? 8000;
  const health = await httpGet(root, "/healthz");
  if (health) return { up: true, started: false, port };

  const cacheDir = env.dataDir ? join(env.dataDir, "cache") : join(root, "data", "cache");
  const lockPath = join(cacheDir, "paseo-service.lock");
  mkdirSync(cacheDir, { recursive: true });
  let lockFd: number | null = null;
  try {
    lockFd = openSync(lockPath, "wx");
  } catch {
    try {
      if (Date.now() - statSync(lockPath).mtimeMs > 10 * 60_000) {
        unlinkSync(lockPath);
        lockFd = openSync(lockPath, "wx");
      }
    } catch {
      // 其他 worker 的锁仍然有效，下面等待它完成。
    }
    if (lockFd !== null) {
      // 抢到陈旧锁后继续走当前 worker 的启动路径。
    } else {
    // 另一个 Paseo worker 正在启动；只等待它完成，不再重复拉起进程。
    const waitDeadline = Date.now() + 180_000;
    while (Date.now() < waitDeadline) {
      await new Promise((resolve) => setTimeout(resolve, 250));
      if (await httpGet(root, "/healthz")) return { up: true, started: false, port };
    }
    return { up: false, started: false, port, error: "另一个后台服务启动尝试未就绪，请稍后重试" };
    }
  }

  try {
    const child = spawn(
      "uv",
      ["run", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(port)],
      {
        cwd: root,
        env: { ...process.env, KB_BIND_HOST: "127.0.0.1", KB_PORT: String(port) },
        detached: true,
        stdio: "ignore",
      },
    );
    child.unref();
  } catch (e) {
    closeSync(lockFd);
    unlinkSync(lockPath);
    return { up: false, started: false, port, error: `无法启动后台服务：${String(e)}` };
  }

  const deadline = Date.now() + 180_000;
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 250));
    if (await httpGet(root, "/healthz")) {
      closeSync(lockFd);
      unlinkSync(lockPath);
      return { up: true, started: true, port };
    }
  }
  closeSync(lockFd);
  unlinkSync(lockPath);
  return { up: false, started: true, port, error: `后台服务未在 ${port} 端口就绪，请检查 uv/服务日志` };
}

/** Web 服务可达地址（面板内打开 PDF 原件 / 附件走系统浏览器用）。 */
export async function webBaseRpc({ repo }: RpcInput<typeof kbWebBase>) {
  const root = requireKbRepo(repo);
  return { base: webBase(root) };
}

// ---------------- 文件定位：磁盘路径 → 文件链接路径 ----------------

function kbDataDir(root: string): string {
  return readKbEnv(root).dataDir ?? join(root, "data");
}

function isFile(p: string): boolean {
  try {
    return statSync(p).isFile();
  } catch {
    return false;
  }
}

/** p 落在 base 目录内（不含 base 自身）时原样返回，否则 null。 */
function inside(base: string, p: string): string | null {
  return p.startsWith(base.endsWith(sep) ? base : base + sep) ? p : null;
}

/** 文件链接用的路径：在 KB 仓库根内用相对路径（短、跟着仓库走），否则用绝对路径。 */
function linkPath(root: string, abs: string): string {
  const posix = (p: string) => p.split(sep).join("/");
  const rel = relative(root, abs);
  return rel && !rel.startsWith("..") ? posix(rel) : posix(abs);
}

/** 论文雷达的图 / 来源原件在磁盘上的位置（见 shared 的 kbFilePath）。 */
export async function filePath(input: RpcInput<typeof kbFilePath>) {
  const root = requireKbRepo(input.repo);
  if (input.kind === "figure-dir") {
    const res = (await httpGet(root, `/api/digest/${encodeURIComponent(input.recId)}/figures`)) as {
      dir?: unknown;
    } | null;
    const dir = typeof res?.dir === "string" ? res.dir : "";
    return { path: dir && existsSync(dir) ? linkPath(root, dir) : null };
  }
  if (input.kind === "paper-pdf") {
    const res = (await httpGet(root, `/api/digest/${encodeURIComponent(input.recId)}/pdf`, PDF_TIMEOUT_MS)) as {
      path?: unknown;
    } | null;
    const abs = typeof res?.path === "string" ? res.path : "";
    return { path: abs && isFile(abs) ? linkPath(root, abs) : null };
  }
  const res = (await httpGet(root, `/api/sources/${encodeURIComponent(input.sourceId)}`)) as {
    files?: Array<{ raw_path?: unknown }>;
  } | null;
  // files 按 version 升序，最后一条是最新原件（同 app/notes/attachments.py 的 _latest_file）
  const rawPath = res?.files?.at(-1)?.raw_path;
  const dataDir = kbDataDir(root);
  const abs =
    typeof rawPath === "string" && rawPath && !isAbsolute(rawPath)
      ? inside(dataDir, resolve(dataDir, rawPath))
      : null;
  return { path: abs && isFile(abs) ? linkPath(root, abs) : null };
}

/** 本地文件路径入库：面板无文件选择器，用户给路径，server 端读文件 multipart 上传。 */
export async function ingestPath({ repo, path }: RpcInput<typeof kbIngestPath>) {
  const root = requireKbRepo(repo);
  const env = readKbEnv(root);
  if (!env.writable) {
    throw new Error("写操作已关闭：请在 KB 仓库 .env 设置 KB_MCP_WRITABLE=1");
  }
  const abs = isAbsolute(path) ? path : join(root, path);
  if (!existsSync(abs) || !statSync(abs).isFile()) throw new Error(`文件不存在：${abs}`);
  const size = statSync(abs).size;
  if (size > 100 * 1024 * 1024) throw new Error("文件过大（上限 100MB）");
  const buf = readFileSync(abs);
  const fd = new FormData();
  // 旧 TS lib 的 BlobPart 不含 ArrayBuffer 视图：按运行时（undici 接受 Buffer/Uint8Array）强转
  const blob = new Blob([new Uint8Array(buf) as unknown as Blob]);
  (fd.append as (key: string, value: Blob, filename?: string) => void)("file", blob, basename(abs));
  const base = `http://127.0.0.1:${env.port ?? 8000}`;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 300_000);
  let res: Response;
  try {
    res = await fetch(`${base}/api/sources/upload`, { method: "POST", body: fd, signal: ctrl.signal });
  } finally {
    clearTimeout(timer);
  }
  const data = (await res.json().catch(() => null)) as Record<string, unknown> | null;
  if (!res.ok) {
    throw new Error(
      data && typeof data.detail === "string" ? data.detail : `上传失败（HTTP ${res.status}）`,
    );
  }
  return (data ?? {}) as z.input<typeof kbIngestPath.output>;
}

/** 导出：server 端请求 /api/export/*，blob 落临时文件返回路径（面板无下载语义）。 */
export async function exportFile({ repo, what, scope }: RpcInput<typeof kbExportFile>) {
  const root = requireKbRepo(repo);
  const env = readKbEnv(root);
  const base = `http://127.0.0.1:${env.port ?? 8000}`;
  const isBib = what === "bib";
  const url =
    base + (isBib ? "/api/export/bib" : what === "notes" ? "/api/export/notes" : "/api/export/backup");
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 300_000);
  let res: Response;
  try {
    res = await fetch(url, {
      method: isBib ? "POST" : "GET",
      headers: isBib ? { "content-type": "application/json" } : undefined,
      body: isBib ? JSON.stringify(scope ?? {}) : undefined,
      signal: ctrl.signal,
    });
  } finally {
    clearTimeout(timer);
  }
  if (!res.ok) throw new Error(`导出失败（HTTP ${res.status}）`);
  const buf = Buffer.from(await res.arrayBuffer());
  const out = join(tmpdir(), `kb-export-${Date.now()}.${isBib ? "bib" : "zip"}`);
  writeFileSync(out, buf);
  return { file_path: out, size: buf.length };
}
