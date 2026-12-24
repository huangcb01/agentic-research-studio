/** SuperARIS / ARIS 科研课题工作台面板（独立 tab，locations: ["workspace", "explorer"]）。
 *
 *  两层能力：
 *  1. 科研课题可视化看板（课题总览/新建、待决策与异常置顶、ARIS 阶段流水线、任务与回报、交接/Wiki 文档直开、体检与用量、原生网页看板兜底）
 *  2. Paseo 原生多角色工作台（1 课题 = 1 独立 Paseo 本地工作区 projects/<slug>/；main / engineer / writer 三角色
 *     全部默认 Antigravity Gemini 4 Neon，实时同步 Paseo agent 状态并支持一键拉起与跳转会话）。
 */
import { useQuery } from "@tanstack/react-query";
import {
  openExternalUrl,
  useAgent,
  useAgents,
  usePaseo,
  useRpc,
  useTabState,
  useWorkspace,
  useWorkspaces,
  type AgentRef,
  type PluginPaseoApi,
  type PluginWorkspacePanelProps,
} from "@getpaseo/plugin/client";
import { TextInput, useToast } from "@getpaseo/plugin/client/ui";
import { useEffect, useMemo, useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { z } from "zod";
import {
  kbResearchBoardUrl,
  kbResearchDoctor,
  kbResearchInit,
  kbResearchList,
  kbResearchNotes,
  kbResearchStatus,
  type ResearchDoc,
  type ResearchNoteOption,
  type ResearchProjectItem,
} from "../shared/research";
import { FileLink, useFileLinkPress } from "./kb-file";
import { card, chipBtn, chipText, inputStyle, muted, sectionTitle, type Colors } from "./kb-ui";

// ---------------- 常量与角色定义 ----------------

const ROLE_PROVIDER = "antigravity/gemini-4-neon";
const ROLE_MODE_ID = "full-access";
const ROLE_THINKING = "high";

type RoleKey = "main" | "engineer" | "writer";

interface RoleSpec {
  key: RoleKey;
  title: string;
  badge: string;
  summary: string;
  skills: string[];
}

const ROLE_SPECS: readonly RoleSpec[] = [
  {
    key: "main",
    title: "主控 · main",
    badge: "统筹与拍板",
    summary: "负责立项调研、选题构思、核新评估、阶段门控与最终验收",
    skills: ["research-lit", "idea-creator", "novelty-check", "research-review", "research-wiki"],
  },
  {
    key: "engineer",
    title: "实验 · engineer",
    badge: "代码与实验",
    summary: "负责实现方法、跑通基线与消融、整理实验结果与图表数据",
    skills: ["experiment-plan", "run-experiment", "experiment-bridge", "ablation-planner", "analyze-results"],
  },
  {
    key: "writer",
    title: "写作 · writer",
    badge: "论文与引用",
    summary: "负责撰写论文正文、使用 KB 规范 BibTeX 核验引用与修订审稿回复",
    skills: ["paper-plan", "paper-write", "citation-audit", "paper-figure", "rebuttal"],
  },
];

const tabSchema = z.object({
  selectedProject: z.string().nullable().default(null),
  showOverview: z.boolean().default(false),
  stageFilter: z.string().default("all"),
  hours: z.number().default(24),
});

const tabInitial = {
  selectedProject: null as string | null,
  showOverview: false,
  stageFilter: "all",
  hours: 24,
};

// ---------------- 路径与格式化辅助 ----------------

function normPath(p?: string | null): string {
  if (!p) return "";
  return p.replace(/\\/g, "/").replace(/\/+$/, "");
}

function relativeLinkPath(absPath: string, wsDir: string | null): string {
  const normAbs = normPath(absPath);
  const normWs = normPath(wsDir);
  if (normWs && normAbs.startsWith(`${normWs}/`)) {
    return normAbs.slice(normWs.length + 1);
  }
  return normAbs;
}

function findContextProjectSlug(
  wsDir: string | null,
  projects: readonly ResearchProjectItem[],
  repoRoot: string | null,
): string | null {
  const cur = normPath(wsDir);
  if (!cur) return null;
  for (const p of projects) {
    const pPath = normPath(p.path);
    if (cur === pPath || cur.startsWith(`${pPath}/`)) {
      return p.name;
    }
  }
  const root = normPath(repoRoot);
  if (root && cur.startsWith(`${root}/projects/`)) {
    const rest = cur.slice(`${root}/projects/`.length);
    const slug = rest.split("/")[0];
    if (slug) return slug;
  }
  return null;
}

function formatShortTime(iso?: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso).slice(0, 16);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function formatNum(v: unknown): string {
  if (typeof v !== "number" || !Number.isFinite(v)) return "未知";
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`;
  if (v >= 1_000) return `${(v / 1_000).toFixed(1)}K`;
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
}

// ---------------- 角色提示词构造 ----------------

function buildRolePrompt(opts: {
  role: RoleSpec;
  projectName: string;
  projectTitle: string;
  projectPath: string;
  repoRoot: string;
  arisRepo: string;
  writable: boolean;
  extraNote?: string;
}): string {
  const { role, projectName, projectTitle, projectPath, repoRoot, arisRepo, writable, extraNote } = opts;
  const skillPaths = role.skills.map((s) => `- \`${arisRepo}/skills/${s}/SKILL.md\``).join("\n");
  const kbResearchSkill = `${repoRoot}/.agents/skills/ai-paper-research/SKILL.md`;
  const kbResearchScripts = `${repoRoot}/.agents/skills/ai-paper-research/scripts`;
  const lines = [
    `你是科研课题「${projectTitle}」（目录：\`${projectName}\`）的 **${role.title}**（${role.badge}）。`,
    "",
    "## 工作环境与协作规则",
    `- 当前工作区目录：\`${projectPath}\`（本课题独立工作区）`,
    `- 个人知识库 MCP（\`kb\`）已自动注入，当前权限：${writable ? "读写模式" : "只读模式"}。开始调研、入库、引用或沉淀结论前请先阅读 \`KB_INTEGRATION.md\`。`,
    "- **统一文献调研内核**：执行文献调研时优先遵循 `" + kbResearchSkill + "`（复用 `" + kbResearchScripts + "` 下的 arXiv/OpenAlex/Semantic Scholar 检索、去重与引用校验脚本，按需叠加 ARIS `research-lit` 的扩展源）。",
    "- **知识库与课题双写沉淀**：调研优先查 KB（`kb_search` / `kb_read_note` / `kb_read_segment`），高价值新论文调用 `kb_ingest_file` 入库，写作优先调用 `kb_get_bibtex` 核验引用；重要文献综述既通过 `kb_create_note(note_type=\"research\")` 沉淀回个人 KB，也同步更新本课题 `RESEARCH_BRIEF.md` 与 `research-wiki/query_pack.md`。",
    "- 与团队其他角色通过项目内文档保持同步：`RESEARCH_BRIEF.md`、`HANDOFF.md`、`NEXT_SESSION.md`、`research-wiki/`。",
    "",
    "## 本角色常用本地 ARIS 技能（按需读取对应 SKILL.md 执行）",
    skillPaths,
  ];
  if (extraNote) {
    lines.push("", "## 当前优先关注事项", extraNote);
  }
  lines.push(
    "",
    "请先静默检查当前目录已有的项目文档（如 `RESEARCH_BRIEF.md`、`HANDOFF.md`、`NEXT_SESSION.md`、`KB_INTEGRATION.md` 与 `research-wiki/`），用 2-3 句话汇报你的角色就绪状态和当前课题进展，然后等待指令（不要在未获指示前修改代码或启动重实验）。",
  );
  return lines.join("\n");
}

// ---------------- 独立课题工作区管理 ----------------

