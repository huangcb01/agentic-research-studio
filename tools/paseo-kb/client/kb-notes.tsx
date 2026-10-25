/** 知识库笔记面板（侧边栏）：分类树（可折叠）+ 新建笔记。
 *  点击笔记不再在侧边栏内展开内容——改为主界面全屏（kb-note 屏幕）经内置 Markdown 预览打开。 */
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
import { card, chipBtn, chipText, inputStyle, muted, useKbApi } from "./kb-ui";

/** 侧边栏点击笔记 → 主界面全屏（屏幕标题=笔记标题；repo 供屏幕端调 API） */
export type OpenNoteFn = (noteId: string, title?: string, repo?: string) => void;

interface FileRow {
  name: string;
  size?: number;
  kind?: string;
  url?: string;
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
  const openNote = (n: NoteRow) => onOpenNote(n.id, n.title, repo ?? undefined);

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
  const openFile = (n: NoteRow, f: FileRow) => {
    if (f.kind === "note" || !f.url) {
      openNote(n);
      return;
    }
    void openExternalUrl(f.url);
  };

  // 新建笔记表单
  const [newTitle, setNewTitle] = useState("");
  const [pickSrc, setPickSrc] = useState<Record<string, boolean>>({});
  const [creating, setCreating] = useState(false);
  const srcs: Array<{ id: string; title?: string; status?: string }> =
    (srcsQ.data as { sources?: Array<{ id: string; title?: string; status?: string }> } | undefined)?.sources ?? [];

  async function createNote() {
    const title = newTitle.trim() || "未命名笔记";
    if (creating) return;
    setCreating(true);
    try {
      const sids = Object.keys(pickSrc).filter((k) => pickSrc[k]);
      const r = (await api("/api/notes", {
        method: "POST",
        body: { title, source_ids: sids },
      })) as { note_id: string };
      toast.show("笔记已生成", { variant: "success" });
      setNewTitle("");
      setPickSrc({});
      void q.refetch();
      onOpenNote(r.note_id, title, repo ?? undefined);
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
        onPress={() => toggle(node.id)}
        style={{
          flexDirection: "row",
          alignItems: "center",
          marginTop: 10,
          marginBottom: 6,
          marginLeft: depth * 14,
          backgroundColor: c.surface2,
          borderRadius: 6,
          paddingVertical: 6,
          paddingHorizontal: 8,
          gap: 6,
        }}
      >
        <Text style={{ color: c.foregroundMuted, fontSize: 12, width: 14, textAlign: "center" }}>
          {isOpen ? "▾" : "▸"}
        </Text>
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
      <View
        key={n.id}
        style={{
          backgroundColor: c.surface1,
          borderRadius: 8,
          marginBottom: 6,
          borderWidth: 1,
          borderColor: c.border,
          overflow: "hidden",
        }}
      >
        <View style={{ flexDirection: "row", alignItems: "center", padding: 10, gap: 4 }}>
          <Pressable
            accessibilityRole="button"
            hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
            onPress={() => toggle(n.id)}
          >
            <Text style={{ color: c.foregroundMuted, fontSize: 13, width: 16, textAlign: "center" }}>
              {isCollapsed ? "▸" : "▾"}
            </Text>
          </Pressable>
          <Pressable accessibilityRole="button" style={{ flex: 1 }} onPress={() => openNote(n)}>
            <Text style={{ color: c.foreground, fontSize: 15, fontWeight: "600" }} numberOfLines={2}>
              {n.title || n.id}
            </Text>
            <Text style={{ color: c.foregroundMuted, fontSize: 13, marginTop: 3 }}>
              {n.updated_at ? `更新于 ${String(n.updated_at).slice(0, 16).replace("T", " ")} UTC` : ""}
              {n.source_ids?.length ? ` · ${n.source_ids.length} 个来源` : ""}
              {files.length ? ` · ${files.length} 个文件` : ""}
            </Text>
          </Pressable>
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
                onPress={() => openFile(n, f)}
                style={{
                  flexDirection: "row",
                  alignItems: "center",
                  paddingVertical: 4,
                  paddingHorizontal: 10,
                  paddingLeft: 34,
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
      </View>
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
          <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 4, marginBottom: 6 }}>
            {srcs.slice(0, 12).map((s) => (
              <Pressable
                key={s.id}
                accessibilityRole="button"
                onPress={() => setPickSrc((m) => ({ ...m, [s.id]: !m[s.id] }))}
                style={chipBtn(c, !!pickSrc[s.id])}
              >
                <Text style={chipText(c, !!pickSrc[s.id])}>{(s.title || s.id).slice(0, 18)}</Text>
              </Pressable>
            ))}
          </View>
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
          暂无笔记。在雷达页点「入库」后自动生成，或用上方表单新建。
        </Text>
      )}

      {renderCatTree(cats, 0)}
      {uncategorized.length > 0 && (
        <View>
          {catHeader({ id: "__uncat__", name: "未分类" }, 0, uncategorized.length)}
          {expanded["__uncat__"] && uncategorized.map(renderNote)}
        </View>
      )}
    </ScrollView>
  );
}
