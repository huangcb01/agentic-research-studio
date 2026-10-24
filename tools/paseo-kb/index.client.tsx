import type { PluginClientContext } from "@getpaseo/plugin/client";
import { KbExplorerPanel } from "./client/kb-explorer";
import { kbAttach } from "./shared/kb";

export default function contribute(client: PluginClientContext) {
  // 知识库统一面板：只挂在右侧边栏（Explorer），内部切换 雷达/笔记/总览。
  // 不再占用「新建标签页」入口；已打开的旧 tab（kb-radar/kb-notes/kb-dashboard）
  // 重载后会显示 unavailable，关闭即可。
  const panel = client.addWorkspacePanel({
    id: "kb-panel",
    title: "知识库",
    icon: "BookOpen",
    locations: ["explorer"],
    Component: KbExplorerPanel,
  });
  // 附件源：composer 里可搜索并附加 KB 笔记 / 来源文本快照
  const attach = client.addAttachmentSource(kbAttach);
  return () => {
    panel();
    attach();
  };
}
