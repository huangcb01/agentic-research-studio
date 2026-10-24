/** 知识库笔记面板：列表 → 详情（宿主 Markdown 预览）→ Paseo 编辑器 / Web 编辑。 */
import { useQuery } from "@tanstack/react-query";
import {
  openExternalUrl,
  useRpc,
  useTabState,
  useWorkspace,
  type PluginWorkspacePanelProps,
} from "@getpaseo/plugin/client";
import { Markdown, useToast } from "@getpaseo/plugin/client/ui";
import { Pressable, ScrollView, Text, View } from "react-native";
import { z } from "zod";
import { kbNote, kbNotes } from "../shared/kb";

interface NoteRow {
  id: string;
  title?: string;
  status?: string;
  created_at?: string;
  updated_at?: string;
  source_ids?: string[];
}

// tab 持久状态：选中的笔记跨 tab 恢复 / 应用重启保留
const tabSchema = z.object({ sel: z.string().nullable().default(null) });

export function KbNotesPanel({ theme, layout, navigation, workspaceId, tab }: PluginWorkspacePanelProps) {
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

  const [tabState, setTabState] = useTabState(tab, tabSchema, { sel: null });
  const sel = tabState.sel;

  const d = useQuery({
    queryKey: ["kb-note", repo, sel],
    queryFn: () => noteRpc({ repo: repo as string, noteId: sel as string }),
    enabled: !!repo && !!sel,
    staleTime: 0,
  });

  const pad = layout.compact ? 12 : 20;
  const c = theme.colors;
  const notes = (q.data as { notes?: NoteRow[] } | undefined)?.notes ?? [];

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
            onPress={() => setTabState({ sel: null })}
            style={{ backgroundColor: c.surface2, borderRadius: 6, paddingVertical: 4, paddingHorizontal: 8 }}
          >
            <Text style={{ color: c.foreground, fontSize: 12 }}>← 笔记</Text>
          </Pressable>
          <Text style={{ color: c.foreground, fontSize: 15, fontWeight: "700", flex: 1 }} numberOfLines={2}>
            {n.title}
          </Text>
        </View>
        <View style={{ flexDirection: "row", gap: 6, marginBottom: 10, alignItems: "center", flexWrap: "wrap" }}>
          <Pressable
            accessibilityRole="button"
            onPress={() => {
              const ob = navigation?.openBrowser;
              if (ob) ob({ url: n.web_url, workspaceId });
              else void openExternalUrl(n.web_url);
            }}
            style={{ backgroundColor: c.surface2, borderRadius: 6, paddingVertical: 5, paddingHorizontal: 10 }}
          >
            <Text style={{ color: c.foreground, fontSize: 12 }}>在 Web 打开</Text>
          </Pressable>
          <Pressable
            accessibilityRole="button"
            onPress={() => void d.refetch()}
            style={{ backgroundColor: c.surface2, borderRadius: 6, paddingVertical: 5, paddingHorizontal: 10 }}
          >
            <Text style={{ color: c.foreground, fontSize: 12 }}>刷新内容</Text>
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
          <Text style={{ color: c.foregroundMuted, fontSize: 11, marginTop: 4, lineHeight: 16 }}>
            点击上面的文件链接即在本应用打开该笔记文件：Markdown 面板切到 Source 视图就是 Paseo
            编辑器，Ctrl/Cmd+S 保存。保存后回这里点「刷新内容」。
          </Text>
          <Text selectable style={{ color: c.foregroundMuted, fontSize: 11, marginTop: 4 }}>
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
          <Text style={{ color: c.statusDanger, fontSize: 13 }}>{(d.error as Error)?.message ?? "加载失败"}</Text>
        ) : (
          <Text style={{ color: c.foregroundMuted, fontSize: 13 }}>加载中…</Text>
        )}
      </View>
    );
  }

  // ---------- 列表 ----------
  return (
    <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
      <View style={{ flexDirection: "row", alignItems: "center", marginBottom: 10 }}>
        <Text style={{ color: c.foreground, fontSize: 17, fontWeight: "700", flex: 1 }}>
          知识库笔记 · {notes.length}
        </Text>
        <Pressable
          accessibilityRole="button"
          onPress={() => void q.refetch()}
          style={{ backgroundColor: c.surface2, borderRadius: 6, paddingVertical: 4, paddingHorizontal: 10 }}
        >
          <Text style={{ color: c.foreground, fontSize: 12 }}>{q.isFetching ? "…" : "刷新"}</Text>
        </Pressable>
      </View>

      {q.isLoading && <Text style={{ color: c.foregroundMuted, fontSize: 12 }}>加载中…</Text>}
      {q.isError && (
        <View style={{ backgroundColor: c.surface1, borderRadius: 8, padding: 10, borderWidth: 1, borderColor: c.statusDanger }}>
          <Text style={{ color: c.statusDanger, fontSize: 13 }}>{(q.error as Error)?.message ?? "加载失败"}</Text>
          <Text style={{ color: c.foregroundMuted, fontSize: 12, marginTop: 4 }}>
            提示：打开该面板的工作区需要是知识库仓库（含 app/mcp.py）。
          </Text>
        </View>
      )}
      {notes.length === 0 && !q.isLoading && (
        <Text style={{ color: c.foregroundMuted, fontSize: 12 }}>
          暂无笔记。在雷达页点「入库」后自动生成。
        </Text>
      )}

      {notes.map((n) => (
        <Pressable
          key={n.id}
          accessibilityRole="button"
          onPress={() => setTabState({ sel: n.id })}
          style={({ pressed }) => ({
            backgroundColor: pressed ? c.surface2 : c.surface1,
            borderRadius: 8,
            padding: 10,
            marginBottom: 6,
            borderWidth: 1,
            borderColor: c.border,
          })}
        >
          <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600" }} numberOfLines={2}>
            {n.title || n.id}
          </Text>
          <Text style={{ color: c.foregroundMuted, fontSize: 11, marginTop: 3 }}>
            {n.updated_at ? `更新于 ${String(n.updated_at).slice(0, 16).replace("T", " ")} UTC` : ""}
            {n.source_ids?.length ? ` · ${n.source_ids.length} 个来源` : ""}
          </Text>
        </Pressable>
      ))}
    </ScrollView>
  );
}
