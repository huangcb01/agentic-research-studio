import type { PluginServerContext } from "@getpaseo/plugin/server";
import { registerHook } from "./server/hook";
import {
  feedback,
  ingest,
  jobs,
  note,
  notes,
  qa,
  radar,
  search,
  snapshot,
} from "./server/kb";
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
} from "./shared/kb";

export default function contribute(server: PluginServerContext) {
  // ① KB 工作区的 agent 自动注入 stdio MCP（token 门控）+ 工具预批准
  registerHook(server);
  // ② 仪表盘数据（kbstat 快照）
  server.handle(kbSnapshot, snapshot);
  // ③ 附件源检索（笔记 / 来源）
  server.handle(kbSearch, search);
  // ④ UI 面板数据与动作（kbui：雷达 / 问答 / 入库 / 忽略 / 笔记）
  server.handle(kbRadar, radar);
  server.handle(kbQa, qa);
  server.handle(kbFeedback, feedback);
  server.handle(kbIngest, ingest);
  server.handle(kbNotes, notes);
  server.handle(kbNote, note);
  server.handle(kbJobs, jobs);
  return () => {};
}
