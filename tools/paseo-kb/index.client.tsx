import type { PluginClientContext } from "@getpaseo/plugin/client";
import { KbExplorerPanel } from "./client/kb-explorer";
import { KbNotePanel } from "./client/kb-note-panel";
import { KbPdfPanel } from "./client/kb-pdf-panel";
import { KbResearchPanel } from "./client/kb-research";
import { requestNote } from "./client/kb-note-store";
import { kbAttach } from "./shared/kb";

export default function contribute(client: PluginClientContext) {
  // PDF 文件面板：Paseo 没有内置 PDF 面板，来源原件 / 笔记附件的 PDF 链接到文件标签页后由它渲染
  const pdfPanel = client.addFilePanel({
    id: "kb-pdf",
    title: "PDF",
    icon: "FileText",
    files: { extensions: ["pdf"] },
    Component: KbPdfPanel,
  });
  // 笔记标签页（当前工作区标签栏的一个 tab）：侧边栏点击笔记 →
  // requestNote 记录是哪篇（workspace 面板 openPanel 不能带参数）+ openPanel 打开/聚焦本标签。
  // 同一标签重复点不同笔记 = 重定位；首次点击 = 新建该标签。
  const notePanel = client.addWorkspacePanel({
    id: "kb-note",
    title: "知识库笔记",
    icon: "FileText",
    locations: ["workspace"],
    Component: KbNotePanel,
  });
  // 知识库统一面板：右侧边栏（Explorer）与「新建标签页」两个位置都可选，
  // 方便随时调整布局；内部切换 9 个 section。
  const panel = client.addWorkspacePanel({
    id: "kb-panel",
    title: "知识库",
    icon: "BookOpen",
    locations: ["workspace", "explorer"],
    Component: (props) => (
      <KbExplorerPanel
        {...props}
        onOpenNote={(noteId, title) => {
          requestNote(noteId, title);
          client.openPanel("kb-note", { workspaceId: props.workspaceId });
        }}
      />
    ),
  });
  // SuperARIS / ARIS 科研课题独立工作台面板：可在右侧边栏或主工作区标签页打开，
  // 在知识库根目录显示全部课题总览，在 projects/<slug>/ 独立课题工作区自动锁定当前课题。
  const researchPanel = client.addWorkspacePanel({
    id: "kb-research",
    title: "科研课题",
    icon: "FlaskConical",
    locations: ["workspace", "explorer"],
    Component: KbResearchPanel,
  });
  // 附件源：composer 里可搜索并附加 KB 笔记 / 来源文本快照
  const attach = client.addAttachmentSource(kbAttach);
  const researchCommand = client.addSlashCommand({
    name: "research",
    description: "发起知识库/课题深度文献调研（支持 KB 与课题双写联动）",
    argumentHint: "<研究问题>",
    context: "agent",
    async onSubmit({ args, agent, workspace, paseo, openPanel }) {
      const question = args.trim();
      if (!question) throw new Error("用法：/research <研究问题>");
      const dir = (workspace.directory || agent.cwd || "").replace(/\\/g, "/").replace(/\/+$/, "");
      const projMatch = dir.match(/^(.*)\/projects\/([^/]+)(?:\/.*)?$/);
      const repoRoot = projMatch ? projMatch[1] : "";
      const projectSlug = agent.labels?.superaris_project || (projMatch ? projMatch[2] : "");
      const skillPath = repoRoot
        ? `${repoRoot}/.agents/skills/ai-paper-research/SKILL.md`
        : ".agents/skills/ai-paper-research/SKILL.md";
      const lines = [
        `请读取并遵循 ${skillPath} 完成下面的 AI 论文研究问题。`,
        "研究过程中优先使用知识库 MCP 工具及其可复现检索/去重/引用校验脚本；不要调用已经移除的自研研究后端。",
      ];
      if (projectSlug) {
        lines.push(
          `当前处于科研课题独立工作区（课题：${projectSlug}），请按技能中的「课题模式」执行：先读取本课题 RESEARCH_BRIEF.md、research-wiki/ 与个人 KB；如需扩展源可叠加 ${repoRoot ? `${repoRoot}/third_party/aris/skills/research-lit/SKILL.md` : "third_party/aris/skills/research-lit/SKILL.md"}；调研完成后双写沉淀——既保存为个人 KB 研究笔记，又同步更新本课题 RESEARCH_BRIEF.md 与 research-wiki/query_pack.md，方便下游 ARIS 角色接棒。`,
        );
      }
      lines.push(`研究问题：${question}`);
      await paseo.agents.ref(agent.id).send(lines.join("\n"));
      openPanel(projectSlug ? "kb-research" : "kb-panel", { location: "explorer" });
    },
  });
  const superarisCommand = client.addSlashCommand({
    name: "superaris",
    description: "管理 SuperARIS / ARIS 科研课题并与知识库打通",
    argumentHint: "[指令，如：新建课题 xxx / 检查联通 / 查看进展 / 启动课题]",
    context: "agent",
    async onSubmit({ args, agent, workspace, paseo, openPanel }) {
      const request = args.trim();
      const dir = (workspace.directory || agent.cwd || "").replace(/\\/g, "/").replace(/\/+$/, "");
      const projMatch = dir.match(/^(.*)\/projects\/([^/]+)(?:\/.*)?$/);
      const skillPath = projMatch
        ? `${projMatch[1]}/.agents/skills/superaris-research/SKILL.md`
        : ".agents/skills/superaris-research/SKILL.md";
      const lines = [
        `请读取并遵循 ${skillPath} 处理下面的 SuperARIS / ARIS 课题请求。`,
        "优先代用户执行 uv run kb-research 相关命令，不要让用户手动敲命令；涉及启动工作台或上游子树同步前先展示计划并等待确认。",
        request
          ? `用户请求：${request}`
          : "用户未附加具体指令：请先列出当前 projects/ 下的课题并检查环境与 KB MCP 状态，然后简要说明可执行的操作。",
      ];
      await paseo.agents.ref(agent.id).send(lines.join("\n"));
      openPanel("kb-research", { location: "explorer" });
    },
  });
  return () => {
    pdfPanel();
    notePanel();
    panel();
    researchPanel();
    attach();
    researchCommand();
    superarisCommand();
  };
}
