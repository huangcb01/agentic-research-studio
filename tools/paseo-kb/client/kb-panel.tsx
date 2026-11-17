import { useQuery } from "@tanstack/react-query";
import {
  useRpc,
  useWorkspace,
  type PluginWorkspacePanelProps,
} from "@getpaseo/plugin/client";
import { Pressable, ScrollView, Text, View } from "react-native";
import { kbSnapshot } from "../shared/kb";

interface DigestItem {
  title?: string;
  score?: number;
  tldr?: string;
  why_you?: string;
}
interface Digest {
  run?: { ts?: string } | null;
  items?: DigestItem[];
}
interface JobRow {
  kind?: string;
  agent?: string;
  status?: string;
  progress?: number;
  created_at?: string;
}
interface EventRow {
  actor?: string;
  action?: string;
  target?: string;
  payload?: string;
  ts?: string;
}
interface Snap {
  version: string;
  llm_mode: string;
  embed_mode: string;
  is_primary: boolean;
  service: { up: boolean; port: number; health?: Record<string, unknown> };
  counts: {
    sources: number;
    sources_by_status: Record<string, number>;
    notes: number;
    segments: number;
    categories: number;
    conflict_files: number;
  };
  latest_digest: Digest | null;
  recent_events: EventRow[];
  recent_jobs: JobRow[];
}

const STATUS_COLOR: Record<string, "statusSuccess" | "statusWarning" | "statusDanger" | "accent"> = {
  done: "statusSuccess",
  running: "accent",
  queued: "statusWarning",
  failed: "statusDanger",
};

function SectionTitle({ children, color }: { children: string; color: string }) {
  return <Text style={{ color, fontSize: 15, fontWeight: "600", marginTop: 14, marginBottom: 4 }}>{children}</Text>;
}

export function KbPanel({ theme, layout, workspaceId }: PluginWorkspacePanelProps) {
  const call = useRpc(kbSnapshot);
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));
  const q = useQuery({
    queryKey: ["kb-snapshot", repo],
    queryFn: () => call({ repo: repo as string }),
    enabled: !!repo,
    refetchInterval: 30_000,
    staleTime: 10_000,
  });

  const pad = layout.compact ? 10 : 12;
  const fg = theme.colors.foreground;
  const muted = theme.colors.foregroundMuted;
  const surface1 = theme.colors.surface1;
  const surface2 = theme.colors.surface2;
  const border = theme.colors.border;
  const s = q.data as unknown as Snap | undefined;

  const stat = (label: string, value: string | number) => (
    <View style={{ flex: 1, backgroundColor: surface1, borderRadius: 8, padding: 8, borderWidth: 1, borderColor: border, marginRight: 6 }}>
      <Text style={{ color: fg, fontSize: 18, fontWeight: "700" }}>{value}</Text>
      <Text style={{ color: muted, fontSize: 13 }}>{label}</Text>
    </View>
  );

  const line = (text: string, color = muted, size = 14) => (
    <Text style={{ color, fontSize: size, marginBottom: 3 }}>{text}</Text>
  );

  return (
    <ScrollView style={{ flex: 1, padding: pad, backgroundColor: theme.colors.surface0 }}>
      <View style={{ flexDirection: "row", alignItems: "center", marginBottom: 10 }}>
        <Text style={{ color: fg, fontSize: 19, fontWeight: "700", flex: 1 }}>
          知识库状态 {s ? `v${s.version}` : ""}
        </Text>
        <Pressable
          onPress={() => q.refetch()}
          style={{ backgroundColor: surface2, borderRadius: 6, paddingVertical: 4, paddingHorizontal: 10 }}
        >
          <Text style={{ color: fg, fontSize: 14 }}>{q.isFetching ? "…" : "刷新"}</Text>
        </Pressable>
      </View>

      {q.isLoading && line("加载中…")}
      {q.isError && (
        <View style={{ backgroundColor: surface1, borderRadius: 8, padding: 10, borderWidth: 1, borderColor: theme.colors.statusDanger }}>
          {line((q.error as Error)?.message ?? "加载失败", theme.colors.statusDanger, 15)}
          {line("提示：打开该面板的工作区需要是知识库仓库（含 app/mcp.py）。", muted)}
        </View>
      )}

      {s && (
        <>
          <View style={{ flexDirection: "row", marginBottom: 10 }}>
            {stat("来源", s.counts.sources)}
            {stat("笔记", s.counts.notes)}
            {stat("片段", s.counts.segments)}
            {stat("分类", s.counts.categories)}
          </View>

          {s.counts.conflict_files > 0 &&
            line(`⚠ ${s.counts.conflict_files} 个同步冲突文件待处理`, theme.colors.statusWarning, 15)}

          {line(
            `Web 服务：${s.service.up ? "运行中" : "未运行"}（:8000）   LLM：${s.llm_mode}   嵌入：${s.embed_mode}   ${s.is_primary ? "主节点" : "从节点"}`,
            muted,
          )}

          <SectionTitle color={fg}>最新论文雷达</SectionTitle>
          {!s.latest_digest?.items?.length && line("暂无论文雷达结果", muted)}
          {s.latest_digest?.run?.ts && line(`运行时间 ${s.latest_digest.run.ts.slice(0, 16)} (UTC)`, muted, 13)}
          {s.latest_digest?.items?.slice(0, 5).map((it, i) => (
            <View key={i} style={{ backgroundColor: surface1, borderRadius: 6, padding: 8, marginBottom: 6, borderWidth: 1, borderColor: border }}>
              <View style={{ flexDirection: "row" }}>
                <Text style={{ color: theme.colors.accent, fontSize: 14, fontWeight: "700", marginRight: 6 }}>
                  {it.score != null ? it.score.toFixed(1) : "—"}
                </Text>
                <Text style={{ color: fg, fontSize: 14, flex: 1 }}>{it.title ?? "(无标题)"}</Text>
              </View>
              {!!it.tldr && line(it.tldr.length > 90 ? `${it.tldr.slice(0, 90)}…` : it.tldr, muted, 13)}
            </View>
          ))}

          <SectionTitle color={fg}>最近任务</SectionTitle>
          {s.recent_jobs.length === 0 && line("暂无任务", muted)}
          {s.recent_jobs.slice(0, 5).map((j, i) => {
            const tone = STATUS_COLOR[j.status ?? ""] ?? "statusWarning";
            return line(
              `${j.kind ?? "?"}  ${j.status ?? "?"}${j.progress != null && j.status === "running" ? ` ${(j.progress * 100).toFixed(0)}%` : ""}${j.agent ? `  (${j.agent})` : ""}`,
              i === 0 ? theme.colors[tone] : muted,
              14,
            );
          })}

          <SectionTitle color={fg}>最近事件</SectionTitle>
          {s.recent_events.length === 0 && line("暂无事件", muted)}
          {s.recent_events.slice(0, 6).map((e, i) => {
            let payload = "";
            try {
              const p = typeof e.payload === "string" ? JSON.parse(e.payload) : e.payload;
              payload = p && typeof p === "object" ? Object.values(p).slice(0, 2).map(String).join(" ") : String(e.payload ?? "");
            } catch {
              payload = String(e.payload ?? "");
            }
            return line(
              `${(e.ts ?? "").slice(5, 16)}  ${e.action ?? "?"} → ${e.target ?? ""}${payload ? `  ${payload.slice(0, 50)}` : ""}`,
              muted,
              13,
            );
          })}
        </>
      )}
    </ScrollView>
  );
}
