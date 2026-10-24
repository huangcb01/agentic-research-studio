import type { PluginClientContext } from "@getpaseo/plugin/client";
import { KbPanel } from "./client/kb-panel";
import { kbAttach } from "./shared/kb";

export default function contribute(client: PluginClientContext) {
  // 工作区仪表盘面板：知识库状态（服务/统计/雷达/任务/事件）
  const panel = client.addWorkspacePanel({
    id: "kb-dashboard",
    title: "知识库",
    icon: "BookOpen",
    context: "workspace",
    Component: KbPanel,
  });
  // 附件源：composer 里可搜索并附加 KB 笔记 / 来源文本快照
  const attach = client.addAttachmentSource(kbAttach);
  return () => {
    panel();
    attach();
  };
}
