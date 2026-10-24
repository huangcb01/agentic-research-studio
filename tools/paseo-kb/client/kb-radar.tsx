/** 知识库雷达面板：最新推荐 + TL;DR + 问答/入库/忽略 + 论文多轮追问。 */
import { useQuery } from "@tanstack/react-query";
import {
  openExternalUrl,
  useRpc,
  useWorkspace,
  type PluginSurfaceProps,
  type PluginWorkspacePanelProps,
} from "@getpaseo/plugin/client";
import { ExternalLink } from "@getpaseo/plugin/client/ui";
import { useEffect, useState } from "react";
import { Pressable, ScrollView, Text, TextInput, View } from "react-native";
import { kbFeedback, kbIngest, kbJobs, kbQa, kbRadar } from "../shared/kb";
import { Markdown } from "./markdown";

type Theme = PluginSurfaceProps["theme"];

interface RadarItem {
  id: string;
  title?: string;
  authors?: string;
  published?: string;
  url?: string;
  pdf_url?: string;
  score?: number;
  status?: string;
  ingested?: string;
  external_id?: string;
  tldr?: string;
  why_you?: string;
}
interface QaMsg {
  role: string;
  content: string;
  ts?: string;
}

function extractArxivId(it: RadarItem): string {
  if (it.external_id) return it.external_id.replace(/^arxiv:/i, "").replace(/v\d+$/, "");
  for (const u of [it.pdf_url, it.url]) {
    const m = (u || "").match(/arxiv\.org\/(?:abs|pdf)\/([0-9.]+)/);
    if (m) return m[1];
  }
  return "";
}

// ---------------- 单条推荐（含问答框） ----------------

