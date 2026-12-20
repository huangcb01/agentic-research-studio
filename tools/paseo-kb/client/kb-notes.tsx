/** 知识库笔记面板（侧边栏）：分类树（可折叠）+ 新建笔记。
 *  点击笔记不再在侧边栏内展开内容——改为在当前工作区新建「知识库笔记」标签页，经内置 Markdown 预览打开。 */
import { useQuery } from "@tanstack/react-query";
import {
  openExternalUrl,
  useRpc,
  useWorkspace,
  type PluginWorkspacePanelProps,
} from "@getpaseo/plugin/client";
import { TextInput, useToast } from "@getpaseo/plugin/client/ui";
import { useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { kbNotes } from "../shared/kb";
import { opensInFileTab, useFileLinkPress } from "./kb-file";
import { card, chipBtn, chipText, inputStyle, muted, useKbApi } from "./kb-ui";

/** 侧边栏点击笔记 → 在当前工作区打开「知识库笔记」标签页（标签页内解析 repo） */
export type OpenNoteFn = (noteId: string, title?: string) => void;

interface FileRow {
  name: string;
  size?: number;
  kind?: string;
  url?: string;
  /** 附件原件的磁盘路径（文件链接用）；文件不在了或笔记本体时为空 */
  path?: string | null;
}

interface NoteRow {
  id: string;
  title?: string;
  status?: string;
  created_at?: string;
  updated_at?: string;
  source_ids?: string[];
  category_id?: string;
  files?: FileRow[];
}

interface CatNode {
  id: string;
  name: string;
  children?: CatNode[];
}

function fmtSize(n?: number): string {
  if (n === undefined || n === null) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
}

function fileIcon(name: string): string {
  const e = (name.toLowerCase().split(".").pop() ?? "");
  if (e === "pdf") return "📕";
  if (e === "md" || e === "markdown" || e === "txt") return "📄";
  if (["png", "jpg", "jpeg", "gif", "webp", "svg"].includes(e)) return "🖼️";
  if (["pptx", "ppt", "docx", "doc"].includes(e)) return "📙";
  if (["zip", "tar", "gz"].includes(e)) return "📦";
  return "📎";
}


/** 来源 chip 的短标题：多个来源共享 `XXX - ` 前缀时去掉它，避免截断后全部同名。 */
function sourceChipLabel(s: { id: string; title?: string }, all: Array<{ id: string; title?: string }>): string {
  const full = s.title || s.id;
  let label = full;
  const sep = full.indexOf(" - ");
  if (sep > 0) {
    const prefix = full.slice(0, sep + 3);
    if (all.filter((x) => (x.title || "").startsWith(prefix)).length > 1) label = full.slice(prefix.length);
  }
  return label.length > 24 ? `${label.slice(0, 23)}…` : label;
}

// ---------------- 面板 ----------------

export function KbNotesPanel({
  theme,
  layout,
  workspaceId,
  onOpenNote,
  noteSort,
  onNoteSortChange,
}: PluginWorkspacePanelProps & {
  onOpenNote: OpenNoteFn;
  noteSort: "time" | "name";
  onNoteSortChange(s: "time" | "name"): void;
}) {
  const notesRpc = useRpc(kbNotes);
  const toast = useToast();
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));
  const api = useKbApi(repo);
  const fileLink = useFileLinkPress();
  const openNote = (n: NoteRow) => onOpenNote(n.id, n.title);

  const q = useQuery({
    queryKey: ["kb-notes", repo],
    queryFn: () => notesRpc({ repo: repo as string }),
    enabled: !!repo,
    refetchInterval: 120_000,
    staleTime: 30_000,
  });

  // 新建笔记：来源多选
  const srcsQ = useQuery({
    queryKey: ["kb-srcs-lite", repo],
    queryFn: () =>
      api("/api/sources?limit=100") as Promise<{ sources: Array<{ id: string; title?: string; status?: string }> }>,
    enabled: !!repo,
    staleTime: 120_000,
  });

  const pad = layout.compact ? 10 : 12;
  const c = theme.colors;
  const notes = (q.data as { notes?: NoteRow[] } | undefined)?.notes ?? [];

  // 可折叠树：每级（分类各层 + 笔记文件行）都能展开/收起，默认全部收起
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const toggle = (id: string) =>
    setExpanded((s) => {
      const next = { ...s };
      if (next[id]) delete next[id];
      else next[id] = true;
      return next;
    });
  const openFile = async (n: NoteRow, f: FileRow) => {
    if (f.kind === "note" || !f.url) {
      openNote(n);
      return;
    }
    // PDF / 图片等能在文件标签页显示的，桌面端用 Paseo 打开；其余或宿主没接住 → 系统浏览器
    if (f.path && opensInFileTab(f.path) && (await fileLink.press(f.path))) return;
    void openExternalUrl(f.url);
  };

  // 新建笔记表单
  const [newTitle, setNewTitle] = useState("");
  const [pickSrc, setPickSrc] = useState<Record<string, boolean>>({});
  const [showAllSrcs, setShowAllSrcs] = useState(false);
  const [creating, setCreating] = useState(false);
  const srcs: Array<{ id: string; title?: string; status?: string }> =
    (srcsQ.data as { sources?: Array<{ id: string; title?: string; status?: string }> } | undefined)?.sources ?? [];
  const visibleSrcs = showAllSrcs ? srcs : srcs.slice(0, 12);
  const pickedSrcCount = Object.values(pickSrc).filter(Boolean).length;

  async function createNote() {
    const title = newTitle.trim() || "未命名笔记";
    if (creating) return;
    setCreating(true);
    try {
      const sids = Object.keys(pickSrc).filter((k) => pickSrc[k]);
      const r = (await api("/api/notes", {
        method: "POST",
        body: { title, source_ids: sids },
      })) as { note_id: string; job_id?: string; status?: string };
      toast.show(r.job_id ? "笔记已创建，AI 内容正在后台生成" : "空白笔记已创建", { variant: "success" });
      setNewTitle("");
      setPickSrc({});
      void q.refetch();
      onOpenNote(r.note_id, title);
    } catch (e) {
      toast.error((e as Error).message);
    }
    setCreating(false);
  }

  // ---------- 列表（按分类树分组，每级可展开/收起，默认全收起） ----------
  const cats: CatNode[] = (q.data as { categories?: CatNode[] } | undefined)?.categories ?? [];
  const knownCats = new Set<string>();
  (function walk(nodes: CatNode[]) {
    for (const node of nodes || []) {
      knownCats.add(node.id);
      walk(node.children ?? []);
    }
  })(cats);
  const byCat = new Map<string, NoteRow[]>();
  const uncategorized: NoteRow[] = [];
  for (const n of notes) {
    if (n.category_id && knownCats.has(n.category_id)) {
      const arr = byCat.get(n.category_id);
      if (arr) arr.push(n);
      else byCat.set(n.category_id, [n]);
    } else {
      // 未设分类，或指向已删除分类 → 兜底
      uncategorized.push(n);
    }
  }
  // 排序开关：time=更新时间倒序（API 原序），name=标题自然排序（Lecture 2 在 Lecture 10 前）
  const sortNotes = (arr: NoteRow[]) =>
    [...arr].sort((a, b) =>
      noteSort === "name"
        ? (a.title || a.id).localeCompare(b.title || b.id, undefined, { sensitivity: "base", numeric: true })
        : String(b.updated_at ?? "").localeCompare(String(a.updated_at ?? "")),
    );
  for (const arr of byCat.values()) arr.splice(0, arr.length, ...sortNotes(arr));
  uncategorized.splice(0, uncategorized.length, ...sortNotes(uncategorized));
  const catHeader = (node: CatNode, depth: number, count: number) => {
    const isOpen = !!expanded[node.id];
    return (
      <Pressable
        key={node.id}
        accessibilityRole="button"
        accessibilityLabel={`${isOpen ? "收起" : "展开"}分类 ${node.name}`}
        onPress={() => toggle(node.id)}
        style={{
          flexDirection: "row",
          alignItems: "center",
          marginTop: 10,
          marginBottom: 6,
          marginLeft: depth * 14,
          // 无三角指示：背景色区分状态（展开=surface2 抬起，收起=surface1 平）
          backgroundColor: isOpen ? c.surface2 : c.surface1,
          borderRadius: 6,
          paddingVertical: 6,
          paddingHorizontal: 8,
          gap: 6,
        }}
      >
        <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "700", flex: 1 }}>📁 {node.name}</Text>
        <Text style={{ color: c.foregroundMuted, fontSize: 12 }}>{count > 0 ? `${count} 篇` : "暂无笔记"}</Text>
      </Pressable>
    );
  };
  const renderCatTree = (nodes: CatNode[], depth: number) =>
    (nodes || []).map((node) => {
      const list = byCat.get(node.id) ?? [];
      const isOpen = !!expanded[node.id];
      return (
        <View key={node.id}>
          {catHeader(node, depth, list.length)}
          {isOpen && (
            <>
              {list.map(renderNote)}
              {renderCatTree(node.children ?? [], depth + 1)}
            </>
          )}
        </View>
      );
    });
  const renderNote = (n: NoteRow) => {
    const files = n.files ?? [];
    const isCollapsed = !expanded[n.id]; // 默认收起
    return (
      // 整卡点击=展开/收起文件（无三角指示，背景色区分状态）；点标题=主界面打开笔记
      <Pressable
        key={n.id}
        accessibilityRole="button"
        accessibilityLabel={`${isCollapsed ? "展开" : "收起"} ${n.title || n.id} 的文件列表`}
        onPress={() => toggle(n.id)}
        style={{
          backgroundColor: isCollapsed ? c.surface1 : c.surface2,
          borderRadius: 8,
          marginBottom: 6,
          borderWidth: 1,
          borderColor: c.border,
          overflow: "hidden",
        }}
      >
        <View style={{ padding: 10, gap: 2 }}>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={`打开笔记 ${n.title || n.id}`}
            onPress={() => openNote(n)}
          >
            <Text style={{ color: c.foreground, fontSize: 15, fontWeight: "600" }} numberOfLines={2}>
              {n.title || n.id}
            </Text>
          </Pressable>
          <Text style={{ color: c.foregroundMuted, fontSize: 13 }}>
            {n.updated_at ? `更新于 ${String(n.updated_at).slice(0, 16).replace("T", " ")} UTC` : ""}
            {n.source_ids?.length ? ` · ${n.source_ids.length} 个来源` : ""}
            {files.length ? ` · ${files.length} 个文件` : ""}
          </Text>
        </View>
        {!isCollapsed && files.length > 0 && (
          <View
            style={{
              borderTopWidth: 1,
              borderTopColor: c.border,
              backgroundColor: c.surface0,
              paddingVertical: 4,
            }}
          >
            {files.map((f) => (
              <Pressable
                key={f.name}
                accessibilityRole="button"
                onPress={() => void openFile(n, f)}
                style={{
                  flexDirection: "row",
                  alignItems: "center",
                  paddingVertical: 4,
                  paddingHorizontal: 10,
                  paddingLeft: 12,
                  gap: 6,
                }}
              >
                <Text style={{ fontSize: 13, width: 18 }}>{f.kind === "note" ? "📝" : fileIcon(f.name)}</Text>
                <Text
                  style={{
                    color: f.kind === "note" ? c.foreground : c.foregroundMuted,
                    fontSize: 13,
                    flex: 1,
                  }}
                  numberOfLines={1}
                >
                  {f.name}
                </Text>
                <Text style={{ color: c.foregroundMuted, fontSize: 12 }}>{fmtSize(f.size)}</Text>
              </Pressable>
            ))}
          </View>
        )}
      </Pressable>
    );
  };

  return (
    <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
      <View style={{ flexDirection: "row", alignItems: "center", marginBottom: 10, gap: 6 }}>
        <Text style={{ color: c.foreground, fontSize: 19, fontWeight: "700", flex: 1 }}>
          知识库笔记 · {notes.length}
        </Text>
        {/* 排序开关：按更新时间 / 按名称 */}
        <View style={{ flexDirection: "row", backgroundColor: c.surface2, borderRadius: 6, padding: 2 }}>
          {(["time", "name"] as const).map((s) => (
            <Pressable
              key={s}
              accessibilityRole="button"
              onPress={() => onNoteSortChange(s)}
              style={{
                borderRadius: 4,
                paddingVertical: 3,
                paddingHorizontal: 8,
                backgroundColor: noteSort === s ? c.accent : "transparent",
              }}
            >
              <Text
                style={{
                  color: noteSort === s ? c.accentForeground : c.foregroundMuted,
                  fontSize: 12,
                  fontWeight: "600",
                }}
              >
                {s === "time" ? "时间" : "名称"}
              </Text>
            </Pressable>
          ))}
        </View>
        <Pressable
          accessibilityRole="button"
          onPress={() => void q.refetch()}
          style={{ backgroundColor: c.surface2, borderRadius: 6, paddingVertical: 4, paddingHorizontal: 10 }}
        >
          <Text style={{ color: c.foreground, fontSize: 14 }}>{q.isFetching ? "…" : "刷新"}</Text>
        </Pressable>
      </View>

      {/* 新建笔记 */}
      <View style={card(c)}>
        <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600", marginBottom: 6 }}>新建笔记</Text>
        <TextInput
          value={newTitle}
          onChangeText={setNewTitle}
          placeholder="笔记标题（不选来源则建空白笔记）"
          placeholderTextColor={c.foregroundMuted}
          autoCapitalize="none"
          style={{ ...inputStyle(c), marginBottom: 6 }}
        />
        {srcs.length > 0 && (
          <>
            <View style={{ flexDirection: "row", alignItems: "center", gap: 6, marginBottom: 6 }}>
              <Text style={muted(c, 11)}>
                选择来源（可多选{pickedSrcCount ? `，已选 ${pickedSrcCount}` : ""}）
              </Text>
              <View style={{ flex: 1 }} />
              {srcs.length > 12 && (
                <Pressable accessibilityRole="button" onPress={() => setShowAllSrcs((v) => !v)}>
                  <Text style={{ color: c.accent, fontSize: 11 }}>{showAllSrcs ? "收起" : `全部 ${srcs.length} 个`}</Text>
                </Pressable>
              )}
            </View>
            <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 4, marginBottom: 6 }}>
              {visibleSrcs.map((s) => (
                <Pressable
                  key={s.id}
                  accessibilityRole="button"
                  accessibilityLabel={`选择来源：${s.title || s.id}`}
                  onPress={() => setPickSrc((m) => ({ ...m, [s.id]: !m[s.id] }))}
                  style={chipBtn(c, !!pickSrc[s.id])}
                >
                  <Text style={chipText(c, !!pickSrc[s.id])}>{sourceChipLabel(s, srcs)}</Text>
                </Pressable>
              ))}
            </View>
          </>
        )}
        <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
          <Text style={muted(c, 11)}>生成走 AI（1-2 分钟）</Text>
          <View style={{ flex: 1 }} />
          <Pressable
            accessibilityRole="button"
            disabled={creating}
            onPress={() => void createNote()}
            style={{ ...chipBtn(c, true, creating) }}
          >
            <Text style={chipText(c, true)}>{creating ? "生成中…" : "生成笔记"}</Text>
          </Pressable>
        </View>
      </View>

      {q.isLoading && <Text style={{ color: c.foregroundMuted, fontSize: 14 }}>加载中…</Text>}
      {q.isError && (
        <View style={{ backgroundColor: c.surface1, borderRadius: 8, padding: 10, borderWidth: 1, borderColor: c.statusDanger }}>
          <Text style={{ color: c.statusDanger, fontSize: 15 }}>{(q.error as Error)?.message ?? "加载失败"}</Text>
          <Text style={{ color: c.foregroundMuted, fontSize: 14, marginTop: 4 }}>
            提示：打开该面板的工作区需要是知识库仓库（含 app/mcp.py）。
          </Text>
        </View>
      )}
      {notes.length === 0 && cats.length === 0 && !q.isLoading && (
        <Text style={{ color: c.foregroundMuted, fontSize: 14 }}>
          暂无笔记。在论文雷达页点「入库」后自动生成，或用上方表单新建。
        </Text>
      )}

      {renderCatTree(cats, 0)}
      {uncategorized.length > 0 && (
        <View>
          {catHeader({ id: "__uncat__", name: "未分类" }, 0, uncategorized.length)}
          {expanded["__uncat__"] && uncategorized.map(renderNote)}
        </View>
      )}
      {fileLink.anchor}
    </ScrollView>
  );
}
