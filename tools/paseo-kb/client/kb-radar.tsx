/** 知识库雷达面板：最新推荐 + TL;DR + 问答/问 agent/入库/忽略 + 论文多轮追问。 */
import { useQuery } from "@tanstack/react-query";
import {
  openExternalUrl,
  usePaseo,
  useRpc,
  useWorkspace,
  type PluginWorkspacePanelProps,
} from "@getpaseo/plugin/client";
import { Markdown, TextInput, useToast } from "@getpaseo/plugin/client/ui";
import { useEffect, useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { kbFeedback, kbIngest, kbJobs, kbQa, kbRadar } from "../shared/kb";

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
  source_id?: string;
  abstract?: string;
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

// ---------------- 问 agent：临时深读会话（Paseo agent） ----------------
// 「问 agent ↗」：带论文上下文创建一个临时 agent，对话直接在其会话 UI 里进行
// （原生多轮、工具调用透明、可读全文 185 段，面板不做桥接）。
// 优先在当前（本地）工作区内创建：workspaces.ref(workspaceId).agents.create，
// 每次点击不新建工作区；工作区不可用时才回退顶层 cwd 创建（会新建工作区）。
// 工作区目录 = KB 仓库 → 插件 agent.create 钩子自动注入 kb_* MCP（写门控由 KB .env 决定）；
// provider/mode 配置与 KB 定时任务保持一致。
const AGENT_PROVIDER = "opencode/newapi/qwen3.8-27b";

function buildAgentPrompt(it: RadarItem, history: QaMsg[]): string {
  const sid = it.source_id ?? "";
  const lines = [
    "你是论文深读问答助手。用户正在「知识库雷达」评估下面这篇论文是否值得入库细读，现在开这个会话向你深度追问（多轮对话，「它的方法」「这个模型」等指代本文）。",
    "",
    "## 论文信息",
    `TITLE: ${it.title ?? ""}`,
    `AUTHORS: ${it.authors ?? ""}`,
    `ARXIV_ID: ${extractArxivId(it)}`,
    `INGESTED: ${sid ? `已入库（source_id=${sid}），全文已切段入库` : "未入库（只有标题与摘要）"}`,
    `ABSTRACT: ${(it.abstract ?? "").slice(0, 1200)}`,
    "",
    "## 依据规则",
    sid
      ? `- 工作目录是知识库仓库。全文切段存于 segments 表（按 source_id 查，seq 为段号，0 起）；结构化笔记在 data/notes/（带逐段锚点）。检索用 MCP 工具 kb_search / kb_read_segment / kb_read_note，或直接 uv run python 查库（from app.core import db; db.init_db()）。回答引用段号（如 #12）与关键原句。`
      : `- 只能依据上面的标题与摘要；可补充通用背景知识但必须标注「（背景知识）」；依据不足就明说，禁止编造论文内容。`,
    "中文回答，简洁直接，先给结论再给依据。",
  ];
  if (history.length) {
    lines.push("", "## 面板内已有的问答（与之保持连贯）");
    for (const m of history.slice(-6)) lines.push(`${m.role === "user" ? "用户" : "助手"}: ${m.content}`);
  }
  lines.push(
    "",
    "现在开始：用 2-3 句给出这篇论文的深读导览（方法一句话 + 最值得追问的一个问题），然后等用户追问。",
  );
  return lines.join("\n");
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
  navigation,
  workspaceId,
}: {
  item: RadarItem;
  theme: PluginWorkspacePanelProps["theme"];
  repo: string;
  compact: boolean;
  busy: boolean;
  onIngest(arxivId: string): void;
  onFeedback(status: string): void;
  navigation?: PluginWorkspacePanelProps["navigation"];
  workspaceId: string;
}) {
  // 外部链接优先开 Paseo 内嵌浏览器（工作区浏览器标签，Electron 宿主），
  // 不可用（手机/Web 宿主）或失败时回退系统浏览器。
  function openUrl(url: string) {
    const ob = navigation?.openBrowser;
    if (ob) {
      try {
        ob({ url, workspaceId });
        return;
      } catch {
        // workspace 不可用等 → 回退
      }
    }
    void openExternalUrl(url);
  }
  const qaRpc = useRpc(kbQa);
  const toast = useToast();
  const paseo = usePaseo();
  const [expanded, setExpanded] = useState(false);
  const [msgs, setMsgs] = useState<QaMsg[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [askText, setAskText] = useState("");
  const [thinking, setThinking] = useState(false);
  const [agentBusy, setAgentBusy] = useState(false);

  const c = theme.colors;
  const done = item.ingested === "ready";
  const ignored = item.status === "ignored" || item.status === "blacklisted";
  const aid = extractArxivId(item);

  const btn = (disabled: boolean) =>
    ({
      backgroundColor: c.surface2,
      borderRadius: 6,
      paddingVertical: 4,
      paddingHorizontal: 10,
      opacity: disabled ? 0.45 : 1,
    }) as const;
  const btnText = (color: string) => ({ color, fontSize: 14, fontWeight: "600" as const });

  async function toggleAsk() {
    const next = !expanded;
    setExpanded(next);
    if (next && !loaded) {
      setLoaded(true);
      try {
        const r = await qaRpc({ repo, recId: item.id });
        setMsgs(r.messages as QaMsg[]);
      } catch (e) {
        toast.error((e as Error).message);
      }
    }
  }

  async function send() {
    const q = askText.trim();
    if (!q || thinking) return;
    setAskText("");
    setThinking(true);
    try {
      const r = await qaRpc({ repo, recId: item.id, question: q });
      setMsgs(r.messages as QaMsg[]);
    } catch (e) {
      toast.error((e as Error).message);
    }
    setThinking(false);
  }

  // 「问 agent ↗」：创建临时深读 agent 并打开其会话；后续对话全部在 agent UI 内进行。
  async function askAgent() {
    if (agentBusy) return;
    setAgentBusy(true);
    try {
      // 面板内已有问答历史带上，保证两个入口之间上下文连贯
      let hist = msgs;
      if (!loaded) {
        try {
          hist = ((await qaRpc({ repo, recId: item.id })).messages ?? []) as QaMsg[];
        } catch {
          hist = [];
        }
      }
      const opts = {
        config: {
          provider: AGENT_PROVIDER,
          modeId: "build",
          thinkingOptionId: "xhigh",
          featureValues: { auto_accept: true },
        },
        title: `论文问答 · ${(item.title ?? "无标题").slice(0, 40)}`,
        labels: { kb: "paper-qa" },
        prompt: buildAgentPrompt(item, hist),
      };
      // 顶层 create({cwd}) 每次都会新建工作区；优先挂进当前（本地）工作区，
      // 仅当该工作区不可用时才回退 cwd 创建。
      const createTopLevel = () => paseo.agents.create({ ...opts, cwd: repo });
      const handle = workspaceId
        ? await paseo.workspaces
            .ref(workspaceId)
            .agents.create(opts)
            .catch(() => createTopLevel())
        : await createTopLevel();
      navigation?.openAgent?.({ agentId: handle.id });
      toast.show("深读 agent 已启动，导览将出现在该会话中", { variant: "success" });
    } catch (e) {
      toast.error(`创建 agent 失败：${(e as Error).message}`);
    }
    setAgentBusy(false);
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
        <Text style={{ color: c.accent, fontSize: 14, fontWeight: "700", marginRight: 6, marginTop: 1 }}>
          {item.score != null ? String(Math.round((item.score as number) * 10) / 10) : "—"}
        </Text>
        <View style={{ flex: 1 }}>
          {item.url ? (
            <Pressable accessibilityRole="button" onPress={() => openUrl(item.url as string)}>
              <Text style={{ color: c.accent, fontSize: 15, textDecorationLine: "underline" }}>
                {item.title || "(无标题)"}
              </Text>
            </Pressable>
          ) : (
            <Text style={{ color: c.foreground, fontSize: 15 }}>{item.title || "(无标题)"}</Text>
          )}
          <Text style={{ color: c.foregroundMuted, fontSize: 13, marginTop: 2 }}>
            {[item.authors, item.published].filter(Boolean).join(" · ") || "arXiv"}
          </Text>
        </View>
      </View>
      {!!item.tldr && (
        <Text style={{ color: c.foreground, fontSize: 14, marginTop: 6, lineHeight: 20 }}>
          {item.tldr}
        </Text>
      )}
      {!!item.why_you && (
        <Text style={{ color: c.foregroundMuted, fontSize: 13, marginTop: 4, lineHeight: 18 }}>
          为什么推给你：{item.why_you}
        </Text>
      )}
      <View style={{ flexDirection: "row", gap: 6, marginTop: 8, alignItems: "center", flexWrap: "wrap" }}>
        <Pressable accessibilityRole="button" onPress={() => void toggleAsk()} style={btn(false)}>
          <Text style={btnText(c.foreground)}>{expanded ? "收起问答" : "问答"}</Text>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          disabled={agentBusy}
          onPress={() => void askAgent()}
          style={btn(agentBusy)}
        >
          <Text style={btnText(c.foreground)}>{agentBusy ? "启动中…" : "问 agent ↗"}</Text>
        </Pressable>
        {done ? (
          <Pressable disabled style={btn(true)}>
            <Text style={btnText(c.foregroundMuted)}>已入库</Text>
          </Pressable>
        ) : busy ? (
          <Pressable disabled style={btn(true)}>
            <Text style={btnText(c.foregroundMuted)}>入库中…</Text>
          </Pressable>
        ) : (
          <Pressable
            accessibilityRole="button"
            disabled={!aid}
            onPress={() => aid && onIngest(aid)}
            style={{ ...btn(!aid), backgroundColor: c.accent }}
          >
            <Text style={btnText(c.accentForeground)}>入库</Text>
          </Pressable>
        )}
        {ignored ? (
          <Pressable disabled style={btn(true)}>
            <Text style={btnText(c.foregroundMuted)}>已忽略</Text>
          </Pressable>
        ) : (
          <Pressable accessibilityRole="button" onPress={() => onFeedback("ignored")} style={btn(false)}>
            <Text style={btnText(c.foregroundMuted)}>忽略</Text>
          </Pressable>
        )}
        {aid && (
          <Pressable
            accessibilityRole="button"
            onPress={() => openUrl(`https://arxiv.org/html/${aid}`)}
            style={{ ...btn(false), marginLeft: "auto" }}
          >
            <Text style={btnText(c.foreground)}>HTML</Text>
          </Pressable>
        )}
        {item.pdf_url && (
          <Pressable
            accessibilityRole="button"
            onPress={() => void openExternalUrl(item.pdf_url as string)}
            style={{ marginLeft: aid ? undefined : "auto", paddingVertical: 4, paddingHorizontal: 4 }}
          >
            {/* Paseo 内置浏览器无法渲染 PDF（webview 无内联 PDF 查看器，见上游 issue #1956，
                实测 arXiv PDF 开在内置浏览器为空白页）→ PDF 固定走系统浏览器 */}
            <Text style={{ color: c.foregroundMuted, fontSize: 13 }}>PDF ↗</Text>
          </Pressable>
        )}
      </View>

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
            <Text style={{ color: c.foregroundMuted, fontSize: 14 }}>
              针对这篇论文追问（入库后回答会引用全文片段）。
            </Text>
          )}
          {msgs.map((m, i) =>
            m.role === "user" ? (
              <View key={i} style={{ alignSelf: "flex-end", maxWidth: "85%" }}>
                <View style={{ backgroundColor: c.surface2, borderRadius: 8, padding: 8 }}>
                  <Text style={{ color: c.foreground, fontSize: 14 }}>{m.content}</Text>
                </View>
              </View>
            ) : (
              <View key={i} style={{ backgroundColor: c.surface2, borderRadius: 8, padding: 10 }}>
                <Markdown>{m.content}</Markdown>
              </View>
            ),
          )}
          {thinking && (
            <Text style={{ color: c.foregroundMuted, fontSize: 14 }}>思考中…（大论文含全文检索可能 1-2 分钟）</Text>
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
                fontSize: 14,
              }}
            />
            <Pressable
              accessibilityRole="button"
              disabled={thinking || !askText.trim()}
              onPress={() => void send()}
              style={{ ...btn(thinking || !askText.trim()), backgroundColor: c.accent }}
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

export function KbRadarPanel({ theme, layout, navigation, workspaceId }: PluginWorkspacePanelProps) {
  const radarRpc = useRpc(kbRadar);
  const ingestRpc = useRpc(kbIngest);
  const jobsRpc = useRpc(kbJobs);
  const feedbackRpc = useRpc(kbFeedback);
  const toast = useToast();
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));

  const q = useQuery({
    queryKey: ["kb-radar", repo],
    queryFn: () => radarRpc({ repo: repo as string }),
    enabled: !!repo,
    refetchInterval: 60_000,
    staleTime: 30_000,
  });

  const [ingesting, setIngesting] = useState<Record<string, string>>({});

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
            if (st === "done") toast.show("入库完成", { variant: "success" });
            else toast.error(`入库失败：${String(j.log ?? "").slice(0, 120)}`);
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

  const pad = layout.compact ? 10 : 12;
  const c = theme.colors;
  const items = (q.data as { items?: RadarItem[] } | undefined)?.items ?? [];
  const runTs = (q.data as { run?: { ts?: string } } | undefined)?.run?.ts ?? "";

  async function doIngest(recId: string, arxivId: string) {
    if (!repo) return;
    setIngesting((cur) => ({ ...cur, [recId]: "pending" }));
    try {
      const r = await ingestRpc({ repo, arxivId });
      if (r.duplicate_of) {
        setIngesting((cur) => {
          const next = { ...cur };
          delete next[recId];
          return next;
        });
        toast.show(`重复：${r.duplicate_of} 已存在`);
        void q.refetch();
        return;
      }
      if (r.job_id) setIngesting((cur) => ({ ...cur, [recId]: r.job_id as string }));
      toast.show(r.retried ? "上次入库失败，已发起重试" : "已开始入库", { variant: "success" });
    } catch (e) {
      setIngesting((cur) => {
        const next = { ...cur };
        delete next[recId];
        return next;
      });
      toast.error((e as Error).message);
    }
  }

  return (
    <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
      <View style={{ flexDirection: "row", alignItems: "center", marginBottom: 10 }}>
        <Text style={{ color: c.foreground, fontSize: 19, fontWeight: "700", flex: 1 }}>
          知识库雷达 {runTs ? `· ${runTs.slice(5, 16).replace("T", " ")} UTC` : ""}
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

      {items.length === 0 && !q.isLoading && (
        <Text style={{ color: c.foregroundMuted, fontSize: 14 }}>暂无雷达结果（跑一次雷达生成）。</Text>
      )}

      {items.map((it) => (
        <RadarItem
          key={it.id}
          item={it}
          theme={theme}
          repo={repo as string}
          compact={layout.compact}
          busy={!!ingesting[it.id]}
          navigation={navigation}
          workspaceId={workspaceId}
          onIngest={(aid) => void doIngest(it.id, aid)}
          onFeedback={(status) => {
            if (!repo) return;
            void (async () => {
              try {
                await feedbackRpc({ repo, recId: it.id, status });
                void q.refetch();
              } catch (e) {
                toast.error((e as Error).message);
              }
            })();
          }}
        />
      ))}
    </ScrollView>
  );
}
