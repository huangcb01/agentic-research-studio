/** 知识库笔记标签页（当前工作区标签栏里的一个 tab）：
 *  侧边栏点击笔记 → requestNote() + openPanel("kb-note") 打开/聚焦本标签，内容经 Markdown 预览（含表格）渲染。
 *  编辑走 Paseo 内置编辑器（文件标签 Markdown 面板），不自制编辑器；直接文件改动有外部编辑检测 + 一键补记版本/索引。
 *  附加到消息：整篇/单节/手写区暂存 → 附件 picker 置顶（插件读不到内置编辑器选区，任意片段用 ⌘C/⌘V 粘贴）。
 *  其余能力：改分类 / 加来源 / 全文+单节重写（diff 审批）/ 版本历史（含恢复）。
 *  repo 从本标签所在工作区解析（工作区必须是知识库仓库）。 */
import { useQuery } from "@tanstack/react-query";
import { useRpc, useTabState, useWorkspace, type PluginWorkspacePanelProps } from "@getpaseo/plugin/client";
import { Markdown, useToast } from "@getpaseo/plugin/client/ui";
import { useEffect, useRef, useState } from "react";
import { Alert, Pressable, ScrollView, Text, View } from "react-native";
import { z } from "zod";
import { kbNote, kbStage, type KbNotePanelParams } from "../shared/kb";
import { fileLinkMarkdown } from "./kb-file";
import { KbMarkdown } from "./kb-markdown";
import { useNoteRequest } from "./kb-note-store";
import { card, chipBtn, chipText, muted, sectionTitle, useKbApi } from "./kb-ui";

interface CatNode {
  id: string;
  name: string;
  children?: CatNode[];
}

/** 与 Paseo 原生 Markdown 预览（Settings > Appearance > Content width）一致的三档宽度。 */
const CONTENT_WIDTH_MODES = [
  { key: "default", label: "宽度：默认 820", maxWidth: 820 },
  { key: "wide", label: "宽度：宽 1200", maxWidth: 1200 },
  { key: "full", label: "宽度：全宽", maxWidth: undefined },
] as const;

type ContentWidthKey = (typeof CONTENT_WIDTH_MODES)[number]["key"];

const noteTabSchema = z.object({
  contentWidth: z.enum(["default", "wide", "full"]).default("default"),
});
const noteTabInitial: { contentWidth: ContentWidthKey } = { contentWidth: "default" };

/** 与 app/notes/sections.py 的 CANONICAL_AUTO 一致 */
const AUTO_LABELS: Array<[string, string]> = [
  ["overview", "概述"],
  ["points", "核心要点"],
  ["method", "方法与结构"],
  ["results", "关键数据与结论"],
  ["terms", "术语"],
  ["connections", "与已有知识的联系"],
  ["open_questions", "遗留问题"],
];

/** 从 raw md（含 frontmatter）里解析 auto 区块 key/正文、frontmatter 字段与手写内容 */
function parseRawMd(md: string): {
  autoKeys: string[];
  autoBodies: Record<string, string>;
  frontmatter: Record<string, string>;
  userText: string;
} {
  const autoKeys: string[] = [];
  const autoBodies: Record<string, string> = {};
  const bodyRe = /<!--\s*auto:begin:([A-Za-z0-9_]+)\s*-->([\s\S]*?)<!--\s*auto:end:\1\s*-->/g;
  for (const m of md.matchAll(bodyRe)) {
    autoKeys.push(m[1]);
    autoBodies[m[1]] = m[2].trim();
  }
  const frontmatter: Record<string, string> = {};
  let body = md;
  if (md.startsWith("---")) {
    const end = md.indexOf("\n---", 3);
    if (end > 0) {
      for (const line of md.slice(3, end).split("\n")) {
        const i = line.indexOf(":");
        if (i > 0) frontmatter[line.slice(0, i).trim()] = line.slice(i + 1).trim();
      }
      body = md.slice(end + 4);
    }
  }
  // 手写内容 = 去掉 frontmatter 与全部 auto 区块后剩下的（含「我的笔记」标题）
  const userText = body
    .replace(/<!--\s*auto:begin:[A-Za-z0-9_]+\s*-->[\s\S]*?<!--\s*auto:end:[A-Za-z0-9_]+\s*-->/g, "")
    .replace(/<!--[\s\S]*?-->/g, "")
    .trim();
  return { autoKeys, autoBodies, frontmatter, userText };
}

