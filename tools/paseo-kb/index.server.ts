import type { PluginServerContext } from "@getpaseo/plugin/server";
import { registerHook } from "./server/hook";
import { search, snapshot } from "./server/kb";
import { kbSearch, kbSnapshot } from "./shared/kb";

export default function contribute(server: PluginServerContext) {
  // ① KB 工作区的 agent 自动注入 stdio MCP（token 门控）+ 工具预批准
  registerHook(server);
  // ② 仪表盘数据（kbstat 快照）
  server.handle(kbSnapshot, snapshot);
  // ③ 附件源检索（笔记 / 来源）
  server.handle(kbSearch, search);
  return () => {};
}
