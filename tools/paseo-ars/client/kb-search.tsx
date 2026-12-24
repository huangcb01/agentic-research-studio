/** 统一搜索：来源片段和笔记小节的混合检索结果。 */
import { useQuery } from "@tanstack/react-query";
import { openExternalUrl, useRpc, useWorkspace, type PluginWorkspacePanelProps } from "@getpaseo/plugin/client";
import { TextInput } from "@getpaseo/plugin/client/ui";
import { useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { kbFilePath, kbWebBase } from "../shared/kb";
import { opensInFileTab, useFileLinkPress } from "./kb-file";
import { KbMarkdown } from "./kb-markdown";
import { card, chipBtn, chipText, inputStyle, muted, useKbApi } from "./kb-ui";

type Item = { kind?: string; id?: string; source_id?: string; seq?: number; note_id?: string; title?: string; heading?: string; text?: string; locator?: string };

export function KbSearchPanel({ theme, layout, workspaceId, onOpenNote }: PluginWorkspacePanelProps & { onOpenNote(noteId: string, title?: string): void }) {
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));
  const api = useKbApi(repo);
  const webBaseRpc = useRpc(kbWebBase);
  const filePathRpc = useRpc(kbFilePath);
  const fileLink = useFileLinkPress();
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [kind, setKind] = useState<"all" | "sources" | "notes">("all");
  const [answer, setAnswer] = useState("");
  const [answerEvidence, setAnswerEvidence] = useState<Item[]>([]);
  const [asking, setAsking] = useState(false);
  const pad = layout.compact ? 10 : 12;
  const c = theme.colors;
  const q = useQuery({
    queryKey: ["kb-search", repo, query, kind],
    queryFn: () => api(`/api/search?q=${encodeURIComponent(query)}&kind=${kind}&limit=30`) as Promise<{ items: Item[] }>,
    enabled: !!repo && !!query,
    staleTime: 10_000,
  });
  const items = (q.data as { items?: Item[] } | undefined)?.items ?? [];
  let citationNo = 0;
  const renderedAnswer = answer.replace(/`?\[\[@src:[A-Za-z0-9_-]+#\d+\]\]`?/g, () => `[${++citationNo}]`);
  const openSource = async (it: Item) => {
    if (!repo || !it.source_id) return;
    try {
      const { base } = await webBaseRpc({ repo });
      let page = 0;
      try { page = Number((JSON.parse(it.locator || "{}") as { page?: number }).page || 0); } catch { page = 0; }
      // 带页码的跳转走系统浏览器（文件链接带不了 #page）；
      // 否则能在文件标签页显示的类型用 Paseo 打开，其余照旧系统浏览器
      if (!page) {
        const { path } = await filePathRpc({ kind: "source-file", repo, sourceId: it.source_id });
        if (path && opensInFileTab(path) && (await fileLink.press(path))) return;
      }
      await openExternalUrl(`${base}/api/sources/${encodeURIComponent(it.source_id)}/file?inline=1${page ? `#page=${page}` : ""}`);
    } catch (e) {
      // 搜索本身仍可用；打开失败由宿主 toast 之外的错误文本承接不方便，这里静默保留结果。
    }
  };
  const ask = async () => {
    const question = text.trim();
    if (!question || asking) return;
    setAsking(true);
    try {
      const r = (await api("/api/qa", { method: "POST", body: { question } })) as { answer?: string; evidence?: Item[] };
      setAnswer(r.answer || "");
      setAnswerEvidence(r.evidence || []);
    } catch (e) {
      setAnswer(`问答失败：${(e as Error).message}`);
    }
    setAsking(false);
  };
  return (
    <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
      <Text style={{ color: c.foreground, fontSize: 19, fontWeight: "700", marginBottom: 10 }}>搜索与问答</Text>
      <View style={{ flexDirection: "row", gap: 6, marginBottom: 6 }}>
        <TextInput value={text} onChangeText={setText} onSubmitEditing={() => setQuery(text.trim())} placeholder="搜索来源片段或笔记…" placeholderTextColor={c.foregroundMuted} style={{ ...inputStyle(c), flex: 1 }} />
        <Pressable accessibilityRole="button" disabled={!text.trim()} onPress={() => setQuery(text.trim())} style={{ ...chipBtn(c, true, !text.trim()) }}><Text style={chipText(c, true)}>搜索</Text></Pressable>
        <Pressable accessibilityRole="button" disabled={!text.trim() || asking} onPress={() => void ask()} style={{ ...chipBtn(c, false, !text.trim() || asking) }}><Text style={chipText(c)}>{asking ? "思考中…" : "问全库"}</Text></Pressable>
      </View>
      <View style={{ flexDirection: "row", gap: 6, marginBottom: 10 }}>
        {(["all", "sources", "notes"] as const).map((k) => <Pressable key={k} accessibilityRole="button" onPress={() => setKind(k)} style={chipBtn(c, kind === k)}><Text style={chipText(c, kind === k)}>{k === "all" ? "全部" : k === "sources" ? "来源" : "笔记"}</Text></Pressable>)}
      </View>
      {q.isFetching && <Text style={muted(c)}>检索中…</Text>}
      {q.isError && <Text style={{ color: c.statusDanger, fontSize: 14 }}>{(q.error as Error).message}</Text>}
      {!!answer && <View style={{ ...card(c), borderColor: c.accent, marginBottom: 10 }}>
        <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600", marginBottom: 5 }}>回答</Text>
        <KbMarkdown
          text={renderedAnswer}
          c={c}
        />
        {!!answerEvidence.length && <>
          <Text style={{ color: c.foreground, fontSize: 12, fontWeight: "600", marginTop: 8 }}>依据</Text>
          {answerEvidence.slice(0, 8).map((ev, i) => <View key={`${ev.source_id}-${ev.seq}-${i}`} style={{ flexDirection: "row", alignItems: "center", gap: 6, marginTop: 4 }}>
            <Text style={{ color: c.foregroundMuted, fontSize: 12, flex: 1 }} numberOfLines={2}>{`[${i + 1}] ${String(ev.text || "").slice(0, 120)}`}</Text>
            <Pressable accessibilityRole="button" onPress={() => void openSource(ev)} style={chipBtn(c)}><Text style={chipText(c)}>原文</Text></Pressable>
          </View>)}
        </>}
      </View>}
      {!q.isFetching && query && items.length === 0 && <Text style={muted(c)}>没有找到匹配内容。</Text>}
      {items.map((it, i) => <View key={`${it.kind}-${it.id}-${i}`} style={card(c)}>
        <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
          <Text style={{ color: c.accent, fontSize: 12 }}>{it.kind === "note" ? "笔记" : "来源"}</Text>
          <Text style={{ color: c.foreground, fontSize: 14, fontWeight: "600", flex: 1 }} numberOfLines={2}>{it.title || it.id}</Text>
        </View>
        {!!it.heading && <Text style={muted(c, 12)}>{it.heading}</Text>}
        <Text selectable style={{ color: c.foreground, fontSize: 13, lineHeight: 19, marginTop: 4 }}>{(it.text || "").slice(0, 500)}</Text>
        <View style={{ flexDirection: "row", justifyContent: "flex-end", marginTop: 6 }}>
          {it.kind === "note" && it.note_id ? <Pressable accessibilityRole="button" onPress={() => onOpenNote(it.note_id as string, it.title)} style={chipBtn(c)}><Text style={chipText(c)}>打开笔记</Text></Pressable> : <Pressable accessibilityRole="button" onPress={() => void openSource(it)} style={chipBtn(c)}><Text style={chipText(c)}>打开原文</Text></Pressable>}
        </View>
      </View>)}
      {fileLink.anchor}
    </ScrollView>
  );
}
