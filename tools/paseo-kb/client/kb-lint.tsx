/** 知识库体检面板：立即体检 + 问题列表（过滤/忽略）。 */
import { useQuery } from "@tanstack/react-query";
import { useWorkspace, type PluginWorkspacePanelProps } from "@getpaseo/plugin/client";
import { useToast } from "@getpaseo/plugin/client/ui";
import { useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { chipBtn, chipText, muted, useKbApi } from "./kb-ui";

interface IssueRow {
  id: string;
  kind?: string;
  severity?: string;
  target_kind?: string;
  target_id?: string;
  detail?: string;
  status?: string;
  ts?: string;
}

const FILTERS = [
  { key: "open", label: "待处理" },
  { key: "ignored", label: "已忽略" },
  { key: "all", label: "全部" },
] as const;

// lint kind → 中文标签（回归：dup-suspect 等 LLM kind 也要有可读标签，未知 kind 回退原文）
const KIND_LABELS: Record<string, string> = {
  "dead-anchor": "死锚点",
  "orphan-note": "孤儿笔记",
  "empty-section": "空节",
  "stale-index": "索引过期",
  duplicate: "重复",
  "dup-suspect": "疑似重复",
  contradiction: "矛盾",
};

export function KbLintPanel({ theme, layout, workspaceId }: PluginWorkspacePanelProps) {
  const toast = useToast();
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));
  const api = useKbApi(repo);
  const [filter, setFilter] = useState<string>("open");
  const [running, setRunning] = useState(false);

  const q = useQuery({
    queryKey: ["kb-lint", repo, filter],
    queryFn: () => api(`/api/lint/issues?status=${filter}`) as Promise<{ issues: IssueRow[] }>,
    enabled: !!repo,
    staleTime: 30_000,
  });
  const issues: IssueRow[] = (q.data as { issues?: IssueRow[] } | undefined)?.issues ?? [];

  const pad = layout.compact ? 10 : 12;
  const c = theme.colors;

  async function doRun() {
    setRunning(true);
    try {
      await api("/api/lint/run", { method: "POST" });
      toast.show("体检已发起，稍后刷新查看", { variant: "success" });
      setTimeout(() => void q.refetch(), 15_000);
    } catch (e) {
      toast.error((e as Error).message);
    }
    setRunning(false);
  }

  async function doIgnore(iid: string) {
    try {
      await api(`/api/lint/issues/${encodeURIComponent(iid)}/ignore`, { method: "POST" });
      void q.refetch();
    } catch (e) {
      toast.error((e as Error).message);
    }
  }

  return (
    <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
      <View style={{ flexDirection: "row", alignItems: "center", gap: 8, marginBottom: 10 }}>
        <Text style={{ color: c.foreground, fontSize: 19, fontWeight: "700", flex: 1 }}>体检</Text>
        <Pressable
          accessibilityRole="button"
          disabled={running}
          onPress={() => void doRun()}
          style={{ ...chipBtn(c, true, running) }}
        >
          <Text style={chipText(c, true)}>{running ? "…" : "立即体检"}</Text>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          onPress={() => void q.refetch()}
          style={chipBtn(c)}
        >
          <Text style={chipText(c)}>{q.isFetching ? "…" : "刷新"}</Text>
        </Pressable>
      </View>

      <View style={{ flexDirection: "row", gap: 6, marginBottom: 12 }}>
        {FILTERS.map((f) => (
          <Pressable
            key={f.key}
            accessibilityRole="button"
            onPress={() => setFilter(f.key)}
            style={chipBtn(c, filter === f.key)}
          >
            <Text style={chipText(c, filter === f.key)}>{f.label}</Text>
          </Pressable>
        ))}
      </View>

      {q.isError && <Text style={{ color: c.statusDanger, fontSize: 14 }}>{(q.error as Error)?.message}</Text>}
      {issues.length === 0 && !q.isLoading && (
        <Text style={muted(c)}>{filter === "open" ? "没有待处理的问题 ✓" : "没有记录"}</Text>
      )}

      {issues.map((it) => (
        <View
          key={it.id}
          style={{
            backgroundColor: c.surface1,
            borderRadius: 8,
            borderWidth: 1,
            borderColor: it.severity === "error" ? c.statusDanger : c.border,
            padding: 10,
            marginBottom: 8,
          }}
        >
          <View style={{ flexDirection: "row", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <Text
              style={{
                color: it.severity === "error" ? c.statusDanger : c.foregroundMuted,
                fontSize: 13,
                fontWeight: "700",
              }}
            >
              {KIND_LABELS[it.kind ?? ""] ?? it.kind ?? "issue"}
            </Text>
            <Text style={muted(c, 12)}>
              {[it.target_kind, it.target_id].filter(Boolean).join(": ")}
            </Text>
            <Text style={{ color: c.foregroundMuted, fontSize: 12, marginLeft: "auto" }}>
              {it.ts ? String(it.ts).slice(0, 16).replace("T", " ") : ""}
            </Text>
          </View>
          {!!it.detail && <Text style={{ color: c.foreground, fontSize: 13, marginTop: 6 }}>{it.detail}</Text>}
          {it.status === "open" && (
            <View style={{ marginTop: 8, alignItems: "flex-end" }}>
              <Pressable accessibilityRole="button" onPress={() => void doIgnore(it.id)} style={chipBtn(c)}>
                <Text style={chipText(c)}>忽略</Text>
              </Pressable>
            </View>
          )}
        </View>
      ))}
    </ScrollView>
  );
}
