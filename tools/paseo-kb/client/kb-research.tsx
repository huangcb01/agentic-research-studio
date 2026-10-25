/** 知识库深度研究面板：发起研究 + 运行列表（状态/日志/研究笔记跳转）。 */
import { useQuery } from "@tanstack/react-query";
import { useRpc, useWorkspace, type PluginWorkspacePanelProps } from "@getpaseo/plugin/client";
import { useToast } from "@getpaseo/plugin/client/ui";
import { useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { TextInput } from "@getpaseo/plugin/client/ui";
import { chipBtn, chipText, inputStyle, muted, useKbApi } from "./kb-ui";

interface RunRow {
  id: string;
  question?: string;
  status?: string;
  created_at?: string;
  note_id?: string;
  log?: string;
  error?: string;
}

export function KbResearchPanel({
  theme,
  layout,
  workspaceId,
  onOpenNote,
}: PluginWorkspacePanelProps & { onOpenNote(noteId: string, title?: string, repo?: string): void }) {
  const toast = useToast();
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));
  const api = useKbApi(repo);

  const q = useQuery({
    queryKey: ["kb-research", repo],
    queryFn: () => api("/api/research?limit=20") as Promise<{ runs: RunRow[] }>,
    enabled: !!repo,
    staleTime: 10_000,
    refetchInterval: 15_000, // 有运行中任务时面板挂载期间每 15s 刷新状态
  });
  const runs: RunRow[] = (q.data as { runs?: RunRow[] } | undefined)?.runs ?? [];

  const [topic, setTopic] = useState("");
  const [starting, setStarting] = useState(false);
  const [openLog, setOpenLog] = useState<Record<string, boolean>>({});

  const pad = layout.compact ? 10 : 12;
  const c = theme.colors;

  async function start() {
    const t = topic.trim();
    if (!t || starting) return;
    setStarting(true);
    try {
      const r = (await api("/api/research", {
        method: "POST",
        body: { question: t },
      })) as { run_id?: string; job_id?: string };
      setTopic("");
      toast.show(`已发起深度研究（job ${String(r.job_id ?? "").slice(0, 8)}…）`, { variant: "success" });
      void q.refetch();
    } catch (e) {
      toast.error((e as Error).message);
    }
    setStarting(false);
  }

  const statusColor = (s?: string) =>
    s === "done" ? c.statusSuccess ?? c.foregroundMuted : s === "failed" ? c.statusDanger : c.foregroundMuted;

  return (
    <ScrollView
      style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}
    >
      <Text style={{ color: c.foreground, fontSize: 19, fontWeight: "700", marginBottom: 10 }}>
        深度研究
      </Text>

      <View style={{ gap: 6, marginBottom: 12 }}>
        <TextInput
          value={topic}
          onChangeText={setTopic}
          placeholder="想深入研究的问题（多轮检索 + 综合，产出研究笔记）…"
          placeholderTextColor={c.foregroundMuted}
          multiline
          numberOfLines={2}
          style={{ ...inputStyle(c), minHeight: 52 }}
        />
        <Pressable
          accessibilityRole="button"
          disabled={starting || !topic.trim()}
          onPress={() => void start()}
          style={{ ...chipBtn(c, true, starting || !topic.trim()), alignSelf: "flex-end" }}
        >
          <Text style={chipText(c, true)}>{starting ? "发起中…" : "发起研究"}</Text>
        </Pressable>
      </View>

      {q.isError && (
        <Text style={{ color: c.statusDanger, fontSize: 14 }}>{(q.error as Error)?.message}</Text>
      )}
      {runs.length === 0 && !q.isLoading && (
        <Text style={muted(c)}>还没有研究记录。深度研究 = 围绕一个问题多轮检索 + 综合，产出独立研究笔记。</Text>
      )}

      {runs.map((r) => (
        <View
          key={r.id}
          style={{
            backgroundColor: c.surface1,
            borderRadius: 8,
            borderWidth: 1,
            borderColor: c.border,
            padding: 10,
            marginBottom: 8,
          }}
        >
          <Text style={{ color: c.foreground, fontSize: 14, fontWeight: "600" }} numberOfLines={2}>
            {r.question || r.id}
          </Text>
          <View style={{ flexDirection: "row", alignItems: "center", gap: 8, marginTop: 6, flexWrap: "wrap" }}>
            <Text style={{ color: statusColor(r.status), fontSize: 13, fontWeight: "600" }}>
              {r.status === "processing" ? "运行中…" : r.status}
            </Text>
            <Text style={muted(c, 12)}>{r.created_at ? String(r.created_at).slice(0, 16).replace("T", " ") : ""}</Text>
            {r.note_id && r.status === "done" && (
              <Pressable
                accessibilityRole="button"
                onPress={() => onOpenNote(String(r.note_id), r.question, repo ?? undefined)}
                style={chipBtn(c)}
              >
                <Text style={chipText(c)}>研究笔记 ↗</Text>
              </Pressable>
            )}
            <Pressable
              accessibilityRole="button"
              onPress={() => setOpenLog((s) => ({ ...s, [r.id]: !s[r.id] }))}
              style={chipBtn(c)}
            >
              <Text style={chipText(c)}>{openLog[r.id] ? "收起日志" : "日志"}</Text>
            </Pressable>
          </View>
          {openLog[r.id] && (
            <View style={{ marginTop: 8, backgroundColor: c.surface0, borderRadius: 6, padding: 8 }}>
              <Text
                selectable
                style={{ color: c.foregroundMuted, fontSize: 12, fontFamily: "monospace", lineHeight: 16 }}
              >
                {(r.error ? `错误：${r.error}\n` : "") + (r.log || "（暂无日志）")}
              </Text>
            </View>
          )}
        </View>
      ))}
    </ScrollView>
  );
}
