import { type ChildProcess, execFile, spawn } from "node:child_process";
import { existsSync } from "node:fs";
import { isAbsolute, join, resolve } from "node:path";
import type { RpcInput } from "@getpaseo/plugin";
import type { z } from "zod";
import { findKbRepo } from "./kb";
import {
  kbResearchBoardUrl,
  kbResearchDoctor,
  kbResearchInit,
  kbResearchList,
  kbResearchNotes,
  kbResearchStatus,
  type ResearchNoteOption,
  type ResearchProjectItem,
} from "../shared/research";

function requireKbRoot(repo: string): string {
  const root = findKbRepo(repo);
  if (!root) throw new Error("该工作区不在知识库仓库内（未找到 app/mcp.py）");
  return root;
}

function runResearchCli(
  root: string,
  args: string[],
  timeoutMs: number,
  allowExitOneJson = false,
): Promise<unknown> {
  return new Promise((resolvePromise, reject) => {
    execFile(
      "uv",
      ["--directory", root, "run", "kb-research", ...args],
      { cwd: root, timeout: timeoutMs, maxBuffer: 10 * 1024 * 1024 },
      (err, stdout, stderr) => {
        if (err) {
          if (allowExitOneJson && stdout.trim()) {
            try {
              resolvePromise(JSON.parse(stdout));
              return;
            } catch {
              // 退回下方报错逻辑
            }
          }
          const detail = (stderr || stdout || err.message).trim().slice(0, 500);
          reject(new Error(`kb-research ${args[0] ?? ""} 失败: ${detail}`));
          return;
        }
        try {
          resolvePromise(JSON.parse(stdout));
        } catch {
          reject(new Error(`kb-research ${args[0] ?? ""} 输出不是有效 JSON`));
        }
      },
    );
  });
}

export async function researchList({ repo }: RpcInput<typeof kbResearchList>) {
  const root = requireKbRoot(repo);
  const rows = (await runResearchCli(root, ["list", "--json"], 25_000)) as ResearchProjectItem[];
  return {
    repo_root: root,
    aris_repo: join(root, "third_party", "aris"),
    projects: Array.isArray(rows) ? rows : [],
  };
}

export async function researchInit({
  repo,
  slug,
  title,
  gitInit,
  fromNote,
}: RpcInput<typeof kbResearchInit>) {
  const root = requireKbRoot(repo);
  const args = ["init", slug.trim(), "--json"];
  if (title?.trim()) args.push("--title", title.trim());
  if (gitInit) args.push("--git-init");
  if (fromNote?.trim()) args.push("--from-note", fromNote.trim());
  return (await runResearchCli(root, args, 30_000)) as z.input<typeof kbResearchInit.output>;
}

export async function researchNotes({
  repo,
  query,
  limit,
}: RpcInput<typeof kbResearchNotes>) {
  const root = requireKbRoot(repo);
  const args = ["notes", "--json"];
  if (query?.trim()) args.push("--q", query.trim());
  if (typeof limit === "number" && Number.isFinite(limit) && limit > 0) {
    args.push("--limit", String(Math.floor(limit)));
  }
  const rows = (await runResearchCli(root, args, 20_000)) as ResearchNoteOption[];
  return { notes: Array.isArray(rows) ? rows : [] };
}

export async function researchStatus({
  repo,
  project,
  hours,
  includeUsage,
}: RpcInput<typeof kbResearchStatus>) {
  const root = requireKbRoot(repo);
  const args = ["status", project.trim(), "--json"];
  if (typeof hours === "number" && Number.isFinite(hours) && hours > 0) {
    args.push("--hours", String(hours));
  }
  if (includeUsage === false) {
    args.push("--no-usage");
  }
  return (await runResearchCli(root, args, 45_000)) as z.input<typeof kbResearchStatus.output>;
}

export async function researchDoctor({ repo, project }: RpcInput<typeof kbResearchDoctor>) {
  const root = requireKbRoot(repo);
  const args = ["doctor"];
  if (project?.trim()) args.push(project.trim());
  args.push("--json");
  return (await runResearchCli(root, args, 45_000, true)) as z.input<typeof kbResearchDoctor.output>;
}

