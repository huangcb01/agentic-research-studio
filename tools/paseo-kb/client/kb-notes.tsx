/** 知识库笔记面板：层级树（笔记 → 目录内文件）→ 详情（宿主 Markdown 预览）→ Paseo 编辑器 / Web 编辑。 */
import { useQuery } from "@tanstack/react-query";
import {
  openExternalUrl,
  useRpc,
  useWorkspace,
  type PluginWorkspacePanelProps,
} from "@getpaseo/plugin/client";
import { Markdown, useToast } from "@getpaseo/plugin/client/ui";
import { useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { kbNote, kbNotes } from "../shared/kb";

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

export function KbNotesPanel({
  theme,
  layout,
  navigation,
  workspaceId,
  sel,
  onSelect,
}: PluginWorkspacePanelProps & { sel: string | null; onSelect: (sel: string | null) => void }) {
  const notesRpc = useRpc(kbNotes);
  const noteRpc = useRpc(kbNote);
  const toast = useToast();
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));

  const q = useQuery({
    queryKey: ["kb-notes", repo],
    queryFn: () => notesRpc({ repo: repo as string }),
    enabled: !!repo,
    refetchInterval: 120_000,
    staleTime: 30_000,
  });

  const d = useQuery({
    queryKey: ["kb-note", repo, sel],
    queryFn: () => noteRpc({ repo: repo as string, noteId: sel as string }),
    enabled: !!repo && !!sel,
    staleTime: 0,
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
      onSelect(n.id);
      return;
    }
    void openExternalUrl(f.url);
  };

  // ---------- 详情 ----------
  if (sel && d.data) {
    const n = d.data as { note_id: string; title: string; relpath: string; md: string; web_url: string };
    // 工作区文件链接：点击由宿主在文件标签打开（Markdown 面板 Source 视图 = Paseo 编辑器）
    const editorLink = `**[在 Paseo 编辑器打开 ${n.relpath}](${n.relpath})**`;
    return (
      <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
        <View style={{ flexDirection: "row", alignItems: "center", marginBottom: 8, gap: 8 }}>
          <Pressable
            accessibilityRole="button"
            onPress={() => onSelect(null)}
            style={{ backgroundColor: c.surface2, borderRadius: 6, paddingVertical: 4, paddingHorizontal: 8 }}
          >
            <Text style={{ color: c.foreground, fontSize: 14 }}>← 笔记</Text>
          </Pressable>
          <Text style={{ color: c.foreground, fontSize: 17, fontWeight: "700", flex: 1 }} numberOfLines={2}>
            {n.title}
          </Text>
        </View>
        <View style={{ flexDirection: "row", gap: 6, marginBottom: 10, alignItems: "center", flexWrap: "wrap" }}>
          <Pressable
            accessibilityRole="button"
            onPress={() => {
              const ob = navigation?.openBrowser;
              if (ob) {
                try {
                  ob({ url: n.web_url, workspaceId });
                  return;
                } catch {
                  // workspace 不可用等 → 回退系统浏览器
                }
              }
              void openExternalUrl(n.web_url);
            }}
            style={{ backgroundColor: c.surface2, borderRadius: 6, paddingVertical: 5, paddingHorizontal: 10 }}
          >
            <Text style={{ color: c.foreground, fontSize: 14 }}>在 Web 打开</Text>
          </Pressable>
          <Pressable
            accessibilityRole="button"
            onPress={() => void d.refetch()}
            style={{ backgroundColor: c.surface2, borderRadius: 6, paddingVertical: 5, paddingHorizontal: 10 }}
          >
            <Text style={{ color: c.foreground, fontSize: 14 }}>刷新内容</Text>
          </Pressable>
        </View>

        <View
          style={{
            backgroundColor: c.surface1,
            borderRadius: 8,
            padding: 10,
            marginBottom: 10,
            borderWidth: 1,
            borderColor: c.border,
          }}
        >
          <Markdown>{editorLink}</Markdown>
          <Text style={{ color: c.foregroundMuted, fontSize: 13, marginTop: 4, lineHeight: 18 }}>
            点击上面的文件链接即在本应用打开该笔记文件：Markdown 面板切到 Source 视图就是 Paseo
            编辑器，Ctrl/Cmd+S 保存。保存后回这里点「刷新内容」。
          </Text>
          <Text selectable style={{ color: c.foregroundMuted, fontSize: 13, marginTop: 4 }}>
            {n.relpath}
          </Text>
        </View>

        <Markdown>{n.md}</Markdown>
      </ScrollView>
    );
  }
  if (sel) {
    return (
      <View style={{ flex: 1, padding: pad, backgroundColor: c.surface0, alignItems: "center", justifyContent: "center" }}>
        {d.isError ? (
          <Text style={{ color: c.statusDanger, fontSize: 15 }}>{(d.error as Error)?.message ?? "加载失败"}</Text>
        ) : (
          <Text style={{ color: c.foregroundMuted, fontSize: 15 }}>加载中…</Text>
        )}
      </View>
    );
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
          <Pressable accessibilityRole="button" style={{ flex: 1 }} onPress={() => onSelect(n.id)}>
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
      <View style={{ flexDirection: "row", alignItems: "center", marginBottom: 10 }}>
        <Text style={{ color: c.foreground, fontSize: 19, fontWeight: "700", flex: 1 }}>
          知识库笔记 · {notes.length}
        </Text>
        <Pressable
          accessibilityRole="button"
          onPress={() => void q.refetch()}
          style={{ backgroundColor: c.surface2, borderRadius: 6, paddingVertical: 4, paddingHorizontal: 10 }}
        >
          <Text style={{ color: c.foreground, fontSize: 14 }}>{q.isFetching ? "…" : "刷新"}</Text>
        </Pressable>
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
          暂无笔记。在雷达页点「入库」后自动生成。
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
