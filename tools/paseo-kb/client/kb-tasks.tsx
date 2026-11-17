/** 统一后台任务面板：入库、笔记生成、雷达、体检、重建等任务共用 jobs 表。 */
import { useQuery } from "@tanstack/react-query";
import { useWorkspace, type PluginWorkspacePanelProps } from "@getpaseo/plugin/client";
import { useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { card, chipBtn, chipText, muted, useKbApi } from "./kb-ui";

type Job = {
  id?: string;
  kind?: string;
  agent?: string;
  status?: string;
  progress?: number;
  log?: string;
  created_at?: string;
  finished_at?: string;
};

const KIND_LABEL: Record<string, string> = {
  ingest: "来源入库",
  "note-generate": "笔记生成",
  radar: "论文雷达",
  lint: "知识库体检",
  rebuild: "重建索引",
  recluster: "重建分类",
  compile: "编译 Wiki",
};
const STATUS_LABEL: Record<string, string> = {
  queued: "排队中",
  running: "运行中",
  done: "已完成",
  failed: "失败",
};

export function KbTasksPanel({ theme, layout, workspaceId }: PluginWorkspacePanelProps) {
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));
  const api = useKbApi(repo);
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const c = theme.colors;
  const pad = layout.compact ? 10 : 12;
  const q = useQuery({
    queryKey: ["kb-tasks", repo],
    queryFn: () => api("/api/jobs?limit=50") as Promise<{ jobs: Job[] }>,
    enabled: !!repo,
    refetchInterval: (query) => {
      const jobs = (query.state.data as { jobs?: Job[] } | undefined)?.jobs ?? [];
      return jobs.some((j) => j.status === "queued" || j.status === "running") ? 3_000 : 15_000;
    },
  });
  const jobs = (q.data as { jobs?: Job[] } | undefined)?.jobs ?? [];

  return (
    <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
      <View style={{ flexDirection: "row", alignItems: "center", marginBottom: 10 }}>
        <Text style={{ color: c.foreground, fontSize: 19, fontWeight: "700", flex: 1 }}>后台任务</Text>
        <Pressable accessibilityRole="button" onPress={() => void q.refetch()} style={chipBtn(c)}>
          <Text style={chipText(c)}>{q.isFetching ? "…" : "刷新"}</Text>
        </Pressable>
      </View>
      {q.isError && <Text style={{ color: c.statusDanger, fontSize: 14 }}>{(q.error as Error).message}</Text>}
      {jobs.length === 0 && !q.isLoading && <Text style={muted(c)}>暂无后台任务。</Text>}
      {jobs.map((job, i) => {
        const id = String(job.id ?? i);
        const expanded = !!open[id];
        const progress = typeof job.progress === "number" ? Math.round(job.progress * 100) : null;
        const status = STATUS_LABEL[job.status ?? ""] ?? job.status ?? "未知";
        const statusColor = job.status === "failed" ? c.statusDanger : job.status === "done" ? c.statusSuccess : c.accent;
        return (
          <Pressable key={id} accessibilityRole="button" onPress={() => setOpen((s) => ({ ...s, [id]: !expanded }))} style={card(c)}>
            <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
              <Text style={{ color: c.foreground, fontSize: 14, fontWeight: "600", flex: 1 }}>
                {KIND_LABEL[job.kind ?? ""] ?? job.kind ?? job.agent ?? "任务"}
              </Text>
              <Text style={{ color: statusColor, fontSize: 13, fontWeight: "600" }}>
                {status}{progress != null && (job.status === "running" || job.status === "queued") ? ` ${progress}%` : ""}
              </Text>
            </View>
            <Text style={muted(c, 12)}>
              {job.created_at ? String(job.created_at).slice(0, 16).replace("T", " ") : ""} · {id}
            </Text>
            {expanded && <Text selectable style={{ color: c.foregroundMuted, fontSize: 12, lineHeight: 17, marginTop: 6 }}>{job.log || "（暂无日志）"}</Text>}
          </Pressable>
        );
      })}
    </ScrollView>
  );
}
