/** 调研笔记自动右侧分屏（服务端）：
 *  监听 agent.turn.after，当非后台交互式 agent 在 KB 仓库（含 projects/<slug>/ 独立课题工作区）
 *  的本轮对话中通过 MCP 创建或写入了 type=research 的调研笔记时，向已订阅的 Paseo 客户端推送
 *  kb.research_note_ready 事件，由客户端仅在该工作区自动右侧分屏打开「知识库笔记」面板。 */
import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { join, relative } from "node:path";
import type { SubscriptionEvent } from "@getpaseo/plugin";
import type { PluginServerContext } from "@getpaseo/plugin/server";
import { kbResearchNoteReady } from "../shared/kb";
import { findKbRepo, readKbEnv } from "./kb";

type ResearchNoteReadyEvent = SubscriptionEvent<typeof kbResearchNoteReady>;

const NOTE_WRITE_TOOLS = new Set(["kb_create_note", "kb_write_note", "kb_update_section"]);
const API_TIMEOUT_MS = 2_500;
const DEDUP_TTL_MS = 5 * 60_000;

interface NoteWriteCandidate {
  noteId: string;
  hintType?: string;
  hintTitle?: string;
  hintRelPath?: string;
}

interface ToolCallItemLike {
  type: "tool_call";
  status?: string;
  name?: string;
  mcp?: { server?: string; tool?: string };
  detail?: { type?: string; input?: unknown; output?: unknown };
}

interface TimelineEntryLike {
  item: { type: string } & Partial<Omit<ToolCallItemLike, "type">>;
  turnId?: string;
}

/** 识别本工具调用是否属于 KB 笔记写工具（兼容不同 provider 的 MCP 命名格式）。 */
function matchKbNoteWriteTool(item: ToolCallItemLike): string | null {
  const mcpTool = item.mcp?.tool;
  if (mcpTool && NOTE_WRITE_TOOLS.has(mcpTool)) return mcpTool;
  const rawName = item.name || "";
  for (const tool of NOTE_WRITE_TOOLS) {
    if (
      rawName === tool ||
      rawName.endsWith(`.${tool}`) ||
      rawName.endsWith(`__${tool}`) ||
      rawName.endsWith(`:${tool}`)
    ) {
      return tool;
    }
  }
  return null;
}

/** 从 MCP 工具输出里解析 JSON 字典（兼容裸 JSON 字符串、对象或 {content:[{type:"text",text}]} 包装）。 */
function parseToolOutputObject(output: unknown): Record<string, unknown> | null {
  if (output == null) return null;
  if (typeof output === "string") {
    const trimmed = output.trim();
    if (!trimmed.startsWith("{")) return null;
    try {
      const parsed = JSON.parse(trimmed);
      return parsed && typeof parsed === "object" && !Array.isArray(parsed)
        ? (parsed as Record<string, unknown>)
        : null;
    } catch {
      return null;
    }
  }
  if (typeof output === "object" && !Array.isArray(output)) {
    const obj = output as Record<string, unknown>;
    if (Array.isArray(obj.content)) {
      for (const block of obj.content) {
        if (block && typeof block === "object" && "text" in block) {
          const inner = parseToolOutputObject((block as { text?: unknown }).text);
          if (inner) return inner;
        }
      }
    }
    return obj;
  }
  return null;
}

