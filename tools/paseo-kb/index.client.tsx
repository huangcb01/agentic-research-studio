import type { PluginClientContext } from "@getpaseo/plugin/client";
import { KbNotesPanel } from "./client/kb-notes";
import { KbPanel } from "./client/kb-panel";
import { KbRadarPanel } from "./client/kb-radar";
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
  // 雷达：推荐 + TL;DR + 问答/入库/忽略 + 多轮追问
  const radar = client.addWorkspacePanel({
    id: "kb-radar",
    title: "KB 雷达",
    icon: "Radar",
    context: "workspace",
    Component: KbRadarPanel,
  });
  // 笔记：列表 + Markdown 预览 + Paseo 编辑器 / Web 编辑入口
  const notes = client.addWorkspacePanel({
    id: "kb-notes",
    title: "KB 笔记",
    icon: "StickyNote",
    context: "workspace",
    Component: KbNotesPanel,
  });
  // 附件源：composer 里可搜索并附加 KB 笔记 / 来源文本快照
  const attach = client.addAttachmentSource(kbAttach);
  return () => {
    panel();
    radar();
    notes();
    attach();
  };
}