// ---------------- 原生 SuperARIS 网页看板进程管理 ----------------

interface BoardServerEntry {
  proc: ChildProcess;
  url: string;
  port: number;
}

const boardServers = new Map<string, BoardServerEntry>();
const boardStarts = new Map<string, Promise<{ url: string; port: number }>>();

function resolveProjectPath(root: string, project: string): string {
  const trimmed = project.trim();
  if (!trimmed) throw new Error("课题路径不能为空");
  if (!trimmed.includes("/") && !trimmed.includes("\\") && trimmed !== "." && trimmed !== "..") {
    return resolve(root, "projects", trimmed);
  }
  return isAbsolute(trimmed) ? resolve(trimmed) : resolve(root, trimmed);
}

async function isBoardAlive(url: string): Promise<boolean> {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 1500);
  try {
    const apiUrl = new URL("/api/board", url).toString();
    const res = await fetch(apiUrl, { signal: ctrl.signal });
    return res.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

export async function researchBoardUrl({ repo, project }: RpcInput<typeof kbResearchBoardUrl>) {
  const root = requireKbRoot(repo);
  const projectDir = resolveProjectPath(root, project);
  if (!existsSync(projectDir)) {
    throw new Error(`课题目录不存在：${projectDir}`);
  }

  const existing = boardServers.get(projectDir);
  if (existing && !existing.proc.killed && existing.proc.exitCode === null) {
    if (await isBoardAlive(existing.url)) {
      return { url: existing.url, port: existing.port };
    }
    try {
      existing.proc.kill("SIGTERM");
    } catch {
      // 已退出
    }
    boardServers.delete(projectDir);
  }

  const pending = boardStarts.get(projectDir);
  if (pending) return pending;

  const startPromise = new Promise<{ url: string; port: number }>((resolvePromise, reject) => {
    const child = spawn(
      "uv",
      [
        "--directory",
        root,
        "run",
        "kb-research",
        "superaris",
        "board",
        projectDir,
        "--serve",
        "--port",
        "0",
        "--lang",
        "zh",
      ],
      {
        cwd: root,
        stdio: ["ignore", "pipe", "pipe"],
      },
    );

    let settled = false;
    let outBuf = "";
    let errBuf = "";
    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      try {
        child.kill("SIGTERM");
      } catch {
        // ignore
      }
      reject(new Error(`启动 SuperARIS 网页看板超时：${errBuf.trim().slice(0, 300)}`));
    }, 20_000);

    const finishError = (msg: string) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      reject(new Error(msg));
    };

    child.stdout?.setEncoding("utf8");
    child.stdout?.on("data", (chunk: string) => {
      outBuf += chunk;
      const m = outBuf.match(/SuperARIS board:\s*(http:\/\/127\.0\.0\.1:(\d+)\/[^\s]*)/);
      if (m && !settled) {
        settled = true;
        clearTimeout(timer);
        const url = m[1];
        const port = Number(m[2]);
        boardServers.set(projectDir, { proc: child, url, port });
        resolvePromise({ url, port });
      }
    });

    child.stderr?.setEncoding("utf8");
    child.stderr?.on("data", (chunk: string) => {
      errBuf += chunk;
    });

    child.on("error", (err) => {
      boardServers.delete(projectDir);
      finishError(`无法启动 SuperARIS 网页看板：${err.message}`);
    });

    child.on("exit", (code) => {
      boardServers.delete(projectDir);
      if (!settled) {
        const detail = (errBuf || outBuf).trim().slice(0, 300);
        finishError(`SuperARIS 网页看板提前退出（code=${code}）：${detail}`);
      }
    });
  }).finally(() => {
    boardStarts.delete(projectDir);
  });

  boardStarts.set(projectDir, startPromise);
  return startPromise;
}

export function cleanupBoardServers(): void {
  for (const [, entry] of boardServers) {
    try {
      entry.proc.kill("SIGTERM");
    } catch {
      // 忽略已退出进程
    }
  }
  boardServers.clear();
  boardStarts.clear();
}