function RadarItem({
  item,
  theme,
  repo,
  compact,
  busy,
  onIngest,
  onFeedback,
}: {
  item: RadarItem;
  theme: Theme;
  repo: string;
  compact: boolean;
  busy: boolean;
  onIngest(arxivId: string): void;
  onFeedback(status: string): void;
}) {
  const qaRpc = useRpc(kbQa);
  const [expanded, setExpanded] = useState(false);
  const [msgs, setMsgs] = useState<QaMsg[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [askText, setAskText] = useState("");
  const [thinking, setThinking] = useState(false);
  const [note, setNote] = useState("");

  const c = theme.colors;
  const done = item.ingested === "ready";
  const ignored = item.status === "ignored" || item.status === "blacklisted";
  const aid = extractArxivId(item);

  const btn = (bg: string, fg: string, disabled: boolean) =>
    ({
      backgroundColor: bg,
      borderRadius: 6,
      paddingVertical: 4,
      paddingHorizontal: 10,
      opacity: disabled ? 0.45 : 1,
    }) as const;
  const btnText = (color: string) => ({ color, fontSize: 12, fontWeight: "600" as const });

  async function toggleAsk() {
    const next = !expanded;
    setExpanded(next);
    if (next && !loaded) {
      setLoaded(true);
      try {
        const r = await qaRpc({ repo, recId: item.id });
        setMsgs(r.messages as QaMsg[]);
      } catch (e) {
        setNote((e as Error).message);
      }
    }
  }

  async function send() {
    const q = askText.trim();
    if (!q || thinking) return;
    setAskText("");
    setThinking(true);
    setNote("");
    try {
      const r = await qaRpc({ repo, recId: item.id, question: q });
      setMsgs(r.messages as QaMsg[]);
    } catch (e) {
      setNote((e as Error).message);
    }
    setThinking(false);
  }

  return (
    <View
      style={{
        backgroundColor: c.surface1,
        borderRadius: 8,
        padding: compact ? 8 : 10,
        marginBottom: 8,
        borderWidth: 1,
        borderColor: c.border,
      }}
    >
      <View style={{ flexDirection: "row", alignItems: "flex-start" }}>
        <Text style={{ color: c.accent, fontSize: 12, fontWeight: "700", marginRight: 6, marginTop: 1 }}>
          {item.score != null ? String(Math.round((item.score as number) * 10) / 10) : "—"}
        </Text>
        <View style={{ flex: 1 }}>
          {item.url ? (
            <ExternalLink href={item.url}>
              <Text style={{ color: c.foreground, fontSize: 13 }}>{item.title || "(无标题)"}</Text>
            </ExternalLink>
          ) : (
            <Text style={{ color: c.foreground, fontSize: 13 }}>{item.title || "(无标题)"}</Text>
          )}
          <Text style={{ color: c.foregroundMuted, fontSize: 11, marginTop: 2 }}>
            {[item.authors, item.published].filter(Boolean).join(" · ") || "arXiv"}
          </Text>
        </View>
      </View>
      {!!item.tldr && (
        <Text style={{ color: c.foreground, fontSize: 12, marginTop: 6, lineHeight: 18 }}>
          {item.tldr}
        </Text>
      )}
      {!!item.why_you && (
        <Text style={{ color: c.foregroundMuted, fontSize: 11, marginTop: 4, lineHeight: 16 }}>
          为什么推给你：{item.why_you}
        </Text>
      )}
      <View style={{ flexDirection: "row", gap: 6, marginTop: 8, alignItems: "center" }}>
        <Pressable accessibilityRole="button" onPress={() => void toggleAsk()} style={btn(c.surface2, c.foreground, false)}>
          <Text style={btnText(c.foreground)}>{expanded ? "收起问答" : "问答"}</Text>
        </Pressable>
        {done ? (
          <Pressable disabled style={btn(c.surface2, c.foreground, true)}>
            <Text style={btnText(c.foregroundMuted)}>已入库</Text>
          </Pressable>
        ) : busy ? (
          <Pressable disabled style={btn(c.surface2, c.foreground, true)}>
            <Text style={btnText(c.foregroundMuted)}>入库中…</Text>
          </Pressable>
        ) : (
          <Pressable
            accessibilityRole="button"
            disabled={!aid}
            onPress={() => aid && onIngest(aid)}
            style={btn(c.accent, c.accentForeground, !aid)}
          >
            <Text style={btnText(c.accentForeground)}>入库</Text>
          </Pressable>
        )}
        {ignored ? (
          <Pressable disabled style={btn(c.surface2, c.foreground, true)}>
            <Text style={btnText(c.foregroundMuted)}>已忽略</Text>
          </Pressable>
        ) : (
          <Pressable accessibilityRole="button" onPress={() => onFeedback("ignored")} style={btn(c.surface2, c.foreground, false)}>
            <Text style={btnText(c.foregroundMuted)}>忽略</Text>
          </Pressable>
        )}
        {item.pdf_url && (
          <Pressable
            accessibilityRole="button"
            onPress={() => void openExternalUrl(item.pdf_url as string)}
            style={{ marginLeft: "auto", paddingVertical: 4, paddingHorizontal: 4 }}
          >
            <Text style={{ color: c.foregroundMuted, fontSize: 11 }}>PDF ↗</Text>
          </Pressable>
        )}
      </View>
      {note ? <Text style={{ color: c.statusDanger, fontSize: 11, marginTop: 6 }}>{note}</Text> : null}

      {expanded && (
        <View
          style={{
            marginTop: 8,
            borderTopWidth: 1,
            borderTopColor: c.border,
            paddingTop: 8,
            gap: 8,
          }}
        >
          {msgs.length === 0 && !thinking && (
            <Text style={{ color: c.foregroundMuted, fontSize: 12 }}>
              针对这篇论文追问（入库后回答会引用全文片段）。
            </Text>
          )}
          {msgs.map((m, i) =>
            m.role === "user" ? (
              <View key={i} style={{ alignSelf: "flex-end", maxWidth: "85%" }}>
                <View style={{ backgroundColor: c.surface2, borderRadius: 8, padding: 8 }}>
                  <Text style={{ color: c.foreground, fontSize: 12 }}>{m.content}</Text>
                </View>
              </View>
            ) : (
              <View key={i} style={{ maxWidth: "100%" }}>
                <Markdown source={m.content} theme={theme} size={12} />
              </View>
            ),
          )}
          {thinking && (
            <Text style={{ color: c.foregroundMuted, fontSize: 12 }}>思考中…（大论文含全文检索可能 1-2 分钟）</Text>
          )}
          <View style={{ flexDirection: "row", gap: 6, alignItems: "center" }}>
            <TextInput
              value={askText}
              onChangeText={setAskText}
              onSubmitEditing={() => void send()}
              placeholder="追问这篇论文…"
              placeholderTextColor={c.foregroundMuted}
              editable={!thinking}
              style={{
                flex: 1,
                backgroundColor: c.surface2,
                borderRadius: 6,
                paddingHorizontal: 10,
                paddingVertical: 6,
                color: c.foreground,
                fontSize: 12,
              }}
            />
            <Pressable
              accessibilityRole="button"
              disabled={thinking || !askText.trim()}
              onPress={() => void send()}
              style={btn(c.accent, c.accentForeground, thinking || !askText.trim())}
            >
              <Text style={btnText(c.accentForeground)}>{thinking ? "…" : "发送"}</Text>
            </Pressable>
          </View>
        </View>
      )}
    </View>
  );
}

// ---------------- 面板 ----------------

export function KbRadarPanel({ theme, layout, workspaceId }: PluginWorkspacePanelProps) {
  const radarRpc = useRpc(kbRadar);
  const ingestRpc = useRpc(kbIngest);
  const jobsRpc = useRpc(kbJobs);
  const feedbackRpc = useRpc(kbFeedback);
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));

  const q = useQuery({
    queryKey: ["kb-radar", repo],
    queryFn: () => radarRpc({ repo: repo as string }),
    enabled: !!repo,
    refetchInterval: 60_000,
    staleTime: 30_000,
  });

  const [ingesting, setIngesting] = useState<Record<string, string>>({});
  const [toast, setToast] = useState<{ text: string; err: boolean } | null>(null);

  useEffect(() => {
    if (!toast) return;
    const t = setTimeout(() => setToast(null), 5000);
    return () => clearTimeout(t);
  }, [toast]);

  // 入库任务轮询：完成后刷新雷达（按钮自动变「已入库」，问答可引用全文）
  useEffect(() => {
    const ids = Object.values(ingesting);
    if (!ids.length || !repo) return;
    const t = setInterval(async () => {
      try {
        const { jobs } = await jobsRpc({ repo });
        let changed = false;
        for (const j of jobs as Array<Record<string, unknown>>) {
          const jid = String(j.id ?? "");
          if (!ids.includes(jid)) continue;
          const st = String(j.status ?? "");
          if (st === "done" || st === "failed") {
            setIngesting((cur) => {
              const next = { ...cur };
              for (const [rec, id] of Object.entries(cur)) if (id === jid) delete next[rec];
              return next;
            });
            setToast(
              st === "done"
                ? { text: "入库完成", err: false }
                : { text: `入库失败：${String(j.log ?? "").slice(0, 120)}`, err: true },
            );
            changed = true;
          }
        }
        if (changed) void q.refetch();
      } catch {
        // 轮询失败忽略
      }
    }, 4000);
    return () => clearInterval(t);
  }, [ingesting, repo]);

  const pad = layout.compact ? 12 : 20;
  const c = theme.colors;
  const items = (q.data as { items?: RadarItem[] } | undefined)?.items ?? [];
  const runTs = (q.data as { run?: { ts?: string } } | undefined)?.run?.ts ?? "";

  async function doIngest(recId: string, arxivId: string) {
    if (!repo) return;
    setIngesting((cur) => ({ ...cur, [recId]: "pending" }));
    setToast(null);
    try {
      const r = await ingestRpc({ repo, arxivId });
      if (r.duplicate_of) {
        setIngesting((cur) => {
          const next = { ...cur };
          delete next[recId];
          return next;
        });
        setToast({ text: `重复：${r.duplicate_of} 已存在`, err: false });
        void q.refetch();
        return;
      }
      if (r.job_id) setIngesting((cur) => ({ ...cur, [recId]: r.job_id as string }));
      setToast({ text: r.retried ? "上次入库失败，已发起重试" : "已开始入库", err: false });
    } catch (e) {
      setIngesting((cur) => {
        const next = { ...cur };
        delete next[recId];
        return next;
      });
      setToast({ text: (e as Error).message, err: true });
    }
  }

  return (
    <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
      <View style={{ flexDirection: "row", alignItems: "center", marginBottom: 10 }}>
        <Text style={{ color: c.foreground, fontSize: 17, fontWeight: "700", flex: 1 }}>
          知识库雷达 {runTs ? `· ${runTs.slice(5, 16).replace("T", " ")} UTC` : ""}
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

      {items.length === 0 && !q.isLoading && (
        <Text style={{ color: c.foregroundMuted, fontSize: 12 }}>暂无雷达结果（跑一次雷达生成）。</Text>
      )}

      {items.map((it) => (
        <RadarItem
          key={it.id}
          item={it}
          theme={theme}
          repo={repo as string}
          compact={layout.compact}
          busy={!!ingesting[it.id]}
          onIngest={(aid) => void doIngest(it.id, aid)}
          onFeedback={(status) => {
            if (!repo) return;
            void (async () => {
              try {
                await feedbackRpc({ repo, recId: it.id, status });
                void q.refetch();
              } catch (e) {
                setToast({ text: (e as Error).message, err: true });
              }
            })();
          }}
        />
      ))}

      {toast && (
        <View
          style={{
            position: "absolute",
            bottom: pad,
            left: pad,
            right: pad,
            backgroundColor: toast.err ? c.statusDanger : c.surface2,
            borderRadius: 8,
            padding: 10,
            borderWidth: 1,
            borderColor: c.border,
          }}
        >
          <Text style={{ color: toast.err ? c.surface0 : c.foreground, fontSize: 12 }}>
            {toast.text}
          </Text>
        </View>
      )}
    </ScrollView>
  );
}