async function ensureProjectWorkspace(input: {
  paseo: PluginPaseoApi;
  project: { name: string; title: string; path: string; has_git: boolean };
  repoRoot: string | null;
  currentWsId: string;
  currentWsDir: string | null;
  currentProjectId: string | null;
}): Promise<{ workspaceId: string; created: boolean }> {
  const { paseo, project, repoRoot, currentWsId, currentWsDir, currentProjectId } = input;
  const targetDir = normPath(project.path);
  if (currentWsDir && normPath(currentWsDir) === targetDir) {
    return { workspaceId: currentWsId, created: false };
  }
  const listed = await paseo.workspaces.list();
  const entries = listed.entries ?? [];
  let kbProjectId: string | undefined;
  const normRoot = normPath(repoRoot);
  for (const entry of entries) {
    if (entry.archivingAt) continue;
    const rawDir =
      entry.workspaceDirectory ??
      (entry as unknown as { directory?: string }).directory ??
      entry.projectRootPath;
    const dir = normPath(rawDir);
    if (dir === targetDir) {
      return { workspaceId: entry.id, created: false };
    }
    if (!kbProjectId && normRoot && (dir === normRoot || normPath(entry.projectRootPath) === normRoot)) {
      kbProjectId = entry.projectId ?? undefined;
    }
  }
  if (!kbProjectId && normRoot && normPath(currentWsDir) === normRoot && currentProjectId) {
    kbProjectId = currentProjectId;
  }
  const created = await paseo.workspaces.create({
    source: {
      kind: "directory",
      path: project.path,
      ...(!project.has_git && kbProjectId ? { projectId: kbProjectId } : {}),
    },
    title: `课题 · ${project.title || project.name}`,
    metadata: { superaris_project: project.name },
  });
  return { workspaceId: created.id, created: true };
}

// ---------------- 实时状态徽章与子组件 ----------------

function Pill({
  label,
  bg,
  fg,
}: {
  label: string;
  bg: string;
  fg: string;
}) {
  return (
    <View
      style={{
        backgroundColor: bg,
        borderRadius: 999,
        paddingHorizontal: 7,
        paddingVertical: 2,
      }}
    >
      <Text style={{ color: fg, fontSize: 11, fontWeight: "600" }}>{label}</Text>
    </View>
  );
}

function agentStatusDisplay(
  c: Colors,
  status: string,
  requiresAttention: boolean,
  attentionReason: string | null,
): { label: string; bg: string; fg: string } {
  if (attentionReason === "permission") {
    return { label: "待审批", bg: c.statusWarning, fg: c.surface0 };
  }
  if (status === "error" || attentionReason === "error") {
    return { label: "出错", bg: c.statusDanger, fg: c.accentForeground };
  }
  if (status === "running") {
    return { label: "运行中", bg: c.accent, fg: c.accentForeground };
  }
  if (status === "initializing") {
    return { label: "启动中", bg: c.surface2, fg: c.foreground };
  }
  if (requiresAttention) {
    return { label: "有新回复", bg: c.statusSuccess, fg: c.surface0 };
  }
  return { label: "空闲就绪", bg: c.surface2, fg: c.statusSuccess };
}

function LiveRoleStatusPill({ agentRef, c }: { agentRef: AgentRef; c: Colors }) {
  const agent = useAgent(agentRef, (a) => ({
    status: a.status,
    requiresAttention: a.requiresAttention,
    attentionReason: a.attentionReason,
  }));
  if (!agent) return <Pill label="未启动" bg={c.surface2} fg={c.foregroundMuted} />;
  const st = agentStatusDisplay(c, agent.status, agent.requiresAttention, agent.attentionReason);
  return <Pill label={st.label} bg={st.bg} fg={st.fg} />;
}

interface BoardRole {
  id: string;
  harness?: string | null;
  requested_model?: string | null;
  recorded_status?: string | null;
  task?: string | null;
  delivery?: string | null;
  pending_unknown?: boolean;
}