export function KbNotePanel(props: PluginWorkspacePanelProps<KbNotePanelParams>) {
  const { params, revision, tab, theme, workspaceId } = props;
  const { setTitle } = tab;
  const [tabState, setTabState] = useTabState(tab, noteTabSchema, noteTabInitial);
  const req = useNoteRequest();
  // 兼容独立课题工作区（projects/<slug>/）与主 KB 工作区：优先取 directory，再退回 projectRootPath
  const repo = useWorkspace(workspaceId, (w) => (w ? w.directory || w.projectRootPath : null));
  const c = theme.colors;
  const pad = props.layout.compact ? 12 : 16;

  const noteId = params.noteId || req?.id || "";
  const titleHint = params.title || req?.title || "";
  const resetKey = params.noteId
    ? `${params.noteId}:${revision}`
    : `${req?.id ?? ""}:${req?.nonce ?? 0}`;

  useEffect(() => {
    if (!noteId) setTitle(null);
  }, [noteId, setTitle]);

  const cycleContentWidth = () => {
    const idx = CONTENT_WIDTH_MODES.findIndex((m) => m.key === tabState.contentWidth);
    const next = CONTENT_WIDTH_MODES[(idx + 1) % CONTENT_WIDTH_MODES.length].key;
    setTabState({ ...tabState, contentWidth: next });
  };

  if (!noteId) {
    return (
      <View style={{ flex: 1, padding: pad, backgroundColor: c.surface0, alignItems: "center", justifyContent: "center" }}>
        <Text style={{ color: c.foregroundMuted, fontSize: 15, textAlign: "center" }}>
          在「知识库」面板里点击笔记，
          {"\n"}或完成一次 AI 论文调研后，会在这里以 Markdown 预览打开。
        </Text>
      </View>
    );
  }
  // key 含 noteId + revision：切笔记或 agent 更新同一笔记后整体重置，避免旧草稿/外部修改误报
  return (
    <KbNoteBody
      key={resetKey}
      {...props}
      noteId={noteId}
      titleHint={titleHint}
      repo={repo}
      contentWidth={tabState.contentWidth}
      onCycleWidth={cycleContentWidth}
    />
  );
}

