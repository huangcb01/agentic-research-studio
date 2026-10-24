import { execFile, execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { dirname, isAbsolute, join } from "node:path";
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
}

/** 读 KB 仓库 .env：写门控开关 / token / 数据目录（相对路径按仓库根解析）。 */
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
    return { writable, token: writable && token ? token : null, dataDir };
  } catch {
    return { writable: false, token: null, dataDir: null };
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

export async function snapshot({ repo }: RpcInput<typeof kbSnapshot>) {
  const root = findKbRepo(repo);
  if (!root) throw new Error("该工作区不是知识库（未找到 app/mcp.py）");
  return (await runKbstat(root, [])) as z.input<typeof kbSnapshot.output>;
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

/** Web 服务可达地址（Tailscale IP 优先，供附件 URL 点击跳转）。 */
function webBase(): string {
  if (cachedHost) return `http://${cachedHost}:8000`;
  try {
    const ip = execFileSync("tailscale", ["ip", "-4"], { timeout: 3_000 }).toString().trim();
    if (ip) {
      cachedHost = ip;
      return `http://${ip}:8000`;
    }
  } catch {
    // tailscale 不可用
  }
  cachedHost = "127.0.0.1";
  return `http://127.0.0.1:8000`;
}

export async function search({ query }: RpcInput<typeof kbSearch>, context: PluginHandlerContext) {
  const repo = await discoverRepo(context);
  if (!repo) return { items: [] };
  if (!query.trim()) return { items: [] };
  const base = webBase();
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
  return (await runKb(requireKbRepo(repo), ["radar", "--limit", "30"], 30_000)) as z.input<
    typeof kbRadar.output
  >;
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
  return (await runKb(requireKbRepo(repo), ["notes"], 30_000)) as z.input<typeof kbNotes.output>;
}

export async function note({ repo, noteId }: RpcInput<typeof kbNote>) {
  const root = requireKbRepo(repo);
  const res = (await runKb(root, ["note", noteId], 30_000)) as {
    note_id: string;
    title: string;
    relpath: string;
    md: string;
  };
  return { ...res, web_url: `${webBase()}/#/notes/${encodeURIComponent(noteId)}` };
}

export async function jobs({ repo }: RpcInput<typeof kbJobs>) {
  return (await runKb(requireKbRepo(repo), ["jobs"], 15_000)) as z.input<typeof kbJobs.output>;
}