function RoleCard({
  spec,
  projectSlug,
  boardRole,
  busy,
  c,
  onOpenAgent,
  onLaunchRole,
}: {
  spec: RoleSpec;
  projectSlug: string;
  boardRole?: BoardRole;
  busy: boolean;
  c: Colors;
  onOpenAgent(agentId: string): void;
  onLaunchRole(spec: RoleSpec): void;
}) {
  const agentRefs = useAgents({
    where: (a) =>
      !a.background &&
      a.status !== "closed" &&
      a.labels.superaris_project === projectSlug &&
      a.labels.superaris_role === spec.key,
    orderBy: ["updatedAt", "desc"],
  });
  const liveRef = agentRefs[0] ?? null;

  return (
    <View style={card(c)}>
      <View style={{ flexDirection: "row", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
        <Text style={{ color: c.foreground, fontSize: 14, fontWeight: "700" }}>{spec.title}</Text>
        <Pill label={spec.badge} bg={c.surface2} fg={c.foregroundMuted} />
        {liveRef ? (
          <LiveRoleStatusPill agentRef={liveRef} c={c} />
        ) : (
          <Pill label="未启动" bg={c.surface2} fg={c.foregroundMuted} />
        )}
        {boardRole?.pending_unknown && (
          <Pill label="投递待核" bg={c.statusDanger} fg={c.accentForeground} />
        )}
        <View style={{ marginLeft: "auto" }}>
          {liveRef ? (
            <Pressable
              accessibilityRole="button"
              onPress={() => onOpenAgent(liveRef.id)}
              style={chipBtn(c, true)}
            >
              <Text style={chipText(c, true)}>打开会话 ↗</Text>
            </Pressable>
          ) : (
            <Pressable
              accessibilityRole="button"
              disabled={busy}
              onPress={() => onLaunchRole(spec)}
              style={chipBtn(c, false, busy)}
            >
              <Text style={chipText(c, false)}>{busy ? "启动中…" : "启动角色"}</Text>
            </Pressable>
          )}
        </View>
      </View>
      <Text style={{ ...muted(c, 12), marginTop: 4 }}>{spec.summary}</Text>
      {!!boardRole?.task && (
        <Text style={{ color: c.foreground, fontSize: 12, marginTop: 4 }} numberOfLines={2}>
          SuperARIS 记录任务：{boardRole.task}
        </Text>
      )}
      <Text style={{ ...muted(c, 11), marginTop: 4 }}>
        模型：Gemini 4 Neon (high) · 技能：{spec.skills.slice(0, 3).join(" / ")}
      </Text>
    </View>
  );
}

// ---------------- 课题总览卡片 ----------------

function ProjectOverviewCard({
  project,
  isCurrentWorkspace,
  openingWs,
  c,
  onSelect,
  onOpenWorkspace,
}: {
  project: ResearchProjectItem;
  isCurrentWorkspace: boolean;
  openingWs: boolean;
  c: Colors;
  onSelect(): void;
  onOpenWorkspace(): void;
}) {
  const wsRefs = useWorkspaces({
    where: (w) => !w.archivingAt && normPath(w.directory) === normPath(project.path),
  });
  const liveAgents = useAgents({
    where: (a) =>
      !a.background &&
      a.status !== "closed" &&
      (a.labels.superaris_project === project.name ||
        normPath(a.cwd) === normPath(project.path)),
  });
  const hasWorkspace = wsRefs.length > 0;

  return (
    <View style={card(c)}>
      <View style={{ flexDirection: "row", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
        <Pressable accessibilityRole="button" onPress={onSelect} style={{ flex: 1 }}>
          <Text style={{ color: c.foreground, fontSize: 15, fontWeight: "700" }}>
            {project.title || project.name}
          </Text>
          {project.title && project.title !== project.name && (
            <Text style={muted(c, 12)}>{project.name}</Text>
          )}
        </Pressable>
        {isCurrentWorkspace && <Pill label="当前工作区" bg={c.accent} fg={c.accentForeground} />}
        {project.attention_count > 0 && (
          <Pill label={`待处理 ${project.attention_count}`} bg={c.statusWarning} fg={c.surface0} />
        )}
      </View>

      <View style={{ flexDirection: "row", gap: 5, flexWrap: "wrap", marginTop: 6 }}>
        <Pill
          label={project.kb_mcp_ready ? "KB MCP 就绪" : "未接 KB MCP"}
          bg={c.surface2}
          fg={project.kb_mcp_ready ? c.statusSuccess : c.statusWarning}
        />
        <Pill
          label={hasWorkspace ? "已有独立工作区" : "未建工作区"}
          bg={c.surface2}
          fg={hasWorkspace ? c.foreground : c.foregroundMuted}
        />
        {liveAgents.length > 0 && (
          <Pill label={`在线角色 ${liveAgents.length}`} bg={c.surface2} fg={c.accent} />
        )}
        {project.has_git && <Pill label="独立 Git" bg={c.surface2} fg={c.foregroundMuted} />}
        {project.has_research_wiki && <Pill label="Wiki" bg={c.surface2} fg={c.foregroundMuted} />}
        {project.superaris_bound && <Pill label="SuperARIS" bg={c.surface2} fg={c.foregroundMuted} />}
      </View>

      <Text style={{ ...muted(c, 12), marginTop: 6 }}>
        活跃任务 {project.active_tasks} · 近 24h 回报 {project.recent_reports} · 流水线{" "}
        {project.runs_count} · 交接文档 {project.memory_files}
      </Text>

      <View style={{ flexDirection: "row", gap: 6, marginTop: 8, flexWrap: "wrap" }}>
        <Pressable accessibilityRole="button" onPress={onSelect} style={chipBtn(c, true)}>
          <Text style={chipText(c, true)}>查看看板</Text>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          disabled={openingWs}
          onPress={onOpenWorkspace}
          style={chipBtn(c, false, openingWs)}
        >
          <Text style={chipText(c, false)}>
            {openingWs ? "打开中…" : hasWorkspace ? "进入工作区 ↗" : "创建并进入工作区 ↗"}
          </Text>
        </Pressable>
      </View>
    </View>
  );
}

// ---------------- 详情页子区块类型 ----------------

interface BriefAction {
  id: string;
  kind: "unknown" | "question" | "blocked" | "check" | "waiting" | string;
  owner?: string | null;
  worker?: string | null;
  stage?: string | null;
  outcome?: string | null;
  message?: string | null;
  next?: string | null;
  record?: string | null;
  at?: string | null;
}

interface BriefRecent {
  id: string;
  from?: string | null;
  outcome?: string | null;
  message?: string | null;
  question?: string | null;
  time?: string | null;
}

interface BoardRun {
  id: string;
  path: string;
  updated?: string | null;
  phases?: Array<{ phase: string; status: string }>;
  resume?: { phase: string; status: string } | null;
  blocked_gates?: string[];
}

interface BoardTask {
  id: string;
  stage?: string | null;
  owner_role?: string | null;
  worker_role?: string | null;
  active?: boolean;
  wait_for?: string | null;
  next_authorized?: string | null;
  record?: string | null;
  delivery?: string | null;
  pending_unknown?: boolean;
  reports?: Array<{
    question?: string | null;
    outcome?: string | null;
    message?: string | null;
    time?: string | null;
    path?: string | null;
  }>;
}

interface OfflineFinding {
  code?: string;
  status?: string;
  message?: { zh?: string; en?: string };
  advice?: { zh?: string; en?: string };
}

const ACTION_KIND_LABEL: Record<string, string> = {
  unknown: "投递待核",
  question: "待决策",
  blocked: "受阻",
  check: "待核验",
  waiting: "等待中",
};

const PHASE_LABEL: Record<string, string> = {
  accepted: "已验收",
  done: "待验收",
  running: "进行中",
  pending: "待开始",
  failed: "失败",
  skipped: "已跳过",
  provisional: "临时评审",
};

const DOC_CATEGORY_LABEL: Record<string, string> = {
  handoff: "交接",
  kb: "KB 指南",
  instructions: "角色指引",
  wiki: "研究 Wiki",
};

// ---------------- 主面板组件 ----------------

export function KbResearchPanel({
  theme,
  layout,
  navigation,
  workspaceId,
  tab,
}: PluginWorkspacePanelProps) {
  const c = theme.colors;
  const pad = layout.compact ? 10 : 12;
  const toast = useToast();
  const paseo = usePaseo();
  const fileLink = useFileLinkPress();

  const ws = useWorkspace(workspaceId);
  const wsDirectory = ws?.directory || ws?.projectRootPath || null;
  const wsProjectId = ws?.projectId ?? null;
  const repo = wsDirectory;

  const listRpc = useRpc(kbResearchList);
  const initRpc = useRpc(kbResearchInit);
  const notesRpc = useRpc(kbResearchNotes);
  const statusRpc = useRpc(kbResearchStatus);
  const doctorRpc = useRpc(kbResearchDoctor);
  const boardUrlRpc = useRpc(kbResearchBoardUrl);

  const [state, setState] = useTabState(tab, tabSchema, tabInitial);

  // 课题列表查询
  const listQ = useQuery({
    queryKey: ["kb-research-list", repo],
    queryFn: () => listRpc({ repo: repo as string }),
    enabled: !!repo,
    refetchInterval: 30_000,
    staleTime: 10_000,
  });

  const projects = listQ.data?.projects ?? [];
  const repoRoot = listQ.data?.repo_root ?? null;
  const arisRepo = listQ.data?.aris_repo ?? (repoRoot ? `${repoRoot}/third_party/aris` : "");

  // 自动识别当前工作区是否处于某个课题子目录 projects/<slug>/
  const contextSlug = useMemo(
    () => findContextProjectSlug(wsDirectory, projects, repoRoot),
    [wsDirectory, projects, repoRoot],
  );

  // 当前展示的课题（null = 全部课题总览）
  const activeSlug = state.showOverview ? null : (state.selectedProject ?? contextSlug);

  // 单个课题聚合状态查询
  const statusQ = useQuery({
    queryKey: ["kb-research-status", repo, activeSlug, state.hours],
    queryFn: () =>
      statusRpc({
        repo: repo as string,
        project: activeSlug as string,
        hours: state.hours,
        includeUsage: true,
      }),
    enabled: !!repo && !!activeSlug,
    refetchInterval: 15_000,
    staleTime: 5_000,
  });

  // 局部 UI 状态
  const [createOpen, setCreateOpen] = useState(false);
  const [newSlug, setNewSlug] = useState("");
  const [newTitle, setNewTitle] = useState("");
  const [newGitInit, setNewGitInit] = useState(false);
  const [openAfterCreate, setOpenAfterCreate] = useState(true);
  const [noteFilter, setNoteFilter] = useState("");
  const [selectedSeedNote, setSelectedSeedNote] = useState<ResearchNoteOption | null>(null);
  const [creating, setCreating] = useState(false);

  // 新建课题面板展开时，按需加载可关联立项的 KB 笔记（研究笔记置顶）
  const kbNotesQ = useQuery({
    queryKey: ["kb-research-notes", repo, noteFilter.trim()],
    queryFn: () => notesRpc({ repo: repo as string, query: noteFilter.trim() || undefined, limit: 40 }),
    enabled: !!repo && createOpen,
    staleTime: 30_000,
  });
  const seedNoteOptions = kbNotesQ.data?.notes ?? [];

  const [openingWsSlug, setOpeningWsSlug] = useState<string | null>(null);
  const [launchingRole, setLaunchingRole] = useState<string | null>(null);
  const [launchingTeam, setLaunchingTeam] = useState(false);
  const [openingBoard, setOpeningBoard] = useState(false);

  const [doctorBusy, setDoctorBusy] = useState(false);
  const [doctorResult, setDoctorResult] = useState<{
    scope: string;
    ok: boolean;
    checks: Array<{ name: string; ok: boolean; detail: string }>;
  } | null>(null);

  const [expandedTaskIds, setExpandedTaskIds] = useState<Record<string, boolean>>({});
  const [showDiag, setShowDiag] = useState(false);
  const [showUsage, setShowUsage] = useState(false);

  // 当前详情课题已存在的实时 main agent（用于“去主控拍板 ↗”）
  const mainAgentRefs = useAgents({
    where: (a) =>
      !a.background &&
      a.status !== "closed" &&
      !!activeSlug &&
      a.labels.superaris_project === activeSlug &&
      a.labels.superaris_role === "main",
    orderBy: ["updatedAt", "desc"],
  });

  // 切换课题时清理上一次的课题级体检结果
  useEffect(() => {
    setDoctorResult((cur) => (cur && cur.scope !== (activeSlug ?? "__global__") ? null : cur));
  }, [activeSlug]);

  // ---------------- 动作函数 ----------------

  function selectProject(slug: string) {
    setState({ ...state, selectedProject: slug, showOverview: false, stageFilter: "all" });
  }

  function backToOverview() {
    setState({ ...state, showOverview: true });
  }

  async function handleOpenProjectWorkspace(project: {
    name: string;
    title: string;
    path: string;
    has_git: boolean;
  }) {
    if (openingWsSlug) return;
    setOpeningWsSlug(project.name);
    try {
      const { workspaceId: targetWsId, created } = await ensureProjectWorkspace({
        paseo,
        project,
        repoRoot,
        currentWsId: workspaceId,
        currentWsDir: wsDirectory,
        currentProjectId: wsProjectId,
      });
      navigation?.openWorkspace?.({ workspaceId: targetWsId });
      toast.show(created ? `已创建课题工作区：${project.title || project.name}` : "已切换到课题工作区", {
        variant: "success",
      });
    } catch (e) {
      toast.error(`打开课题工作区失败：${(e as Error).message}`);
    } finally {
      setOpeningWsSlug(null);
    }
  }

  async function handleCreateProject() {
    if (!repo || creating) return;
    const slug = newSlug.trim();
    if (!slug) {
      toast.error("请输入课题目录名（仅字母、数字、点、下划线、连字符）");
      return;
    }
    setCreating(true);
    try {
      const res = await initRpc({
        repo,
        slug,
        title: newTitle.trim() || undefined,
        gitInit: newGitInit,
        fromNote: selectedSeedNote?.id,
      });
      setNewSlug("");
      setNewTitle("");
      setNoteFilter("");
      setSelectedSeedNote(null);
      setCreateOpen(false);
      await listQ.refetch();
      selectProject(res.name);
      if (openAfterCreate) {
        const { workspaceId: targetWsId } = await ensureProjectWorkspace({
          paseo,
          project: {
            name: res.name,
            title: res.title,
            path: res.project,
            has_git: res.has_git,
          },
          repoRoot,
          currentWsId: workspaceId,
          currentWsDir: wsDirectory,
          currentProjectId: wsProjectId,
        });
        navigation?.openWorkspace?.({ workspaceId: targetWsId });
      }
      toast.show(
        res.seed_note_id
          ? `课题「${res.title}」已创建，并已将 KB 笔记导入 RESEARCH_BRIEF.md`
          : `课题「${res.title}」已创建并完成 KB MCP 配置`,
        { variant: "success" },
      );
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setCreating(false);
    }
  }

  async function handleRunDoctor(projectSlug?: string) {
    if (!repo || doctorBusy) return;
    setDoctorBusy(true);
    try {
      const res = await doctorRpc({ repo, project: projectSlug });
      setDoctorResult({
        scope: projectSlug ?? "__global__",
        ok: res.ok,
        checks: res.checks,
      });
      setShowDiag(true);
      toast.show(res.ok ? "体检全部通过" : "体检发现未通过项，请展开查看", {
        variant: res.ok ? "success" : "error",
      });
    } catch (e) {
      toast.error(`体检失败：${(e as Error).message}`);
    } finally {
      setDoctorBusy(false);
    }
  }

  async function launchSingleRole(spec: RoleSpec, extraNote?: string) {
    const st = statusQ.data;
    if (!st || launchingRole) return;
    setLaunchingRole(spec.key);
    try {
      const { workspaceId: targetWsId } = await ensureProjectWorkspace({
        paseo,
        project: {
          name: st.name,
          title: st.title,
          path: st.project,
          has_git: st.kb_status.has_git,
        },
        repoRoot: st.repo_root,
        currentWsId: workspaceId,
        currentWsDir: wsDirectory,
        currentProjectId: wsProjectId,
      });
      const prompt = buildRolePrompt({
        role: spec,
        projectName: st.name,
        projectTitle: st.title,
        projectPath: st.project,
        repoRoot: st.repo_root,
        arisRepo: st.aris_repo || arisRepo,
        writable: st.kb_status.writable,
        extraNote,
      });
      const handle = await paseo.workspaces.ref(targetWsId).agents.create({
        config: {
          provider: ROLE_PROVIDER,
          modeId: ROLE_MODE_ID,
          thinkingOptionId: ROLE_THINKING,
        },
        title: `${st.title || st.name} · ${spec.title}`,
        labels: {
          superaris_project: st.name,
          superaris_role: spec.key,
        },
        prompt,
      });
      navigation?.openAgent?.({ agentId: handle.id });
      toast.show(`已在课题工作区启动 ${spec.title}`, { variant: "success" });
    } catch (e) {
      toast.error(`启动 ${spec.title} 失败：${(e as Error).message}`);
    } finally {
      setLaunchingRole(null);
    }
  }

  async function handleLaunchTeam() {
    const st = statusQ.data;
    if (!st || launchingTeam) return;
    setLaunchingTeam(true);
    try {
      const { workspaceId: targetWsId } = await ensureProjectWorkspace({
        paseo,
        project: {
          name: st.name,
          title: st.title,
          path: st.project,
          has_git: st.kb_status.has_git,
        },
        repoRoot: st.repo_root,
        currentWsId: workspaceId,
        currentWsDir: wsDirectory,
        currentProjectId: wsProjectId,
      });

      // 查询当前已有在线角色，避免重复创建
      const existingMap = new Map<string, string>();
      try {
        const listed = await paseo.agents.list();
        for (const entry of listed.entries ?? []) {
          const a = entry.agent;
          if (
            a.status !== "closed" &&
            !a.background &&
            a.labels?.superaris_project === st.name &&
            a.labels?.superaris_role
          ) {
            existingMap.set(a.labels.superaris_role, a.id);
          }
        }
      } catch {
        // 列表查询失败则仅按当前需要创建
      }

      let createdCount = 0;
      let mainId = existingMap.get("main") ?? null;
      for (const spec of ROLE_SPECS) {
        if (existingMap.has(spec.key)) continue;
        const prompt = buildRolePrompt({
          role: spec,
          projectName: st.name,
          projectTitle: st.title,
          projectPath: st.project,
          repoRoot: st.repo_root,
          arisRepo: st.aris_repo || arisRepo,
          writable: st.kb_status.writable,
        });
        const handle = await paseo.workspaces.ref(targetWsId).agents.create({
          config: {
            provider: ROLE_PROVIDER,
            modeId: ROLE_MODE_ID,
            thinkingOptionId: ROLE_THINKING,
          },
          title: `${st.title || st.name} · ${spec.title}`,
          labels: {
            superaris_project: st.name,
            superaris_role: spec.key,
          },
          prompt,
        });
        createdCount += 1;
        if (spec.key === "main") mainId = handle.id;
      }

      if (mainId) {
        navigation?.openAgent?.({ agentId: mainId });
      } else {
        navigation?.openWorkspace?.({ workspaceId: targetWsId });
      }
      toast.show(
        createdCount > 0
          ? `已启动 ${createdCount} 个新角色并切换到主控会话`
          : "三角色已全部在线，已切换到主控会话",
        { variant: "success" },
      );
    } catch (e) {
      toast.error(`启动团队失败：${(e as Error).message}`);
    } finally {
      setLaunchingTeam(false);
    }
  }

  async function handleGoToMainDecision(actionNote?: string) {
    const existingMain = mainAgentRefs[0];
    if (existingMain) {
      navigation?.openAgent?.({ agentId: existingMain.id });
      return;
    }
    await launchSingleRole(ROLE_SPECS[0], actionNote);
  }

  async function handleOpenNativeBoard() {
    const st = statusQ.data;
    if (!repo || !st || openingBoard) return;
    setOpeningBoard(true);
    try {
      const { url } = await boardUrlRpc({ repo, project: st.project });
      if (navigation?.openBrowser) {
        try {
          navigation.openBrowser({ url, workspaceId });
          return;
        } catch {
          // 回退系统浏览器
        }
      }
      await openExternalUrl(url);
    } catch (e) {
      toast.error(`打开原生看板失败：${(e as Error).message}`);
    } finally {
      setOpeningBoard(false);
    }
  }

  async function handleOpenDoc(doc: ResearchDoc) {
    const rel = relativeLinkPath(doc.path, wsDirectory);
    if (fileLink.supported) {
      const ok = await fileLink.press(rel);
      if (ok) return;
    }
    toast.show(`文件位置：${rel}`);
  }

  // ---------------- 渲染：非 KB 仓库提示 ----------------

  if (!repo) {
    return (
      <View style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
        <Text style={muted(c)}>工作区尚未就绪…</Text>
      </View>
    );
  }

  if (listQ.isError) {
    return (
      <View style={{ flex: 1, padding: pad, backgroundColor: c.surface0, gap: 8 }}>
        <Text style={{ color: c.statusDanger, fontSize: 14, fontWeight: "700" }}>
          无法加载科研课题列表
        </Text>
        <Text style={muted(c)}>{(listQ.error as Error).message}</Text>
        <Pressable accessibilityRole="button" onPress={() => void listQ.refetch()} style={chipBtn(c, true)}>
          <Text style={chipText(c, true)}>重试</Text>
        </Pressable>
      </View>
    );
  }

  // ---------------- 渲染：总览视图 ----------------

  if (!activeSlug) {
    return (
      <ScrollView style={{ flex: 1, backgroundColor: c.surface0 }} contentContainerStyle={{ padding: pad }}>
        <View style={{ flexDirection: "row", alignItems: "center", gap: 6, flexWrap: "wrap", marginBottom: 10 }}>
          <View style={{ flex: 1 }}>
            <Text style={{ color: c.foreground, fontSize: 18, fontWeight: "700" }}>
              科研课题 · SuperARIS
            </Text>
            <Text style={muted(c, 12)}>
              集中管理 projects/ 课题，1 课题 = 1 独立工作区 + Gemini 4 Neon 三角色团队
            </Text>
          </View>
          <Pressable
            accessibilityRole="button"
            onPress={() => setCreateOpen((v) => !v)}
            style={chipBtn(c, !createOpen)}
          >
            <Text style={chipText(c, !createOpen)}>{createOpen ? "收起" : "+ 新建课题"}</Text>
          </Pressable>
          <Pressable
            accessibilityRole="button"
            disabled={doctorBusy}
            onPress={() => void handleRunDoctor(undefined)}
            style={chipBtn(c, false, doctorBusy)}
          >
            <Text style={chipText(c, false)}>{doctorBusy ? "体检中…" : "全局体检"}</Text>
          </Pressable>
          <Pressable
            accessibilityRole="button"
            onPress={() => void listQ.refetch()}
            style={chipBtn(c, false, listQ.isFetching)}
          >
            <Text style={chipText(c, false)}>{listQ.isFetching ? "刷新中…" : "刷新"}</Text>
          </Pressable>
        </View>

        {/* 新建课题表单 */}
        {createOpen && (
          <View style={{ ...card(c), gap: 8 }}>
            <Text style={{ color: c.foreground, fontSize: 14, fontWeight: "700" }}>
              新建科研课题（自动写入 KB MCP 与角色指引）
            </Text>
            <TextInput
              value={newSlug}
              onChangeText={setNewSlug}
              placeholder="课题目录名（必填，如 rag-hallucination）"
              placeholderTextColor={c.foregroundMuted}
              style={inputStyle(c)}
            />
            <TextInput
              value={newTitle}
              onChangeText={setNewTitle}
              placeholder="课题标题（可选，如 RAG 幻觉缓解研究；关联笔记时可自动带入）"
              placeholderTextColor={c.foregroundMuted}
              style={inputStyle(c)}
            />
            {/* 关联已有 KB 研究笔记一键立项 */}
            <View
              style={{
                backgroundColor: c.surface0,
                borderRadius: 6,
                padding: 8,
                borderWidth: 1,
                borderColor: c.border,
                gap: 6,
              }}
            >
              <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                <Text style={{ color: c.foreground, fontSize: 12, fontWeight: "700" }}>
                  从已有 KB 研究笔记立项（可选，自动导入 RESEARCH_BRIEF.md）
                </Text>
                {selectedSeedNote && (
                  <Pressable accessibilityRole="button" onPress={() => setSelectedSeedNote(null)}>
                    <Text style={{ color: c.accent, fontSize: 12 }}>取消关联</Text>
                  </Pressable>
                )}
              </View>
              {selectedSeedNote ? (
                <View style={{ backgroundColor: c.surface2, borderRadius: 6, padding: 8, gap: 3 }}>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                    <Pill
                      label={selectedSeedNote.type === "research" ? "研究笔记" : selectedSeedNote.type}
                      bg={c.accent}
                      fg={c.accentForeground}
                    />
                    <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600", flex: 1 }}>
                      {selectedSeedNote.title}
                    </Text>
                  </View>
                  <Text style={muted(c, 11)}>
                    note_id: {selectedSeedNote.id} · 关联文献 {selectedSeedNote.source_count} 篇
                  </Text>
                </View>
              ) : (
                <>
                  <TextInput
                    value={noteFilter}
                    onChangeText={setNoteFilter}
                    placeholder="按标题搜索已有 KB 笔记（研究笔记置顶）…"
                    placeholderTextColor={c.foregroundMuted}
                    style={inputStyle(c)}
                  />
                  {kbNotesQ.isLoading ? (
                    <Text style={muted(c, 12)}>正在加载知识库笔记…</Text>
                  ) : seedNoteOptions.length === 0 ? (
                    <Text style={muted(c, 12)}>
                      {noteFilter.trim() ? "没有匹配的 KB 笔记。" : "知识库暂无可关联的笔记。"}
                    </Text>
                  ) : (
                    <ScrollView style={{ maxHeight: 150 }} nestedScrollEnabled>
                      <View style={{ gap: 4 }}>
                        {seedNoteOptions.slice(0, 20).map((note) => (
                          <Pressable
                            key={note.id}
                            accessibilityRole="button"
                            onPress={() => {
                              setSelectedSeedNote(note);
                              if (!newTitle.trim()) {
                                const cleaned = note.title.replace(/^研究[:：]\s*/, "").trim();
                                if (cleaned) setNewTitle(cleaned);
                              }
                            }}
                            style={{
                              backgroundColor: c.surface2,
                              borderRadius: 6,
                              paddingHorizontal: 8,
                              paddingVertical: 6,
                              flexDirection: "row",
                              alignItems: "center",
                              gap: 6,
                            }}
                          >
                            <Pill
                              label={note.type === "research" ? "研究" : "笔记"}
                              bg={note.type === "research" ? c.accent : c.surface1}
                              fg={note.type === "research" ? c.accentForeground : c.foregroundMuted}
                            />
                            <Text
                              style={{ color: c.foreground, fontSize: 12, flex: 1 }}
                              numberOfLines={1}
                            >
                              {note.title}
                            </Text>
                            <Text style={muted(c, 11)}>{note.source_count} 篇</Text>
                          </Pressable>
                        ))}
                      </View>
                    </ScrollView>
                  )}
                </>
              )}
            </View>
            <View style={{ flexDirection: "row", gap: 8, flexWrap: "wrap" }}>
              <Pressable
                accessibilityRole="button"
                onPress={() => setNewGitInit((v) => !v)}
                style={chipBtn(c, newGitInit)}
              >
                <Text style={chipText(c, newGitInit)}>
                  {newGitInit ? "☑ 初始化独立 Git 仓库" : "☐ 初始化独立 Git 仓库"}
                </Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                onPress={() => setOpenAfterCreate((v) => !v)}
                style={chipBtn(c, openAfterCreate)}
              >
                <Text style={chipText(c, openAfterCreate)}>
                  {openAfterCreate ? "☑ 创建后打开独立工作区" : "☐ 创建后打开独立工作区"}
                </Text>
              </Pressable>
            </View>
            <Text style={muted(c, 12)}>
              {newGitInit
                ? "开启独立 Git：Paseo 侧边栏会为本课题新建独立项目分组，适合独立代码仓。"
                : "默认不初始化 Git：本课题工作区会归组在知识库项目下，侧边栏更整洁。"}
            </Text>
            <View style={{ flexDirection: "row", gap: 8 }}>
              <Pressable
                accessibilityRole="button"
                disabled={creating || !newSlug.trim()}
                onPress={() => void handleCreateProject()}
                style={chipBtn(c, true, creating || !newSlug.trim())}
              >
                <Text style={chipText(c, true)}>{creating ? "创建中…" : "确认创建"}</Text>
              </Pressable>
              <Pressable accessibilityRole="button" onPress={() => setCreateOpen(false)} style={chipBtn(c)}>
                <Text style={chipText(c)}>取消</Text>
              </Pressable>
            </View>
          </View>
        )}

        {/* 全局体检结果 */}
        {doctorResult && doctorResult.scope === "__global__" && (
          <View style={card(c)}>
            <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
              <Text style={{ color: c.foreground, fontSize: 14, fontWeight: "700" }}>
                环境体检（{doctorResult.ok ? "全部通过" : "存在异常"}）
              </Text>
              <Pressable accessibilityRole="button" onPress={() => setDoctorResult(null)}>
                <Text style={muted(c, 12)}>关闭</Text>
              </Pressable>
            </View>
            <View style={{ marginTop: 6, gap: 4 }}>
              {doctorResult.checks.map((chk) => (
                <Text
                  key={chk.name}
                  style={{ color: chk.ok ? c.statusSuccess : c.statusDanger, fontSize: 12 }}
                >
                  [{chk.ok ? "OK" : "FAIL"}] {chk.name}：{chk.detail}
                </Text>
              ))}
            </View>
          </View>
        )}

        {/* 课题列表 */}
        {listQ.isLoading ? (
          <Text style={muted(c)}>正在扫描 projects/ 目录…</Text>
        ) : projects.length === 0 ? (
          <View style={{ ...card(c), gap: 8 }}>
            <Text style={{ color: c.foreground, fontSize: 14, fontWeight: "700" }}>暂无科研课题</Text>
            <Text style={muted(c, 13)}>
              点击上方「+ 新建课题」在 projects/ 下创建课题目录，自动配置个人知识库 MCP 与 ARIS 协作指引，并一键打开独立课题工作区。
            </Text>
            <View style={{ flexDirection: "row" }}>
              <Pressable
                accessibilityRole="button"
                onPress={() => setCreateOpen(true)}
                style={chipBtn(c, true)}
              >
                <Text style={chipText(c, true)}>+ 创建第一个课题</Text>
              </Pressable>
            </View>
          </View>
        ) : (
          projects.map((p) => (
            <ProjectOverviewCard
              key={p.name}
              project={p}
              isCurrentWorkspace={normPath(wsDirectory) === normPath(p.path)}
              openingWs={openingWsSlug === p.name}
              c={c}
              onSelect={() => selectProject(p.name)}
              onOpenWorkspace={() => void handleOpenProjectWorkspace(p)}
            />
          ))
        )}
      </ScrollView>
    );
  }

  // ---------------- 渲染：单课题详情工作台 ----------------

  const st = statusQ.data;
  const board = (st?.board ?? null) as {
    roles?: BoardRole[];
    tasks?: BoardTask[];
    runs?: BoardRun[];
    warnings?: string[];
    brief?: {
      hours?: number;
      recent?: BriefRecent[];
      actions?: BriefAction[];
      inspect_roles?: string[];
    };
  } | null;

  const offlineDoctor = (st?.doctor ?? null) as {
    findings?: OfflineFinding[];
    unknown_deliveries?: Array<{ role?: string; handle?: string; source?: string }>;
  } | null;

  const usage = (st?.usage ?? null) as {
    clients?: Record<string, Record<string, unknown>>;
    roles?: Record<string, { clients?: Record<string, Record<string, unknown>> }>;
  } | null;

  const boardRoleMap = new Map<string, BoardRole>();
  for (const r of board?.roles ?? []) {
    boardRoleMap.set(r.id, r);
  }

  const actions = board?.brief?.actions ?? [];
  const urgentActions = actions.filter((a) => ["unknown", "question", "blocked"].includes(a.kind));
  const recentReports = board?.brief?.recent ?? [];
  const inspectRoles = board?.brief?.inspect_roles ?? [];
  const runs = board?.runs ?? [];
  const blockedGates = runs.flatMap((r) => (r.blocked_gates ?? []).map((g) => ({ runId: r.id, gate: g })));
  const tasks = board?.tasks ?? [];
  const stages = Array.from(
    new Set(tasks.map((t) => t.stage).filter((s): s is string => typeof s === "string" && s.length > 0)),
  );
  const filteredTasks =
    state.stageFilter === "all" ? tasks : tasks.filter((t) => t.stage === state.stageFilter);

  const inOwnWorkspace = !!st && normPath(wsDirectory) === normPath(st.project);
  const hasTopAlerts =
    urgentActions.length > 0 ||
    inspectRoles.length > 0 ||
    blockedGates.length > 0 ||
    recentReports.length > 0;

  // 过滤离线诊断中仅代表“未用 Herdr/SuperARIS CLI 启动”的常规提示，真正告警保持高亮
  const importantFindings = (offlineDoctor?.findings ?? []).filter(
    (f) => f.code !== "launch_missing" && f.code !== "owner_unverified",
  );

  return (
    <ScrollView style={{ flex: 1, backgroundColor: c.surface0 }} contentContainerStyle={{ padding: pad }}>
      {fileLink.anchor}

      {/* 顶部栏 */}
      <View style={{ flexDirection: "row", alignItems: "center", gap: 6, flexWrap: "wrap", marginBottom: 8 }}>
        <Pressable accessibilityRole="button" onPress={backToOverview} style={chipBtn(c)}>
          <Text style={chipText(c)}>← 全部课题</Text>
        </Pressable>
        <View style={{ flex: 1, minWidth: 120 }}>
          <Text style={{ color: c.foreground, fontSize: 17, fontWeight: "700" }}>
            {st?.title || activeSlug}
          </Text>
        </View>
        {inOwnWorkspace ? (
          <Pill label="课题独立工作区" bg={c.accent} fg={c.accentForeground} />
        ) : (
          st && (
            <Pressable
              accessibilityRole="button"
              disabled={openingWsSlug === st.name}
              onPress={() =>
                void handleOpenProjectWorkspace({
                  name: st.name,
                  title: st.title,
                  path: st.project,
                  has_git: st.kb_status.has_git,
                })
              }
              style={chipBtn(c, true, openingWsSlug === st.name)}
            >
              <Text style={chipText(c, true)}>
                {openingWsSlug === st.name ? "打开中…" : "进入课题工作区 ↗"}
              </Text>
            </Pressable>
          )
        )}
        <Pressable
          accessibilityRole="button"
          onPress={() => void statusQ.refetch()}
          style={chipBtn(c, false, statusQ.isFetching)}
        >
          <Text style={chipText(c, false)}>{statusQ.isFetching ? "刷新中…" : "刷新"}</Text>
        </Pressable>
      </View>

      {statusQ.isLoading && <Text style={muted(c)}>正在读取课题状态…</Text>}
      {statusQ.isError && (
        <View style={card(c)}>
          <Text style={{ color: c.statusDanger, fontSize: 13 }}>
            读取课题状态失败：{(statusQ.error as Error).message}
          </Text>
        </View>
      )}

      {st && (
        <>
          {/* 课题元信息 + 快捷操作 */}
          <View style={card(c)}>
            <View style={{ flexDirection: "row", gap: 5, flexWrap: "wrap" }}>
              <Pill
                label={
                  st.kb_status.kb_mcp_ready
                    ? `KB MCP · ${st.kb_status.writable ? "读写" : "只读"}`
                    : "KB MCP 未就绪"
                }
                bg={c.surface2}
                fg={st.kb_status.kb_mcp_ready ? c.statusSuccess : c.statusWarning}
              />
              <Pill
                label={st.kb_status.instructions_ready ? "角色指引就绪" : "缺少指引块"}
                bg={c.surface2}
                fg={st.kb_status.instructions_ready ? c.foreground : c.statusWarning}
              />
              {st.kb_status.has_git && <Pill label="独立 Git" bg={c.surface2} fg={c.foregroundMuted} />}
              {st.kb_status.has_research_wiki && (
                <Pill label="研究 Wiki" bg={c.surface2} fg={c.foregroundMuted} />
              )}
              {st.kb_status.superaris_bound && (
                <Pill label="SuperARIS 已绑定" bg={c.surface2} fg={c.foregroundMuted} />
              )}
            </View>
            <Text style={{ ...muted(c, 11), marginTop: 6 }} numberOfLines={1}>
              {st.project}
            </Text>
            <View style={{ flexDirection: "row", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
              <Pressable
                accessibilityRole="button"
                disabled={launchingTeam}
                onPress={() => void handleLaunchTeam()}
                style={chipBtn(c, true, launchingTeam)}
              >
                <Text style={chipText(c, true)}>
                  {launchingTeam ? "正在拉起团队…" : "一键启动三角色团队"}
                </Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                disabled={openingBoard}
                onPress={() => void handleOpenNativeBoard()}
                style={chipBtn(c, false, openingBoard)}
              >
                <Text style={chipText(c, false)}>
                  {openingBoard ? "启动看板…" : "原生网页看板 ↗"}
                </Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                disabled={doctorBusy}
                onPress={() => void handleRunDoctor(st.name)}
                style={chipBtn(c, false, doctorBusy)}
              >
                <Text style={chipText(c, false)}>{doctorBusy ? "体检中…" : "课题体检"}</Text>
              </Pressable>
            </View>
            {/* 简报与用量时间窗 */}
            <View style={{ flexDirection: "row", alignItems: "center", gap: 6, marginTop: 8 }}>
              <Text style={muted(c, 12)}>统计窗口：</Text>
              {[24, 72, 168].map((h) => (
                <Pressable
                  key={h}
                  accessibilityRole="button"
                  onPress={() => setState({ ...state, hours: h })}
                  style={chipBtn(c, state.hours === h)}
                >
                  <Text style={chipText(c, state.hours === h)}>
                    {h === 24 ? "24h" : h === 72 ? "3天" : "7天"}
                  </Text>
                </Pressable>
              ))}
            </View>
          </View>

          {/* 1. 待决策与异常置顶 */}
          {hasTopAlerts && (
            <>
              <Text style={sectionTitle(c)}>待决策与近期动态（近 {st.hours}h）</Text>
              <View
                style={{
                  ...card(c),
                  borderColor:
                    urgentActions.length > 0 || inspectRoles.length > 0 || blockedGates.length > 0
                      ? c.statusWarning
                      : c.border,
                  gap: 8,
                }}
              >
                {inspectRoles.map((roleId) => (
                  <View key={`inspect-${roleId}`} style={{ gap: 2 }}>
                    <Text style={{ color: c.statusDanger, fontSize: 13, fontWeight: "700" }}>
                      ! 角色 {roleId} 存在待核实投递（先核对原会话输入再决定是否重发）
                    </Text>
                  </View>
                ))}
                {blockedGates.map((bg, idx) => (
                  <View key={`gate-${idx}`} style={{ gap: 2 }}>
                    <Text style={{ color: c.statusDanger, fontSize: 13, fontWeight: "700" }}>
                      ! ARIS 门控受阻：{bg.runId} · {bg.gate}
                    </Text>
                  </View>
                ))}
                {urgentActions.map((act) => (
                  <View
                    key={`act-${act.id}`}
                    style={{
                      backgroundColor: c.surface2,
                      borderRadius: 6,
                      padding: 8,
                      gap: 4,
                    }}
                  >
                    <View style={{ flexDirection: "row", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                      <Pill
                        label={ACTION_KIND_LABEL[act.kind] ?? act.kind}
                        bg={act.kind === "unknown" || act.kind === "blocked" ? c.statusDanger : c.statusWarning}
                        fg={act.kind === "unknown" || act.kind === "blocked" ? c.accentForeground : c.surface0}
                      />
                      <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "700" }}>
                        #{act.id}
                        {act.stage ? ` · ${act.stage}` : ""}
                      </Text>
                      <Text style={muted(c, 11)}>
                        {act.worker || "external"} → {act.owner || "main"}
                      </Text>
                    </View>
                    {!!act.message && (
                      <Text style={{ color: c.foreground, fontSize: 13 }}>{act.message}</Text>
                    )}
                    <View style={{ flexDirection: "row", marginTop: 2 }}>
                      <Pressable
                        accessibilityRole="button"
                        onPress={() =>
                          void handleGoToMainDecision(
                            `请优先处理待拍板项 #${act.id}（${ACTION_KIND_LABEL[act.kind] ?? act.kind}）：${act.message ?? ""}`,
                          )
                        }
                        style={chipBtn(c, true)}
                      >
                        <Text style={chipText(c, true)}>去主控拍板 ↗</Text>
                      </Pressable>
                    </View>
                  </View>
                ))}
                {recentReports.length > 0 && (
                  <View style={{ gap: 4 }}>
                    <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600" }}>
                      近 {st.hours}h 收到 {recentReports.length} 条回报
                    </Text>
                    {recentReports.slice(0, 4).map((rep, idx) => (
                      <Text key={`rep-${idx}`} style={muted(c, 12)}>
                        • {formatShortTime(rep.time)} #{rep.id} [{rep.outcome || "reply"}] {rep.message}
                      </Text>
                    ))}
                  </View>
                )}
              </View>
            </>
          )}

          {/* 2. Paseo 原生三角色工作台 */}
          <Text style={sectionTitle(c)}>科研团队角色（独立工作区 · Gemini 4 Neon）</Text>
          {ROLE_SPECS.map((spec) => (
            <RoleCard
              key={spec.key}
              spec={spec}
              projectSlug={st.name}
              boardRole={boardRoleMap.get(spec.key)}
              busy={launchingRole === spec.key}
              c={c}
              onOpenAgent={(agentId) => navigation?.openAgent?.({ agentId })}
              onLaunchRole={(s) => void launchSingleRole(s)}
            />
          ))}

          {/* 3. ARIS 阶段流水线与任务记录 */}
          <Text style={sectionTitle(c)}>ARIS 阶段与任务流水线</Text>
          {runs.map((run) => (
            <View key={run.id} style={card(c)}>
              <View style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between" }}>
                <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "700" }}>{run.id}</Text>
                {run.updated && <Text style={muted(c, 11)}>{formatShortTime(run.updated)}</Text>}
              </View>
              <View style={{ flexDirection: "row", gap: 5, flexWrap: "wrap", marginTop: 6 }}>
                {(run.phases ?? []).map((p, idx) => {
                  const bg =
                    p.status === "accepted"
                      ? c.statusSuccess
                      : p.status === "running"
                        ? c.accent
                        : p.status === "failed"
                          ? c.statusDanger
                          : p.status === "done"
                            ? c.statusWarning
                            : c.surface2;
                  const fg =
                    p.status === "accepted" || p.status === "done"
                      ? c.surface0
                      : p.status === "running" || p.status === "failed"
                        ? c.accentForeground
                        : c.foregroundMuted;
                  return (
                    <Pill
                      key={`${run.id}-p-${idx}`}
                      label={`${p.phase}·${PHASE_LABEL[p.status] ?? p.status}`}
                      bg={bg}
                      fg={fg}
                    />
                  );
                })}
              </View>
            </View>
          ))}

          {stages.length > 0 && (
            <View style={{ flexDirection: "row", gap: 6, flexWrap: "wrap", marginBottom: 8 }}>
              <Pressable
                accessibilityRole="button"
                onPress={() => setState({ ...state, stageFilter: "all" })}
                style={chipBtn(c, state.stageFilter === "all")}
              >
                <Text style={chipText(c, state.stageFilter === "all")}>全部 ({tasks.length})</Text>
              </Pressable>
              {stages.map((stage) => (
                <Pressable
                  key={stage}
                  accessibilityRole="button"
                  onPress={() => setState({ ...state, stageFilter: stage })}
                  style={chipBtn(c, state.stageFilter === stage)}
                >
                  <Text style={chipText(c, state.stageFilter === stage)}>{stage}</Text>
                </Pressable>
              ))}
            </View>
          )}

          {filteredTasks.length === 0 ? (
            <View style={card(c)}>
              <Text style={muted(c, 12)}>
                {runs.length === 0
                  ? "尚无 SuperARIS 委派记录或 ARIS 阶段文件（.aris/）。可直接点击上方角色卡片开展研究；使用 ARIS 流水线或 superaris 委派后，进度与回报会自动同步至此。"
                  : "当前筛选阶段暂无任务记录。"}
              </Text>
            </View>
          ) : (
            filteredTasks.map((task) => {
              const expanded = !!expandedTaskIds[task.id];
              const reports = task.reports ?? [];
              const latest = reports[reports.length - 1];
              return (
                <View key={task.id} style={card(c)}>
                  <View style={{ flexDirection: "row", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                    <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "700" }}>
                      #{task.id}
                    </Text>
                    <Pill
                      label={task.active ? "等待中" : "已结束"}
                      bg={task.active ? c.accent : c.surface2}
                      fg={task.active ? c.accentForeground : c.foregroundMuted}
                    />
                    {task.stage && <Pill label={task.stage} bg={c.surface2} fg={c.foreground} />}
                    {task.pending_unknown && (
                      <Pill label="投递待核" bg={c.statusDanger} fg={c.accentForeground} />
                    )}
                    <Text style={{ ...muted(c, 11), marginLeft: "auto" }}>
                      {task.worker_role || "external"} → {task.owner_role || "main"}
                    </Text>
                  </View>
                  {!!task.wait_for && (
                    <Text style={{ color: c.foreground, fontSize: 12, marginTop: 4 }}>
                      所等结果：{task.wait_for}
                    </Text>
                  )}
                  {!!task.next_authorized && (
                    <Text style={{ ...muted(c, 12), marginTop: 2 }}>
                      下一步授权：{task.next_authorized}
                    </Text>
                  )}
                  {!!latest && (
                    <View style={{ marginTop: 6, backgroundColor: c.surface2, borderRadius: 6, padding: 6 }}>
                      <Text style={{ color: c.foreground, fontSize: 12 }}>
                        最新回报 [{latest.outcome || "reply"}]：{latest.question || latest.message}
                      </Text>
                      {reports.length > 1 && (
                        <Pressable
                          accessibilityRole="button"
                          onPress={() =>
                            setExpandedTaskIds((cur) => ({ ...cur, [task.id]: !cur[task.id] }))
                          }
                          style={{ marginTop: 4 }}
                        >
                          <Text style={{ color: c.accent, fontSize: 12 }}>
                            {expanded ? "收起历史回报" : `展开全部 ${reports.length} 条回报`}
                          </Text>
                        </Pressable>
                      )}
                      {expanded &&
                        reports.slice(0, -1).map((r, i) => (
                          <Text key={i} style={{ ...muted(c, 11), marginTop: 3 }}>
                            • {formatShortTime(r.time)} [{r.outcome}] {r.message}
                          </Text>
                        ))}
                    </View>
                  )}
                </View>
              );
            })
          )}

          {/* 4. 交接与研究文档直开 */}
          <Text style={sectionTitle(c)}>交接与研究文档（点击在文件标签打开）</Text>
          <View style={card(c)}>
            {st.docs.length === 0 ? (
              <Text style={muted(c, 12)}>暂无文档，可先执行课题初始化或创建 RESEARCH_BRIEF.md。</Text>
            ) : (
              <View style={{ gap: 6 }}>
                {st.docs.map((doc) => {
                  const linkTarget = relativeLinkPath(doc.path, wsDirectory);
                  return (
                    <View
                      key={doc.relpath}
                      style={{ flexDirection: "row", alignItems: "center", gap: 6, flexWrap: "wrap" }}
                    >
                      <Pill
                        label={DOC_CATEGORY_LABEL[doc.category] ?? doc.category}
                        bg={c.surface2}
                        fg={c.foregroundMuted}
                      />
                      {fileLink.supported ? (
                        <Pressable
                          accessibilityRole="button"
                          onPress={() => void handleOpenDoc(doc)}
                          style={{ flex: 1 }}
                        >
                          <Text
                            style={{
                              color: c.accent,
                              fontSize: 13,
                              textDecorationLine: "underline",
                            }}
                          >
                            {doc.relpath}
                          </Text>
                        </Pressable>
                      ) : (
                        <View style={{ flex: 1 }}>
                          <FileLink label={doc.relpath} path={linkTarget} />
                        </View>
                      )}
                      <Text style={muted(c, 11)}>{formatShortTime(doc.modified_at)}</Text>
                    </View>
                  );
                })}
              </View>
            )}
          </View>

          {/* 5. 诊断与体检（折叠） */}
          <View style={{ marginTop: 10 }}>
            <Pressable
              accessibilityRole="button"
              onPress={() => setShowDiag((v) => !v)}
              style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingVertical: 4 }}
            >
              <Text style={{ color: c.foreground, fontSize: 14, fontWeight: "700" }}>
                诊断与体检{importantFindings.length > 0 ? `（${importantFindings.length} 条提醒）` : ""}
              </Text>
              <Text style={muted(c, 12)}>{showDiag ? "收起" : "展开"}</Text>
            </Pressable>
            {showDiag && (
              <View style={{ ...card(c), gap: 6 }}>
                {doctorResult && doctorResult.scope === st.name && (
                  <View style={{ gap: 4, paddingBottom: 6, borderBottomWidth: 1, borderBottomColor: c.border }}>
                    <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "700" }}>
                      实时全链路体检（{doctorResult.ok ? "全部通过" : "发现异常"}）
                    </Text>
                    {doctorResult.checks.map((chk) => (
                      <Text
                        key={chk.name}
                        style={{ color: chk.ok ? c.statusSuccess : c.statusDanger, fontSize: 12 }}
                      >
                        [{chk.ok ? "OK" : "FAIL"}] {chk.name}：{chk.detail}
                      </Text>
                    ))}
                  </View>
                )}
                {importantFindings.length === 0 ? (
                  <Text style={muted(c, 12)}>SuperARIS 离线检查无异常警告。</Text>
                ) : (
                  importantFindings.map((f, idx) => (
                    <View key={idx} style={{ gap: 2 }}>
                      <Text style={{ color: c.statusWarning, fontSize: 12, fontWeight: "600" }}>
                        [{f.status || "info"}] {f.message?.zh || f.message?.en || f.code}
                      </Text>
                      {!!(f.advice?.zh || f.advice?.en) && (
                        <Text style={muted(c, 11)}>{f.advice?.zh || f.advice?.en}</Text>
                      )}
                    </View>
                  ))
                )}
                {(board?.warnings ?? []).map((w, idx) => (
                  <Text key={`bw-${idx}`} style={{ color: c.statusWarning, fontSize: 12 }}>
                    ! {w}
                  </Text>
                ))}
              </View>
            )}
          </View>

          {/* 6. 本地用量统计（折叠） */}
          <View style={{ marginTop: 8, marginBottom: 16 }}>
            <Pressable
              accessibilityRole="button"
              onPress={() => setShowUsage((v) => !v)}
              style={{ flexDirection: "row", alignItems: "center", justifyContent: "space-between", paddingVertical: 4 }}
            >
              <Text style={{ color: c.foreground, fontSize: 14, fontWeight: "700" }}>
                本地 Token 用量（近 {st.hours}h）
              </Text>
              <Text style={muted(c, 12)}>{showUsage ? "收起" : "展开"}</Text>
            </Pressable>
            {showUsage && (
              <View style={{ ...card(c), gap: 6 }}>
                {st.errors.usage ? (
                  <Text style={{ color: c.statusWarning, fontSize: 12 }}>
                    用量采集失败：{st.errors.usage}
                  </Text>
                ) : !usage?.clients ? (
                  <Text style={muted(c, 12)}>暂无用量数据。</Text>
                ) : (
                  <>
                    {Object.entries(usage.clients).map(([clientName, metrics]) => (
                      <View
                        key={clientName}
                        style={{ backgroundColor: c.surface2, borderRadius: 6, padding: 8, gap: 2 }}
                      >
                        <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "700" }}>
                          {clientName} · 状态：{String(metrics.status ?? "unknown")}
                        </Text>
                        <Text style={muted(c, 12)}>
                          请求 {formatNum(metrics.requests)} · 输入 {formatNum(metrics.input_tokens)} ·
                          缓存读 {formatNum(metrics.cache_read_tokens)} · 输出{" "}
                          {formatNum(metrics.output_tokens)} · 等效 {formatNum(metrics.equivalent_tokens)}
                        </Text>
                      </View>
                    ))}
                    <Text style={muted(c, 11)}>
                      注：SuperARIS 用量统计仅扫描本机 Claude / Codex 日志；Antigravity / Paseo 会话用量请以 Paseo 侧配额视图为准。
                    </Text>
                  </>
                )}
              </View>
            )}
          </View>
        </>
      )}
    </ScrollView>
  );
}