function KbNoteBody({
  tab,
  theme,
  layout,
  noteId,
  titleHint,
  repo,
  contentWidth,
  onCycleWidth,
}: PluginWorkspacePanelProps<KbNotePanelParams> & {
  noteId: string;
  titleHint: string;
  repo: string | null;
  contentWidth: ContentWidthKey;
  onCycleWidth: () => void;
}) {
  const { setTitle } = tab;
  const noteRpc = useRpc(kbNote);
  const stageRpc = useRpc(kbStage);
  const toast = useToast();
  const api = useKbApi(repo);

  const d = useQuery({
    queryKey: ["kb-note", repo, noteId],
    queryFn: () => noteRpc({ repo: repo as string, noteId }),
    enabled: !!repo,
    staleTime: 0,
  });
  // raw md（含 frontmatter 与 auto 标记）：附加/外部编辑检测/版本用；15s 轮询捕获内置编辑器的直接文件改动
  const rawQ = useQuery({
    queryKey: ["kb-note-raw", repo, noteId],
    queryFn: () => api(`/api/notes/${encodeURIComponent(noteId)}`) as Promise<{ md: string }>,
    enabled: !!repo,
    staleTime: 0,
    refetchInterval: 15_000,
  });
  const catsQ = useQuery({
    queryKey: ["kb-cats-tree", repo],
    queryFn: () => api("/api/categories/tree") as Promise<{ tree: CatNode[] }>,
    enabled: !!repo,
    staleTime: 120_000,
  });
  const srcsQ = useQuery({
    queryKey: ["kb-srcs-lite", repo],
    queryFn: () =>
      api("/api/sources?limit=100") as Promise<{ sources: Array<{ id: string; title?: string; status?: string }> }>,
    enabled: !!repo,
    staleTime: 120_000,
  });

  // 外部编辑检测：文件内容相对上次 API 写入基线变了、且不是我们自己刚写的 → 提示「记录版本并重建索引」
  const baselineRef = useRef<string | null>(null);
  const selfWriteAtRef = useRef(0);
  const [externalDirty, setExternalDirty] = useState(false);
  // 「附加到消息」暂存中的 chip（key: all / autoKey / user）
  const [stagingKey, setStagingKey] = useState<string | null>(null);
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [addSrcOpen, setAddSrcOpen] = useState(false);
  const [regen, setRegen] = useState<{ key?: string; diff: string; changed: string[]; new_md: string } | null>(null);
  const [versionsOpen, setVersionsOpen] = useState(false);
  const versionsQ = useQuery({
    queryKey: ["kb-note-versions", repo, noteId, versionsOpen],
    queryFn: () =>
      api(`/api/notes/${encodeURIComponent(noteId)}/versions`) as Promise<{
        versions: Array<{ rev: number; ts?: string; actor?: string; note?: string }>;
      }>,
    enabled: !!repo && versionsOpen,
    staleTime: 30_000,
  });
  const [viewRev, setViewRev] = useState<number | null>(null);
  const revQ = useQuery({
    queryKey: ["kb-note-rev", repo, noteId, viewRev],
    queryFn: () =>
      api(`/api/notes/${encodeURIComponent(noteId)}/versions/${viewRev}`) as Promise<{ md?: string }>,
    enabled: !!repo && viewRev != null,
    staleTime: 300_000,
  });

  const pad = layout.compact ? 10 : 12;
  const c = theme.colors;
  const raw = (rawQ.data as { md?: string } | undefined)?.md ?? "";
  const { autoKeys, autoBodies, frontmatter, userText } = parseRawMd(raw);
  const curCat = frontmatter.category || "";
  const flatCats: CatNode[] = [];
  (function walk(ns: CatNode[]) {
    for (const n of ns || []) {
      flatCats.push(n);
      walk(n.children ?? []);
    }
  })((catsQ.data as { tree?: CatNode[] } | undefined)?.tree ?? []);
  const srcs: Array<{ id: string; title?: string; status?: string }> =
    (srcsQ.data as { sources?: Array<{ id: string; title?: string; status?: string }> } | undefined)?.sources ?? [];
  const curSrcIds: string[] = (frontmatter.source_ids || "")
    .replace(/[\[\]]/g, "")
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);

  const n = d.data as
    | { note_id: string; title: string; relpath: string; abspath?: string; md: string }
    | undefined;
  const inSubProject = Boolean(repo && repo.replace(/\\/g, "/").includes("/projects/"));
  const editorTarget = n ? (inSubProject && n.abspath ? n.abspath : n.relpath) : "";
  // 链接地址必须百分号编码：带空格的裸路径（笔记目录名几乎都有空格）不构成 Markdown 链接
  const editorLink = n
    ? `**${fileLinkMarkdown(`在 Paseo 编辑器打开 ${n.relpath}`, editorTarget)}**`
    : "";

  useEffect(() => {
    const label = (n?.title || titleHint || "").trim();
    setTitle(label ? label : null);
  }, [n?.title, titleHint, setTitle]);

  // 外部编辑检测（内置编辑器直接改文件：内容立刻生效，但绕过版本/索引 → 需一键补记）
  useEffect(() => {
    if (!rawQ.data) return;
    const md = (rawQ.data as { md: string }).md;
    if (baselineRef.current == null) {
      baselineRef.current = md;
      return;
    }
    if (md !== baselineRef.current) {
      if (Date.now() - selfWriteAtRef.current < 15_000) {
        // 我们自己刚经 API 写的（重写/加来源/记录版本），不是外部编辑
        selfWriteAtRef.current = 0;
        baselineRef.current = md;
        setExternalDirty(false);
      } else {
        setExternalDirty(true);
      }
    }
  }, [rawQ.data]);

  if (!repo) {
    return (
      <View style={{ flex: 1, padding: pad, backgroundColor: c.surface0, alignItems: "center", justifyContent: "center" }}>
        <Text style={{ color: c.statusDanger, fontSize: 15 }}>
          当前工作区不是知识库仓库（缺 app/mcp.py），无法打开笔记。
        </Text>
      </View>
    );
  }

  async function act(key: string, fn: () => Promise<unknown>, okMsg?: string) {
    setBusy((s) => ({ ...s, [key]: true }));
    try {
      await fn();
      if (okMsg) toast.show(okMsg, { variant: "success" });
      selfWriteAtRef.current = Date.now();
      await Promise.all([d.refetch(), rawQ.refetch()]);
    } catch (e) {
      toast.error((e as Error).message);
    }
    setBusy((s) => {
      const next = { ...s };
      delete next[key];
      return next;
    });
  }

  // 把某版本内容经 API 重存（= 恢复，同时记录为新版本，可再回退）
  async function doRestore(rev: number) {
    const md = (revQ.data as { md?: string } | undefined)?.md;
    if (md == null || !!busy.restore) return;
    setBusy((s) => ({ ...s, restore: true }));
    try {
      await api(`/api/notes/${encodeURIComponent(noteId)}`, { method: "PUT", body: { md } });
      selfWriteAtRef.current = Date.now();
      await Promise.all([d.refetch(), rawQ.refetch()]);
      toast.show(`已恢复 #${rev}（作为新版本记录）`, { variant: "success" });
    } catch (e) {
      toast.error((e as Error).message);
    }
    setBusy((s) => {
      const next = { ...s };
      delete next.restore;
      return next;
    });
  }

  // 整篇 / 单节 / 手写区 → 服务端暂存 30 分钟 → 附件 picker（KB 笔记/来源）置顶，无需搜索词
  async function doStageText(key: string, label: string, text: string) {
    if (!repo || !n || !text.trim() || stagingKey) return;
    setStagingKey(key);
    try {
      await stageRpc({ repo, noteId, title: `${n.title} · ${label}`, text });
      toast.show(`已暂存「《${n.title} · ${label}》」：在 composer 的 📎 附件（KB 笔记/来源）里点它附加到消息`, {
        variant: "success",
      });
    } catch (e) {
      toast.error((e as Error).message);
    }
    setStagingKey(null);
  }

  // 把当前文件内容经 API 重存一次：补记版本 + 重建节索引/向量 + git commit
  async function doRecordVersion() {
    const md = (rawQ.data as { md?: string } | undefined)?.md ?? "";
    if (!md || !!busy.recordVersion) return;
    setBusy((s) => ({ ...s, recordVersion: true }));
    try {
      const r = (await api(`/api/notes/${encodeURIComponent(noteId)}`, { method: "PUT", body: { md } })) as {
        versions?: Array<{ rev: number }>;
      };
      selfWriteAtRef.current = Date.now();
      await Promise.all([d.refetch(), rawQ.refetch()]);
      const lastRev = r.versions?.length ? String(r.versions[r.versions!.length - 1].rev) : "已";
      toast.show(`版本已记录（v${lastRev}），节索引与搜索向量已重建`, { variant: "success" });
    } catch (e) {
      toast.error((e as Error).message);
    }
    setBusy((s) => {
      const next = { ...s };
      delete next.recordVersion;
      return next;
    });
  }

  async function doRegen(key?: string) {
    try {
      const r = (await api(`/api/notes/${encodeURIComponent(noteId)}/regenerate`, {
        method: "POST",
        body: key ? { key } : {},
      })) as { new_md: string; diff: string; changed: string[]; user_preserved?: boolean };
      setRegen({ key, diff: r.diff, changed: r.changed, new_md: r.new_md });
      if (!r.user_preserved) toast.show("注意：候选内容会丢失用户手写部分，确认后再应用");
    } catch (e) {
      toast.error((e as Error).message);
    }
  }

  async function doApplyRegen() {
    if (!regen) return;
    setBusy((s) => ({ ...s, applyRegen: true }));
    try {
      await api(`/api/notes/${encodeURIComponent(noteId)}/regenerate/apply`, {
        method: "POST",
        body: { md: regen.new_md },
      });
      setRegen(null);
      selfWriteAtRef.current = Date.now();
      await Promise.all([d.refetch(), rawQ.refetch()]);
      toast.show("已应用重写（以 ai 身份记录版本）", { variant: "success" });
    } catch (e) {
      toast.error((e as Error).message);
    }
    setBusy((s) => {
      const next = { ...s };
      delete next.applyRegen;
      return next;
    });
  }

  function doDeleteNote() {
    Alert.alert("删除笔记", `确定删除「${n?.title ?? noteId}」？文件仍可从 notes/.git 历史恢复。`, [
      { text: "取消", style: "cancel" },
      {
        text: "删除",
        style: "destructive",
        onPress: () => void act("delete", () => api(`/api/notes/${encodeURIComponent(noteId)}`, { method: "DELETE" }), "笔记已删除，请关闭当前标签页"),
      },
    ]);
  }

  if (d.isError) {
    return (
      <View style={{ flex: 1, padding: pad, backgroundColor: c.surface0, alignItems: "center", justifyContent: "center" }}>
        <Text style={{ color: c.statusDanger, fontSize: 15 }}>{(d.error as Error)?.message ?? "加载失败"}</Text>
      </View>
    );
  }
  if (!n) {
    return (
      <View style={{ flex: 1, padding: pad, backgroundColor: c.surface0, alignItems: "center", justifyContent: "center" }}>
        <Text style={{ color: c.foregroundMuted, fontSize: 15 }}>加载中…</Text>
      </View>
    );
  }

  const versions: Array<{ rev: number; ts?: string; actor?: string; note?: string }> =
    (versionsQ.data as { versions?: Array<{ rev: number; ts?: string; actor?: string; note?: string }> } | undefined)
      ?.versions ?? [];

  const widthSpec = CONTENT_WIDTH_MODES.find((m) => m.key === contentWidth) ?? CONTENT_WIDTH_MODES[0];

  return (
    <View style={{ flex: 1, backgroundColor: c.surface0 }}>
      <ScrollView
        style={{ flex: 1 }}
        contentContainerStyle={{
          width: "100%",
          paddingVertical: 16,
          paddingHorizontal: layout.compact ? 12 : 16,
        }}
      >
        {/* 对齐 Paseo 原生 Markdown 预览（readingFrame：居中 + maxWidth + 左右 8px 内边距） */}
        <View
          style={{
            width: "100%",
            ...(widthSpec.maxWidth !== undefined ? { maxWidth: widthSpec.maxWidth } : {}),
            alignSelf: "center",
            paddingHorizontal: 8,
          }}
        >
          {/* 笔记标题 */}
          <Text style={{ color: c.foreground, fontSize: 18, fontWeight: "700", marginBottom: 8 }} numberOfLines={2}>
            {n.title}
          </Text>

          {/* 操作行 */}
          <View style={{ flexDirection: "row", gap: 6, marginBottom: 10, flexWrap: "wrap" }}>
            <Pressable
              accessibilityRole="button"
              onPress={() => {
                setVersionsOpen((s) => !s);
                setViewRev(null);
              }}
              style={chipBtn(c, versionsOpen)}
            >
              <Text style={chipText(c, versionsOpen)}>版本历史</Text>
            </Pressable>
            <Pressable accessibilityRole="button" onPress={() => setAddSrcOpen((s) => !s)} style={chipBtn(c, addSrcOpen)}>
              <Text style={chipText(c, addSrcOpen)}>加来源</Text>
            </Pressable>
            <Pressable
              accessibilityRole="button"
              disabled={!!busy.regenAll}
              onPress={() => void doRegen()}
              style={{ ...chipBtn(c, false, !!busy.regenAll) }}
            >
              <Text style={chipText(c)}>{busy.regenAll ? "重写中…" : "全文重写"}</Text>
            </Pressable>
            <Pressable
              accessibilityRole="button"
              onPress={onCycleWidth}
              style={chipBtn(c, widthSpec.key !== "default")}
            >
              <Text style={chipText(c, widthSpec.key !== "default")}>{widthSpec.label}</Text>
            </Pressable>
            <Pressable accessibilityRole="button" onPress={() => void d.refetch()} style={chipBtn(c)}>
              <Text style={chipText(c)}>刷新</Text>
            </Pressable>
            <Pressable accessibilityRole="button" onPress={doDeleteNote} style={{ ...chipBtn(c), borderWidth: 1, borderColor: c.statusDanger }}>
              <Text style={{ ...chipText(c), color: c.statusDanger }}>删除</Text>
            </Pressable>
          </View>

      {/* 编辑：直接用内置编辑器（文件标签的 Markdown 面板：Preview/Source），不自制编辑器 */}
      <View style={card(c)}>
        <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600", marginBottom: 4 }}>
          在内置编辑器中编辑
        </Text>
        <Markdown>{editorLink}</Markdown>
        <Text style={{ color: c.foregroundMuted, fontSize: 12, marginTop: 4 }}>
          点上方文件链接即在本应用的文件标签打开该笔记：Markdown 面板 Preview=渲染浏览、Source=直接编辑。直接改文件立刻生效（文件是事实源）；改动会自动检测到，可在下方补记版本。
        </Text>
        <Text selectable style={{ color: c.foregroundMuted, fontSize: 12, marginTop: 4 }}>
          {n.relpath}
        </Text>
      </View>

      {/* 外部编辑（内置编辑器直接改文件）检测 → 补记版本 + 重建索引 */}
      {externalDirty && (
        <View style={{ ...card(c), borderColor: c.statusWarning ?? c.accent }}>
          <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600", marginBottom: 4 }}>
            文件已被外部修改（如在 Paseo 编辑器中编辑）
          </Text>
          <Text style={muted(c, 12)}>
            内容已生效，但未记入版本历史、节索引与搜索向量未更新。编辑完成后建议补记版本。
          </Text>
          <View style={{ flexDirection: "row", gap: 6, marginTop: 8, justifyContent: "flex-end" }}>
            <Pressable
              accessibilityRole="button"
              disabled={!!busy.recordVersion}
              onPress={() => void doRecordVersion()}
              style={chipBtn(c, true, !!busy.recordVersion)}
            >
              <Text style={chipText(c, true)}>{busy.recordVersion ? "…" : "记录版本并重建索引"}</Text>
            </Pressable>
          </View>
        </View>
      )}

      {/* 附加到消息：整篇 / 单节 / 手写区（插件读不到内置编辑器选区；任意片段用 ⌘C/⌘V 粘贴） */}
      <Text style={sectionTitle(c)}>附加到消息</Text>
      <View style={card(c)}>
        <Text style={muted(c, 12)}>
          点 chip 暂存后，在 composer 的 📎 附件（KB 笔记/来源）顶部点「《…》选中」即附加到消息。任意片段：在
          Paseo 编辑器选中 → ⌘C → ⌘V 直接粘贴进消息。
        </Text>
        <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 6, marginTop: 8 }}>
          <Pressable
            accessibilityRole="button"
            disabled={!!stagingKey}
            onPress={() => void doStageText("all", "整篇", raw)}
            style={chipBtn(c, false, !!stagingKey)}
          >
            <Text style={chipText(c)}>{stagingKey === "all" ? "…" : `整篇（${raw.length} 字）`}</Text>
          </Pressable>
          {AUTO_LABELS.filter(([k]) => autoBodies[k]).map(([k, label]) => (
            <Pressable
              key={k}
              accessibilityRole="button"
              disabled={!!stagingKey}
              onPress={() => void doStageText(k, label, autoBodies[k])}
              style={chipBtn(c, false, !!stagingKey)}
            >
              <Text style={chipText(c)}>{stagingKey === k ? "…" : label}</Text>
            </Pressable>
          ))}
          {userText ? (
            <Pressable
              accessibilityRole="button"
              disabled={!!stagingKey}
              onPress={() => void doStageText("user", "我的笔记（手写）", userText)}
              style={chipBtn(c, false, !!stagingKey)}
            >
              <Text style={chipText(c)}>{stagingKey === "user" ? "…" : "我的笔记（手写）"}</Text>
            </Pressable>
          ) : null}
        </View>
      </View>

      {/* 分类 */}
      <Text style={sectionTitle(c)}>分类</Text>
      <View style={{ ...card(c), flexDirection: "row", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
        <Text style={muted(c, 12)}>
          当前：{flatCats.find((x) => x.id === curCat)?.name ?? "未分类"}
        </Text>
        {flatCats.map((cat) => (
          <Pressable
            key={cat.id}
            accessibilityRole="button"
            disabled={!!busy[`cat-${cat.id}`] || cat.id === curCat}
            onPress={() =>
              void act(
                `cat-${cat.id}`,
                () =>
                  api("/api/categories/items/move", {
                    method: "POST",
                    body: { item_kind: "note", item_id: noteId, to_cat: cat.id, from_cat: curCat },
                  }),
                `已移入「${cat.name}」`,
              )
            }
            style={chipBtn(c, cat.id === curCat, cat.id === curCat || !!busy[`cat-${cat.id}`])}
          >
            <Text style={chipText(c, cat.id === curCat)}>{cat.name}</Text>
          </Pressable>
        ))}
      </View>

      {/* 重写候选 diff */}
      {regen && (
        <View style={{ ...card(c), borderColor: c.accent }}>
          <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600" }}>
            重写候选（{regen.changed.map((k) => AUTO_LABELS.find((l) => l[0] === k)?.[1] ?? k).join(" / ")}）
          </Text>
          <Text
            selectable
            style={{
              color: c.foregroundMuted,
              fontSize: 11,
              fontFamily: "monospace",
              lineHeight: 15,
              marginTop: 6,
              maxHeight: 260,
            }}
          >
            {regen.diff}
          </Text>
          <View style={{ flexDirection: "row", gap: 6, marginTop: 8, justifyContent: "flex-end" }}>
            <Pressable accessibilityRole="button" onPress={() => setRegen(null)} style={chipBtn(c)}>
              <Text style={chipText(c)}>取消</Text>
            </Pressable>
            <Pressable
              accessibilityRole="button"
              disabled={!!busy.applyRegen}
              onPress={() => void doApplyRegen()}
              style={{ ...chipBtn(c, true, !!busy.applyRegen) }}
            >
              <Text style={chipText(c, true)}>{busy.applyRegen ? "…" : "应用"}</Text>
            </Pressable>
          </View>
        </View>
      )}

      {/* 单节重写 */}
      <Text style={sectionTitle(c)}>单节重写</Text>
      <View style={{ ...card(c), flexDirection: "row", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
        {AUTO_LABELS.filter(([k]) => autoKeys.includes(k)).map(([k, label]) => (
          <Pressable
            key={k}
            accessibilityRole="button"
            disabled={!!busy[`regen-${k}`] || !!regen}
            onPress={() => void doRegen(k)}
            style={chipBtn(c, false, !!busy[`regen-${k}`] || !!regen)}
          >
            <Text style={chipText(c)}>{busy[`regen-${k}`] ? "…" : label}</Text>
          </Pressable>
        ))}
        {autoKeys.length === 0 && <Text style={muted(c)}>该笔记没有 AI 自动区块（纯手写笔记）。</Text>}
      </View>

      {/* 加来源 */}
      {addSrcOpen && (
        <View style={card(c)}>
          <Text style={muted(c, 12)}>
            加入后以全部来源重新生成笔记内容（现有用户手写区保留）。当前来源：
            {curSrcIds.length ? curSrcIds.join(", ") : "（无）"}
          </Text>
          <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 6, marginTop: 8 }}>
            {srcs.map((s) => (
              <Pressable
                key={s.id}
                accessibilityRole="button"
                disabled={curSrcIds.includes(s.id) || !!busy[`add-${s.id}`]}
                onPress={() =>
                  void act(
                    `add-${s.id}`,
                    () =>
                      api(`/api/notes/${encodeURIComponent(noteId)}/add-source`, {
                        method: "POST",
                        body: { source_id: s.id },
                      }),
                    `已加入来源并重新生成`,
                  )
                }
                style={chipBtn(c, false, curSrcIds.includes(s.id) || !!busy[`add-${s.id}`])}
              >
                <Text style={chipText(c)}>{busy[`add-${s.id}`] ? "…" : (s.title || s.id).slice(0, 24)}</Text>
              </Pressable>
            ))}
            {srcs.length === 0 && <Text style={muted(c)}>还没有来源（先去「来源」页添加）。</Text>}
          </View>
        </View>
      )}

      {/* 版本历史 */}
      {versionsOpen && (
        <View style={card(c)}>
          <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600", marginBottom: 6 }}>版本历史</Text>
          {versionsQ.isLoading && <Text style={muted(c)}>加载…</Text>}
          {versions.length === 0 && !versionsQ.isLoading && <Text style={muted(c)}>还没有版本记录。</Text>}
          {versions.map((v) => (
            <View
              key={v.rev}
              style={{
                flexDirection: "row",
                alignItems: "center",
                gap: 8,
                paddingVertical: 3,
                borderBottomWidth: 1,
                borderBottomColor: c.border,
              }}
            >
              <Pressable
                accessibilityRole="button"
                onPress={() => setViewRev(viewRev === v.rev ? null : v.rev)}
                style={{ flex: 1 }}
              >
                <Text style={{ color: c.accent, fontSize: 13 }}>
                  #{v.rev} · {v.ts ? String(v.ts).slice(0, 16).replace("T", " ") : ""} · {String(v.actor ?? "")}
                  {v.note ? ` · ${String(v.note)}` : ""}
                </Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                onPress={() => setViewRev(viewRev === v.rev ? null : v.rev)}
                style={chipBtn(c)}
              >
                <Text style={chipText(c)}>{viewRev === v.rev ? "收起" : "查看"}</Text>
              </Pressable>
            </View>
          ))}
          {viewRev != null && (
            <View style={{ marginTop: 8 }}>
              {revQ.isLoading && <Text style={muted(c)}>加载版本内容…</Text>}
              {revQ.data && (
                <>
                  <Text
                    selectable
                    style={{
                      color: c.foregroundMuted,
                      fontSize: 11,
                      fontFamily: "monospace",
                      lineHeight: 15,
                      maxHeight: 200,
                    }}
                  >
                    {((revQ.data as { md?: string }).md ?? "").slice(0, 2000)}
                  </Text>
                  <View style={{ flexDirection: "row", justifyContent: "flex-end", marginTop: 6 }}>
                    <Pressable
                      accessibilityRole="button"
                      disabled={!!busy.restore}
                      onPress={() => void doRestore(viewRev)}
                      style={chipBtn(c, true, !!busy.restore)}
                    >
                      <Text style={chipText(c, true)}>{busy.restore ? "…" : "恢复该版本"}</Text>
                    </Pressable>
                  </View>
                </>
              )}
              <Text style={muted(c, 11)}>「恢复该版本」把该版本内容存回文件（作为新版本记录，可随时再回退）。</Text>
            </View>
          )}
        </View>
      )}

      {/* 笔记正文：Markdown 预览 + 原生表格（服务端已剥 frontmatter 与 auto 标记、引用锚点已转编号） */}
      <KbMarkdown text={n.md} c={c} />
        </View>
      </ScrollView>
    </View>
  );
}
