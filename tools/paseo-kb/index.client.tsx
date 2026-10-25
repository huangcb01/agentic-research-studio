import type { PluginClientContext } from "@getpaseo/plugin/client";
import { KbExplorerPanel } from "./client/kb-explorer";
import { KbNoteScreen } from "./client/kb-note-screen";
import { kbAttach } from "./shared/kb";

export default function contribute(client: PluginClientContext) {
  // 笔记详情屏幕（主界面全屏）：侧边栏点击笔记后经 Paseo 内置 Markdown 预览打开。
  // 屏标题取打开参数里的笔记标题；内容/操作由 KbNoteScreen 自己经 RPC + REST 加载。
  const noteScreen = client.addScreen({
    id: "kb-note",
    title: (params) => (params.title && params.title.trim() ? params.title : "知识库笔记"),
    Component: KbNoteScreen,
  });
  // 知识库统一面板：右侧边栏（Explorer）与「新建标签页」两个位置都可选，
  // 方便随时调整布局；内部切换 8 个 section。
  const panel = client.addWorkspacePanel({
    id: "kb-panel",
    title: "知识库",
    icon: "BookOpen",
    locations: ["workspace", "explorer"],
    Component: (props) => (
      <KbExplorerPanel
        {...props}
        onOpenNote={(noteId, title, repo) =>
          client.openScreen({
            screenId: "kb-note",
            params: {
              id: noteId,
              ...(title ? { title } : {}),
              ...(repo ? { repo } : {}),
            },
          })
        }
      />
    ),
  });
  // 附件源：composer 里可搜索并附加 KB 笔记 / 来源文本快照
  const attach = client.addAttachmentSource(kbAttach);
  return () => {
    noteScreen();
    panel();
    attach();
  };
}
