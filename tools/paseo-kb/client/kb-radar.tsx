/** 论文雷达面板：最新推荐 + TL;DR + 问答/问 agent/入库/忽略 + 论文多轮追问
 *  + 版本更新 + 兴趣画像 + 立即运行 + 运行历史。 */
import { useQuery } from "@tanstack/react-query";
import {
  openExternalUrl,
  usePaseo,
  useRpc,
  useWorkspace,
  type PluginWorkspacePanelProps,
} from "@getpaseo/plugin/client";
import { TextInput, useToast } from "@getpaseo/plugin/client/ui";
import { useEffect, useState } from "react";
import { Image, Pressable, ScrollView, Text, View } from "react-native";
import { kbFeedback, kbFilePath, kbIngest, kbJobs, kbQa, kbRadar, kbWebBase } from "../shared/kb";
import { useFileLinkPress } from "./kb-file";
import { KbMarkdown } from "./kb-markdown";
import { card, chipBtn, chipText, inputStyle, muted, useKbApi } from "./kb-ui";

interface RadarItem {
  id: string;
  title?: string;
  authors?: string;
  published?: string;
  url?: string;
  preview_data_url?: string;
  main?: boolean;
  method?: boolean;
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

interface FigureItem {
  kind?: string;
  page?: number;
  caption?: string;
  filename?: string;
  url?: string;
  width?: number;
  height?: number;
  preview_data_url?: string;
  main?: boolean;
  method?: boolean;
}

interface FigureState {
  status: string;
  items?: FigureItem[];
  error?: string;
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
// provider/mode 配置与 KB 定时任务保持一致（Antigravity Gemini 4 Neon）。
const AGENT_PROVIDER = "antigravity/gemini-4-neon";

function buildAgentPrompt(it: RadarItem, history: QaMsg[]): string {
  const sid = it.source_id ?? "";
  const aid = extractArxivId(it);
  const absUrl = aid ? `https://arxiv.org/abs/${aid}` : (it.url ?? "");
  const htmlUrl = aid ? `https://arxiv.org/html/${aid}` : "";
  const pdfUrl = it.pdf_url ?? (aid ? `https://arxiv.org/pdf/${aid}` : "");
  const lines = [
    "你是论文深读问答助手。用户正在「论文雷达」评估下面这篇论文是否值得入库细读，现在开这个会话向你深度追问（多轮对话，「它的方法」「这个模型」等指代本文）。",
    "",
    "## 论文信息",
    `TITLE: ${it.title ?? ""}`,
    `AUTHORS: ${it.authors ?? ""}`,
    `ARXIV_ID: ${aid}`,
    `ABSTRACT_PAGE: ${absUrl}`,
    `HTML: ${htmlUrl}`,
    `PDF: ${pdfUrl}`,
    "阅读优先级：先用 HTML 阅读正文和图注；需要确认版式、公式或下载原文时使用 PDF；abstract 页面用于核对元数据和引用。",
    `INGESTED: ${sid ? `已入库（source_id=${sid}），全文已切段入库` : "未入库（本地尚无全文缓存）"}`,
    `ABSTRACT: ${(it.abstract ?? "").slice(0, 1200)}`,
    "",
    "## 依据规则",
    sid
      ? `- 工作目录是知识库仓库。全文切段存于 segments 表（按 source_id 查，seq 为段号，0 起）；结构化笔记在 data/notes/（带逐段锚点）。检索用 MCP 工具 kb_search / kb_read_segment / kb_read_note，或直接 uv run python 查库（from app.core import db; db.init_db()）。回答引用段号（如 #12）与关键原句。`
      : `- 先尝试通过上面的 HTML 或 PDF 链接读取论文正文、方法和图表；能访问到的内容要说明来源（HTML/PDF）。如果当前 agent 没有可用的网络/浏览工具，再退回标题与摘要。摘要或外部正文都没有覆盖的内容不得编造；通用背景知识必须标注「（背景知识）」；依据不足就明说。`,
    "中文回答，简洁直接，先给结论再给依据。",
  ];
  if (history.length) {
    lines.push("", "## 面板内已有的问答（与之保持连贯）");
    for (const m of history.slice(-6)) lines.push(`${m.role === "user" ? "用户" : "助手"}: ${m.content}`);
  }
  lines.push(
    "",
    "现在开始：按上面的依据规则，详细介绍这篇论文（涵盖研究问题与动机、核心方法与关键设计、主要实验与结论、局限性与价值，以及最值得继续追问的 1-2 个问题），然后等用户追问。",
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
  feedbackStatus,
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
  feedbackStatus?: string;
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
  const webBaseRpc = useRpc(kbWebBase);
  const filePathRpc = useRpc(kbFilePath);
  const api = useKbApi(repo);
  const toast = useToast();
  const paseo = usePaseo();
  const fileLink = useFileLinkPress();
  const [expanded, setExpanded] = useState(false);
  const [msgs, setMsgs] = useState<QaMsg[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [askText, setAskText] = useState("");
  const [thinking, setThinking] = useState(false);
  const [agentBusy, setAgentBusy] = useState(false);
  const [figuresOpen, setFiguresOpen] = useState(false);
  const [figureState, setFigureState] = useState<FigureState | null>(null);
  const [figureData, setFigureData] = useState<Record<string, string>>({});
  // 图所在的磁盘目录（文件链接用）：桌面端据此用 Paseo 内置图片面板打开原图
  const [figureDir, setFigureDir] = useState<string | null>(null);
  const [figureWidth, setFigureWidth] = useState(0);
  const [figureIndex, setFigureIndex] = useState(0);
  // 论文 PDF 首次打开要等 KB 服务下载
  const [pdfBusy, setPdfBusy] = useState(false);

  const c = theme.colors;
  const done = item.ingested === "ready";
  const visibleStatus = feedbackStatus ?? item.status;
  const ignored = visibleStatus === "ignored" || visibleStatus === "blacklisted";
  const aid = extractArxivId(item);
  const currentFigure = figureState?.items?.[figureIndex];

  const btn = (disabled: boolean) =>
    ({
      backgroundColor: c.surface2,
      borderRadius: 6,
      paddingVertical: 4,
      paddingHorizontal: 10,
      opacity: disabled ? 0.45 : 1,
    }) as const;
  const btnText = (color: string) => ({ color, fontSize: 14, fontWeight: "600" as const });

  async function openFigure(fig: FigureItem) {
    // 桌面端优先用 Paseo 内置图片面板（文件标签页，可缩放）；
    // 拿不到磁盘目录或宿主没接住 → 回退到工作区浏览器标签
    if (figureDir && fig.filename && (await fileLink.press(`${figureDir}/${fig.filename}`))) return;
    const uri = fig.filename ? figureData[fig.filename] : "";
    const browser = navigation?.openBrowser;
    if (!uri || !browser) return;
    const caption = (fig.caption || "论文图").replace(/[<&>"']/g, "");
    const html = `<!doctype html><meta charset="utf-8"><title>${caption}</title><style>body{margin:0;padding:24px;background:#fff;color:#222;font-family:system-ui,sans-serif}img{display:block;max-width:100%;height:auto;margin:0 auto 16px}p{max-width:1000px;margin:0 auto;line-height:1.5}</style><img src="${uri}"/><p>${caption}</p>`;
    try {
      const { base } = await webBaseRpc({ repo });
      const imageUrl = fig.url ? `${base}${fig.url}` : `${base}/api/digest/${encodeURIComponent(item.id)}/figures/file/${encodeURIComponent(fig.filename as string)}`;
      browser({ url: imageUrl, workspaceId });
    } catch {
      toast.show("无法在当前主窗口打开图片", { variant: "error" });
    }
  }

  // 论文 PDF：内置浏览器标签渲染不了 PDF，所以用文件标签页里的 PDF 面板。
  // 已入库 = 来源原件；未入库 = KB 服务按需下载到缓存（首次要等下载）。
  // 拿不到本地文件（下载失败等）或不在桌面端 → 系统浏览器。
  async function openPaperPdf() {
    const url = item.pdf_url as string;
    if (pdfBusy) return;
    if (!fileLink.supported) {
      void openExternalUrl(url);
      return;
    }
    setPdfBusy(true);
    let local: string | null = null;
    let opened = false;
    try {
      local = (await filePathRpc({ kind: "paper-pdf", repo, recId: item.id })).path;
      opened = !!local && (await fileLink.press(local));
    } catch {
      local = null;
    }
    setPdfBusy(false);
    if (opened) return;
    if (!local) toast.show("拿不到 PDF 的本地副本，已改用系统浏览器打开", { variant: "error" });
    void openExternalUrl(url);
  }

  async function loadFigures() {
    try {
      const data = (await api(`/api/digest/${encodeURIComponent(item.id)}/figures`)) as FigureState;
      const initialData: Record<string, string> = {};
      for (const fig of data.items ?? []) {
        if (fig.filename && fig.preview_data_url) initialData[fig.filename] = fig.preview_data_url;
      }
      if (Object.keys(initialData).length) setFigureData((cur) => ({ ...initialData, ...cur }));
      setFigureState({ status: data.status ?? "error", items: data.items ?? [], error: data.error });
      setFigureDir(null);
      if (data.status === "ready" && data.items?.length) {
        filePathRpc({ kind: "figure-dir", repo, recId: item.id })
          .then((r) => setFigureDir(r.path))
          .catch(() => setFigureDir(null));
      }
    } catch (e) {
      setFigureState({ status: "error", items: [], error: (e as Error).message });
    }
  }

  useEffect(() => {
    if (!figuresOpen || figureState?.status !== "processing") return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      if (stopped) return;
      await loadFigures();
      if (!stopped) timer = setTimeout(poll, 2000);
    };
    timer = setTimeout(poll, 2000);
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, [figuresOpen, figureState?.status]);

  useEffect(() => {
    if (!figuresOpen || figureState?.status !== "ready") return;
    let stopped = false;
    void Promise.all(
      (figureState.items ?? []).filter((x) => x.filename && !figureData[x.filename]).map(async (fig) => {
        try {
          const data = (await api(
            `/api/digest/${encodeURIComponent(item.id)}/figures/data/${encodeURIComponent(fig.filename as string)}`,
          )) as { data_url?: string };
          if (!stopped && data.data_url) setFigureData((cur) => ({ ...cur, [fig.filename as string]: data.data_url as string }));
        } catch {
          // 单张图加载失败不影响其余候选图。
        }
      }),
    );
    return () => {
      stopped = true;
    };
  }, [figuresOpen, figureState?.status, figureState?.items, api, item.id]);

  useEffect(() => {
    setFigureIndex(0);
  }, [item.id, figureState?.status]);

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
          modeId: "full-access",
          thinkingOptionId: "high",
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
        <Pressable
          accessibilityRole="button"
          onPress={() => {
            const next = !figuresOpen;
            setFiguresOpen(next);
            if (next) {
              // 每次重新展开都重新读取服务端状态，避免保留上一次卡住的 processing。
              setFigureState(null);
              setFigureData({});
              void loadFigures();
            }
          }}
          style={btn(false)}
        >
          <Text style={btnText(c.foreground)}>{figuresOpen ? "收起图" : "图"}</Text>
        </Pressable>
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
            disabled={pdfBusy}
            onPress={() => void openPaperPdf()}
            style={{
              marginLeft: aid ? undefined : "auto",
              paddingVertical: 4,
              paddingHorizontal: 4,
              opacity: pdfBusy ? 0.45 : 1,
            }}
          >
            {/* 内置浏览器标签渲染不了 PDF（arXiv PDF 开在里面是空白页，见上游 issue #1956）
                → 桌面端用文件标签页里的 PDF 面板 */}
            <Text style={{ color: c.foregroundMuted, fontSize: 13 }}>{pdfBusy ? "PDF …" : "PDF"}</Text>
          </Pressable>
        )}
      </View>

      {figuresOpen && (
        <View style={{ marginTop: 8, borderTopWidth: 1, borderTopColor: c.border, paddingTop: 8 }}>
          {figureState?.status === "processing" && (
            <Text style={{ color: c.foregroundMuted, fontSize: 13 }}>论文图正在后台准备，完成后会自动显示…</Text>
          )}
          {figureState?.status === "error" && (
            <Text style={{ color: c.statusDanger, fontSize: 13 }}>{figureState.error || "论文图提取失败"}</Text>
          )}
          {figureState?.status === "ready" && !figureState.items?.length && (
            <Text style={{ color: c.foregroundMuted, fontSize: 13 }}>PDF 中未找到可提取的候选图。</Text>
          )}
          {!!figureState?.items?.length && (
            <View onLayout={(e) => setFigureWidth(Math.round(e.nativeEvent.layout.width))}>
            <ScrollView
              horizontal
              pagingEnabled
              showsHorizontalScrollIndicator={false}
              scrollEventThrottle={16}
              style={{
                height: Math.max(
                  230,
                    Math.max(
                      180,
                      Math.min(
                        420,
                        (figureWidth || 280) *
                          ((figureState.items?.[figureIndex]?.height || 3) /
                            (figureState.items?.[figureIndex]?.width || 4)),
                      ),
                    ),
                ),
              }}
              onMomentumScrollEnd={(e) => {
                const width = figureWidth || 280;
                setFigureIndex(Math.max(0, Math.min((figureState.items?.length ?? 1) - 1, Math.round(e.nativeEvent.contentOffset.x / width))));
              }}
              onScroll={(e) => {
                const width = figureWidth || 280;
                setFigureIndex(Math.max(0, Math.min((figureState.items?.length ?? 1) - 1, Math.round(e.nativeEvent.contentOffset.x / width))));
              }}
            >
              {figureState.items.map((fig, i) => (
                <View key={`${fig.filename}-${i}`} style={{ width: figureWidth || 280, paddingRight: 8 }}>
                  {fig.filename && figureData[fig.filename] && (
                    <Pressable accessibilityRole="button" onPress={() => openFigure(fig)}>
                      <Image
                        source={{ uri: figureData[fig.filename] }}
                        resizeMode="contain"
                        style={{
                          width: figureWidth || 280,
                          height: Math.max(180, Math.min(420, (figureWidth || 280) * ((fig.height || 3) / (fig.width || 4)))),
                          backgroundColor: c.surface2,
                          borderRadius: 6,
                        }}
                      />
                    </Pressable>
                  )}
                </View>
              ))}
            </ScrollView>
            {currentFigure && (
              <Text style={{ color: c.foregroundMuted, fontSize: 12, marginTop: 4 }} numberOfLines={3}>
                {currentFigure.main ? "主图 · " : currentFigure.method ? "方法图 · " : ""}
                {currentFigure.caption || `${currentFigure.kind === "page" ? "图注页" : "图像"} · 第 ${currentFigure.page ?? "?"} 页`}
              </Text>
            )}
            </View>
          )}
        </View>
      )}

      {fileLink.anchor}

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
                <KbMarkdown text={m.content} c={c} />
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
  const api = useKbApi(repo);

  const q = useQuery({
    queryKey: ["kb-radar", repo],
    queryFn: () => radarRpc({ repo: repo as string }),
    enabled: !!repo,
    refetchInterval: 60_000,
    staleTime: 30_000,
  });

  // 版本更新 / 兴趣画像 / 历史（论文雷达页同款数据）
  const updQ = useQuery({
    queryKey: ["kb-radar-updates", repo],
    queryFn: () => api("/api/digest/updates?limit=20") as Promise<{ updates: RadarItem[] }>,
    enabled: !!repo,
    staleTime: 300_000,
  });
  const profQ = useQuery({
    queryKey: ["kb-radar-profile", repo],
    queryFn: () =>
      api("/api/digest/profile") as Promise<{ profile?: { version?: number; keywords?: string[] }; drift?: Record<string, unknown> }>,
    enabled: !!repo,
    staleTime: 600_000,
  });
  const histQ = useQuery({
    queryKey: ["kb-radar-history", repo],
    queryFn: () => api("/api/digest/history?limit=30") as Promise<{ items: Array<Record<string, unknown>> }>,
    enabled: !!repo,
    staleTime: 60_000,
  });

  const [showUpdates, setShowUpdates] = useState(false);
  const [showProfile, setShowProfile] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [running, setRunning] = useState(false);
  const [pinText, setPinText] = useState("");
  const [feedbackStatus, setFeedbackStatus] = useState<Record<string, string>>({});

  const [ingesting, setIngesting] = useState<Record<string, string>>({});
  const [radarJobId, setRadarJobId] = useState<string | null>(null);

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

  // 雷达任务轮询：完成后刷新列表
  useEffect(() => {
    if (!radarJobId || !repo) return;
    const t = setInterval(async () => {
      try {
        const { jobs } = await jobsRpc({ repo });
        for (const j of jobs as Array<Record<string, unknown>>) {
          if (String(j.id ?? "") !== radarJobId) continue;
          const st = String(j.status ?? "");
          if (st === "done" || st === "failed") {
            setRadarJobId(null);
            if (st === "done") toast.show("雷达运行完成", { variant: "success" });
            else toast.error(`雷达运行失败：${String(j.log ?? "").slice(0, 120)}`);
            void q.refetch();
            void histQ.refetch();
          }
        }
      } catch {
        // 轮询失败忽略
      }
    }, 5000);
    return () => clearInterval(t);
  }, [radarJobId, repo]);

  const pad = layout.compact ? 10 : 12;
  const c = theme.colors;
  const items = (q.data as { items?: RadarItem[] } | undefined)?.items ?? [];
  const runTs = (q.data as { run?: { ts?: string } } | undefined)?.run?.ts ?? "";
  const stale = Boolean((q.data as { stale?: boolean } | undefined)?.stale);
  const staleProfile = Boolean((q.data as { stale_profile?: boolean } | undefined)?.stale_profile);
  const updates: RadarItem[] = (updQ.data as { updates?: RadarItem[] } | undefined)?.updates ?? [];
  const prof = (profQ.data as { profile?: { version?: number; keywords?: string[]; paper_sources?: number; summary?: string } } | undefined)?.profile;
  const histItems: Array<Record<string, unknown>> = (histQ.data as { items?: Array<Record<string, unknown>> } | undefined)?.items ?? [];
  const recStatusLabel: Record<string, string> = { new: "待处理", pushed: "已推送", read: "已读", noted: "已收藏", ignored: "已忽略", blacklisted: "已拉黑", pinned: "已收藏" };

  async function doRunRadar() {
    if (!repo || running) return;
    setRunning(true);
    try {
      const r = (await api("/api/digest/run", { method: "POST" })) as { job_id?: string };
      setRadarJobId(String(r.job_id ?? ""));
      toast.show("雷达已发起（检索 + 打分 + 摘要，约几分钟）", { variant: "success" });
    } catch (e) {
      toast.error((e as Error).message);
    }
    setRunning(false);
  }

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
        void feedbackRpc({ repo, recId, status: "noted" }).catch(() => undefined);
        toast.show(`重复：${r.duplicate_of} 已存在`);
        void q.refetch();
        return;
      }
      if (r.job_id) setIngesting((cur) => ({ ...cur, [recId]: r.job_id as string }));
      // 入库即视为用户已处理，后续雷达不再重复推荐。
      void feedbackRpc({ repo, recId, status: "noted" }).catch(() => undefined);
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
      <View style={{ flexDirection: "row", alignItems: "center", marginBottom: 10, gap: 6 }}>
        <Text style={{ color: c.foreground, fontSize: 19, fontWeight: "700", flex: 1 }}>
          论文雷达 {runTs ? `· ${runTs.slice(5, 16).replace("T", " ")} UTC` : ""}
        </Text>
        <Pressable
          accessibilityRole="button"
          disabled={running}
          onPress={() => void doRunRadar()}
          style={{ ...chipBtn(c, true, running) }}
        >
          <Text style={chipText(c, true)}>{running || radarJobId ? "运行中…" : "立即运行"}</Text>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          onPress={() => void q.refetch()}
          style={{ backgroundColor: c.surface2, borderRadius: 6, paddingVertical: 4, paddingHorizontal: 10 }}
        >
          <Text style={{ color: c.foreground, fontSize: 14 }}>{q.isFetching ? "…" : "刷新"}</Text>
        </Pressable>
      </View>
      {stale && <Text style={{ color: c.statusWarning, fontSize: 12, marginBottom: 8 }}>
        {staleProfile ? "本次抓取未成功，当前显示旧画像生成的历史推荐；它不代表当前论文画像。" : "本次抓取未成功，当前显示最近一次成功的推荐结果。"}
      </Text>}

      {/* ---------- 版本更新 / 兴趣画像 / 历史（可折叠） ---------- */}
      <View style={{ flexDirection: "row", gap: 6, marginBottom: 10, flexWrap: "wrap" }}>
        <Pressable
          accessibilityRole="button"
          onPress={() => setShowUpdates((s) => !s)}
          style={{ ...chipBtn(c), opacity: 1 }}
        >
          <Text style={chipText(c)}>
            版本更新{updates.length ? ` · ${updates.length}` : ""} {showUpdates ? "▾" : "▸"}
          </Text>
        </Pressable>
        <Pressable accessibilityRole="button" onPress={() => setShowProfile((s) => !s)} style={chipBtn(c)}>
          <Text style={chipText(c)}>
            兴趣画像{prof ? ` v${String(prof.version ?? 0)}` : ""} {showProfile ? "▾" : "▸"}
          </Text>
        </Pressable>
        <Pressable accessibilityRole="button" onPress={() => setShowHistory((s) => !s)} style={chipBtn(c)}>
          <Text style={chipText(c)}>
            运行历史{histItems.length ? ` · ${histItems.length}` : ""} {showHistory ? "▾" : "▸"}
          </Text>
        </Pressable>
      </View>

      {showUpdates && (
        <View style={{ ...card(c), marginBottom: 10 }}>
          {updQ.isLoading && <Text style={muted(c)}>加载…</Text>}
          {updates.length === 0 && !updQ.isLoading && (
            <Text style={muted(c)}>暂无已入库论文的版本更新（每天 06:30 自动检查）。</Text>
          )}
          {updates.map((u) => (
            <View key={u.id} style={{ marginBottom: 8 }}>
              <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600" }} numberOfLines={2}>
                {u.title || u.id}
              </Text>
              {!!u.tldr && <Text style={muted(c, 12)}>{u.tldr}</Text>}
            </View>
          ))}
        </View>
      )}

      {showProfile && (
        <View style={{ ...card(c), marginBottom: 10 }}>
          {profQ.isLoading && <Text style={muted(c)}>加载…</Text>}
          {!!prof && (
            <>
              <Text style={muted(c, 12)}>兴趣画像 v{String(prof.version ?? 0)}（论文来源 {String(prof.paper_sources ?? 0)} 篇；仅使用「论文」分类子树，反馈会微调）</Text>
              {!!prof.summary && <Text style={{ ...muted(c, 12), marginTop: 6 }}>{prof.summary}</Text>}
              <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 4, marginTop: 6 }}>
                {(prof.keywords ?? []).map((k) => (
                  <Text
                    key={k}
                    style={{
                      backgroundColor: c.surface2,
                      borderRadius: 4,
                      paddingHorizontal: 6,
                      paddingVertical: 2,
                      color: c.foreground,
                      fontSize: 12,
                    }}
                  >
                    {k}
                  </Text>
                ))}
              </View>
              <View style={{ flexDirection: "row", gap: 6, marginTop: 8 }}>
                <TextInput
                  value={pinText}
                  onChangeText={setPinText}
                  placeholder="固定主题，用逗号分隔…"
                  placeholderTextColor={c.foregroundMuted}
                  style={{ ...inputStyle(c), flex: 1 }}
                />
                <Pressable
                  accessibilityRole="button"
                  disabled={!pinText.trim()}
                  onPress={() => void (async () => {
                    try {
                      await api("/api/digest/profile/pin", { method: "POST", body: { terms: pinText.split(",").map((x) => x.trim()).filter(Boolean) } });
                      setPinText("");
                      void profQ.refetch();
                      toast.show("兴趣主题已更新", { variant: "success" });
                    } catch (e) { toast.error((e as Error).message); }
                  })()}
                  style={{ ...chipBtn(c, true, !pinText.trim()) }}
                ><Text style={chipText(c, true)}>固定</Text></Pressable>
              </View>
            </>
          )}
        </View>
      )}

