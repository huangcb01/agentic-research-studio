import type { PluginClientContext } from "@getpaseo/plugin/client";
import { KbExplorerPanel } from "./client/kb-explorer";
import { kbAttach } from "./shared/kb";

export default function contribute(client: PluginClientContext) {
  // 知识库统一面板：右侧边栏（Explorer）与「新建标签页」两个位置都可选，
  // 方便随时调整布局；内部切换 雷达/笔记/总览。
  const panel = client.addWorkspacePanel({
    id: "kb-panel",
    title: "知识库",
    icon: "BookOpen",
    locations: ["workspace", "explorer"],
    Component: KbExplorerPanel,
  });
  // 附件源：composer 里可搜索并附加 KB 笔记 / 来源文本快照
  const attach = client.addAttachmentSource(kbAttach);
  return () => {
    panel();
    attach();
  };
}
