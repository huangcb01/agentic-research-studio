import type { PluginServerContext } from "@getpaseo/plugin/server";
import { findKbRepo, readKbEnv } from "./kb";

// 全部 KB MCP 工具：预批准（写权限本身由 KB 侧 token 门控，这里只免掉逐次询问）
const KB_TOOL_NAMES = [
  // 只读
  "kb_search",
  "kb_list_sources",
  "kb_read_note",
  "kb_read_segment",
  "kb_get_bibtex",
  "kb_list_categories",
  "kb_latest_digest",
  // 写
  "kb_create_note",
  "kb_write_note",
  "kb_update_section",
  "kb_set_category",
  "kb_create_category",
  "kb_merge_category",
  "kb_delete_note",
  "kb_delete_source",
  "kb_merge_source",
  "kb_edit_segment",
  "kb_compile_wiki",
  // 任务
  "kb_ingest_file",
  "kb_run_radar",
  "kb_run_lint",
  "kb_run_weekly",
  "kb_run_version_check",
  "kb_job_status",
];

/**
 * agent.create.before 钩子：工作区是 KB 仓库时注入 stdio MCP server。
 * （旧名 agent.create 的 server.before 已废弃，2027-04-30 后移除。）
 * - 写门控：仅当 KB .env 开启 KB_MCP_WRITABLE 且解析出 token 时，才向 MCP 子进程注入 KB_MCP_TOKEN；
 *   否则 MCP 以只读模式运行（与 .env 配置保持单一事实来源）。
 * - 稳健性：显式给 MCP 子进程 PYTHONPATH（仓库根）与 KB_DATA_DIR（.env 值，绝对化），
 *   即使 provider 未按预期设 cwd，模块导入与数据目录也正确。
 * 返回取消注册函数。
 */
export function registerHook(server: PluginServerContext): () => void {
  return server.addHook("agent.create.before", async ({ request }) => {
    const repo = findKbRepo(request.config.cwd);
    if (!repo) return;
    const { token, dataDir } = readKbEnv(repo);
    const env: Record<string, string> = { PYTHONPATH: repo };
    if (dataDir) env.KB_DATA_DIR = dataDir;
    if (token) env.KB_MCP_TOKEN = token;
    return {
      ...request,
      config: {
        ...request.config,
        mcpServers: {
          ...request.config.mcpServers,
          kb: {
            type: "stdio" as const,
            command: "uv",
            args: ["--directory", repo, "run", "python", "-m", "app.mcp"],
            env,
            alwaysLoad: true,
          },
        },
        // 与 mcpServers 一致：保留调用方已有的预批准，再追加 KB 工具
        toolPolicy: {
          ...request.config.toolPolicy,
          preapproved: [
            ...(request.config.toolPolicy?.preapproved ?? []),
            ...KB_TOOL_NAMES.map((tool) => ({ kind: "mcp" as const, server: "kb", tool })),
          ],
        },
      },
    };
  });
}