      {showHistory && (
        <View style={{ ...card(c), marginBottom: 10 }}>
          {histQ.isLoading && <Text style={muted(c)}>加载…</Text>}
          {histItems.length === 0 && !histQ.isLoading && <Text style={muted(c)}>还没有运行记录。</Text>}
          {histItems.map((h, i) => (
            <Text key={i} style={muted(c, 12)}>
              {String(h.ts ?? "").slice(0, 16).replace("T", " ")} UTC
              {h.count != null ? ` · ${String(h.count)} 条` : ""}
              {h.status ? ` · ${recStatusLabel[String(h.status)] ?? String(h.status)}` : ""}
            </Text>
          ))}
        </View>
      )}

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
          feedbackStatus={feedbackStatus[it.id]}
          onIngest={(aid) => void doIngest(it.id, aid)}
          onFeedback={(status) => {
            if (!repo) return;
            setFeedbackStatus((cur) => ({ ...cur, [it.id]: status }));
            void (async () => {
              try {
                await feedbackRpc({ repo, recId: it.id, status });
                void q.refetch();
              } catch (e) {
                setFeedbackStatus((cur) => {
                  const next = { ...cur };
                  delete next[it.id];
                  return next;
                });
                toast.error((e as Error).message);
              }
            })();
          }}
        />
      ))}
    </ScrollView>
  );
}