/** 从 Markdown frontmatter 提取简单键值（回退判别 type / title 用）。 */
function parseFrontmatterHints(markdown: unknown): { type?: string; title?: string } {
  if (typeof markdown !== "string" || !markdown.startsWith("---")) return {};
  const end = markdown.indexOf("\n---", 3);
  if (end <= 0 || end > 4000) return {};
  let type: string | undefined;
  let title: string | undefined;
  for (const line of markdown.slice(3, end).split("\n")) {
    const idx = line.indexOf(":");
    if (idx <= 0) continue;
    const key = line.slice(0, idx).trim();
    const val = line.slice(idx + 1).trim().replace(/^["']|["']$/g, "");
    if (key === "type" && val) type = val;
    if (key === "title" && val) title = val;
  }
  return { type, title };
}

/** 只保留属于当前结束回合的时间线条目；provider 未提供 turnId 时取最后一个 user_message 之后的条目。 */
export function selectTurnEntries(
  entries: readonly TimelineEntryLike[],
  turnId: string | null,
): TimelineEntryLike[] {
  if (turnId) {
    return entries.filter((entry) => entry.turnId === turnId);
  }
  let startIdx = 0;
  for (let i = entries.length - 1; i >= 0; i -= 1) {
    if (entries[i]?.item.type === "user_message") {
      startIdx = i;
      break;
    }
  }
  return entries.slice(startIdx);
}

/** 从本回合已完成的 KB 笔记写工具调用中提取候选 note_id（按最后写入优先去重）。 */
export function extractNoteWriteCandidates(entries: readonly TimelineEntryLike[]): NoteWriteCandidate[] {
  const byId = new Map<string, NoteWriteCandidate>();
  const order: string[] = [];

  for (const entry of entries) {
    const item = entry.item;
    if (item.type !== "tool_call" || item.status !== "completed") continue;
    const toolItem = item as ToolCallItemLike;
    if (!matchKbNoteWriteTool(toolItem)) continue;
    if (toolItem.detail?.type !== "unknown") continue;

    const inputObj =
      toolItem.detail.input && typeof toolItem.detail.input === "object" && !Array.isArray(toolItem.detail.input)
        ? (toolItem.detail.input as Record<string, unknown>)
        : null;
    const outputObj = parseToolOutputObject(toolItem.detail.output);
    if (outputObj && "error" in outputObj) continue;

    const noteIdRaw =
      (typeof outputObj?.note_id === "string" ? outputObj.note_id : "") ||
      (typeof inputObj?.note_id === "string" ? inputObj.note_id : "");
    const noteId = noteIdRaw.trim();
    if (!noteId) continue;

    const fm = parseFrontmatterHints(inputObj?.markdown);
    const hintType =
      (typeof outputObj?.note_type === "string" && outputObj.note_type.trim()) ||
      (typeof inputObj?.note_type === "string" && inputObj.note_type.trim()) ||
      fm.type;
    const hintTitle =
      (typeof outputObj?.title === "string" && outputObj.title.trim()) ||
      (typeof inputObj?.title === "string" && inputObj.title.trim()) ||
      fm.title;
    const hintRelPath =
      (typeof outputObj?.rel_path === "string" && outputObj.rel_path.trim()) ||
      (typeof outputObj?.path === "string" && outputObj.path.trim()) ||
      undefined;

    const prev = byId.get(noteId);
    byId.set(noteId, {
      noteId,
      hintType: hintType || prev?.hintType,
      hintTitle: hintTitle || prev?.hintTitle,
      hintRelPath: hintRelPath || prev?.hintRelPath,
    });
    const existingIdx = order.indexOf(noteId);
    if (existingIdx >= 0) order.splice(existingIdx, 1);
    order.push(noteId);
  }

  // 最近一次写入的笔记排在最前
  return order.reverse().map((id) => byId.get(id)!);
}

async function fetchNoteViaApi(
  repo: string,
  noteId: string,
): Promise<{ found: true; type: string; title: string; relPath?: string } | { found: false } | null> {
  const env = readKbEnv(repo);
  const base = `http://127.0.0.1:${env.port ?? 8000}`;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), API_TIMEOUT_MS);
  try {
    const res = await fetch(`${base}/api/notes/${encodeURIComponent(noteId)}`, { signal: ctrl.signal });
    if (res.status === 404) return { found: false };
    if (!res.ok) return null;
    const data = (await res.json()) as {
      md_path?: unknown;
      frontmatter?: Record<string, unknown>;
    };
    const fm = data.frontmatter ?? {};
    const type = String(fm.type ?? "").trim();
    const title = String(fm.title ?? "").trim();
    const mdPath = typeof data.md_path === "string" ? data.md_path : "";
    let relPath: string | undefined;
    if (mdPath) {
      const dataDir = env.dataDir ?? join(repo, "data");
      relPath = relative(repo, join(dataDir, mdPath)).replace(/\\/g, "/");
    }
    return { found: true, type, title, relPath };
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

function queryNoteViaSqlite(
  repo: string,
  noteId: string,
): Promise<{ found: true; type: string; title: string; relPath?: string } | { found: false } | null> {
  const env = readKbEnv(repo);
  const dataDir = env.dataDir ?? join(repo, "data");
  const dbPath = join(dataDir, "cache", "kb.db");
  if (!existsSync(dbPath)) return Promise.resolve(null);
  const py = [
    "import json, sqlite3, sys",
    "conn = sqlite3.connect(f'file:{sys.argv[1]}?mode=ro', uri=True)",
    "row = conn.execute('SELECT title, type, md_path FROM notes WHERE id=?', (sys.argv[2],)).fetchone()",
    "conn.close()",
    "print(json.dumps({'found': False} if row is None else {'found': True, 'title': row[0] or '', 'type': row[1] or '', 'md_path': row[2] or ''}, ensure_ascii=False))",
  ].join("\n");
  return new Promise((resolvePromise) => {
    execFile("python3", ["-c", py, dbPath, noteId], { timeout: 5_000 }, (err, stdout) => {
      if (err) {
        resolvePromise(null);
        return;
      }
      try {
        const parsed = JSON.parse(stdout) as {
          found?: boolean;
          title?: string;
          type?: string;
          md_path?: string;
        };
        if (!parsed.found) {
          resolvePromise({ found: false });
          return;
        }
        const relPath = parsed.md_path
          ? relative(repo, join(dataDir, parsed.md_path)).replace(/\\/g, "/")
          : undefined;
        resolvePromise({
          found: true,
          type: String(parsed.type ?? "").trim(),
          title: String(parsed.title ?? "").trim(),
          relPath,
        });
      } catch {
        resolvePromise(null);
      }
    });
  });
}

async function resolveResearchNote(
  repo: string,
  candidate: NoteWriteCandidate,
): Promise<{ noteId: string; title: string; relPath?: string } | null> {
  const apiRes = await fetchNoteViaApi(repo, candidate.noteId);
  if (apiRes) {
    if (!apiRes.found) return null;
    if (apiRes.type !== "research") return null;
    return {
      noteId: candidate.noteId,
      title: apiRes.title || candidate.hintTitle || candidate.noteId,
      relPath: apiRes.relPath || candidate.hintRelPath,
    };
  }
  const dbRes = await queryNoteViaSqlite(repo, candidate.noteId);
  if (dbRes) {
    if (!dbRes.found) return null;
    if (dbRes.type !== "research") return null;
    return {
      noteId: candidate.noteId,
      title: dbRes.title || candidate.hintTitle || candidate.noteId,
      relPath: dbRes.relPath || candidate.hintRelPath,
    };
  }
  // 极端回退（API 未起且无法读 sqlite）：仅凭明确标注的 research 线索放行
  if (candidate.hintType === "research") {
    return {
      noteId: candidate.noteId,
      title: candidate.hintTitle || candidate.noteId,
      relPath: candidate.hintRelPath,
    };
  }
  return null;
}

export function registerResearchNoteAutoOpen(server: PluginServerContext): () => void {
  const subscribers = new Set<(event: ResearchNoteReadyEvent) => void>();
  const recentEmits = new Map<string, number>();

  const pruneRecent = (now: number) => {
    for (const [key, ts] of recentEmits) {
      if (now - ts > DEDUP_TTL_MS) recentEmits.delete(key);
    }
  };

  server.handle(kbResearchNoteReady, (_input, { push, signal }) => {
    if (signal.aborted) return;
    let closed = false;
    const listener = (event: ResearchNoteReadyEvent) => {
      if (closed || signal.aborted) return;
      void push(event).catch((err) => {
        console.error("[paseo-ars] research_note_ready push failed:", err);
      });
    };
    subscribers.add(listener);
    const cleanup = () => {
      if (closed) return;
      closed = true;
      subscribers.delete(listener);
    };
    signal.addEventListener("abort", cleanup, { once: true });
    return cleanup;
  });

  const unregisterTurnHook = server.addHook("agent.turn.after", async ({ agent, turnId, outcome }, { paseo }) => {
    try {
      if (outcome.kind !== "completed") return;
      if (agent.background) return;
      if (!agent.workspaceId) return;
      const repo = findKbRepo(agent.cwd);
      if (!repo) return;

      const page = await paseo.agents.ref(agent.id).timeline.refetch({
        direction: "tail",
        limit: 1,
        wholeTurns: true,
      });
      const turnEntries = selectTurnEntries(page.entries ?? [], turnId);
      const candidates = extractNoteWriteCandidates(turnEntries);
      if (!candidates.length) return;

      for (const candidate of candidates) {
        const resolved = await resolveResearchNote(repo, candidate);
        if (!resolved) continue;

        const now = Date.now();
        pruneRecent(now);
        const dedupKey = `${agent.id}:${turnId ?? "latest"}:${resolved.noteId}`;
        if (recentEmits.has(dedupKey)) return;
        recentEmits.set(dedupKey, now);

        const event: ResearchNoteReadyEvent = {
          workspaceId: agent.workspaceId,
          agentId: agent.id,
          turnId,
          noteId: resolved.noteId,
          title: resolved.title,
          ...(resolved.relPath ? { relPath: resolved.relPath } : {}),
        };
        console.log(
          `[paseo-ars] auto-open research note ${event.noteId} (${event.title}) in workspace ${event.workspaceId} (subscribers=${subscribers.size})`,
        );
        for (const listener of [...subscribers]) {
          listener(event);
        }
        return;
      }
    } catch (err) {
      console.error("[paseo-ars] agent.turn.after auto-open check failed:", err);
    }
  });

  return () => {
    unregisterTurnHook();
    subscribers.clear();
    recentEmits.clear();
  };
}
