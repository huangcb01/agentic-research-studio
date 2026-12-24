/** 知识库来源面板：列表 + 搜索 + 添加（文件路径/URL/arXiv）→ 详情（meta/BibTeX/原件/片段纠错/高亮/翻译/删除/重试）。 */
import { useQuery } from "@tanstack/react-query";
import { openExternalUrl, useRpc, useWorkspace, type PluginWorkspacePanelProps } from "@getpaseo/plugin/client";
import { TextInput, useToast } from "@getpaseo/plugin/client/ui";
import { useEffect, useState } from "react";
import { Alert, Pressable, ScrollView, Text, View } from "react-native";
import { kbIngestPath, kbFilePath, kbWebBase } from "../shared/kb";
import { FileLink, opensInFileTab, useFileLinkPress } from "./kb-file";
import { card, chipBtn, chipText, inputStyle, muted, sectionTitle, useKbApi } from "./kb-ui";

interface SrcRow {
  id: string;
  title?: string;
  authors?: string;
  url?: string;
  external_id?: string;
  source_type?: string;
  status?: string;
  published?: string;
  created_at?: string;
  updated_at?: string;
  n_segments?: number;
  note?: { id?: string; title?: string } | null;
}
interface SegRow {
  seq: number;
  text?: string;
  locator?: string;
}
interface HlRow {
  seq?: number;
  page?: number;
  text?: string;
  ts?: string;
}

const ADD_MODES = [
  { key: "path", label: "文件路径" },
  { key: "url", label: "URL" },
  { key: "arxiv", label: "arXiv" },
] as const;

export function KbSourcesPanel({ theme, layout, workspaceId }: PluginWorkspacePanelProps) {
  const toast = useToast();
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));
  const api = useKbApi(repo);
  const ingestPathRpc = useRpc(kbIngestPath);
  const webBaseRpc = useRpc(kbWebBase);
  const filePathRpc = useRpc(kbFilePath);
  const fileLink = useFileLinkPress();

  const [sel, setSel] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [searchQ, setSearchQ] = useState("");
  const [addMode, setAddMode] = useState<string>("path");
  const [addVal, setAddVal] = useState("");
  const [adding, setAdding] = useState(false);

  // 搜索防抖
  useEffect(() => {
    const t = setTimeout(() => setSearchQ(search.trim()), 400);
    return () => clearTimeout(t);
  }, [search]);

  const listQ = useQuery({
    queryKey: ["kb-sources", repo, searchQ],
    queryFn: () =>
      api(`/api/sources?limit=200${searchQ ? `&q=${encodeURIComponent(searchQ)}` : ""}`) as Promise<{ sources: SrcRow[] }>,
    enabled: !!repo,
    staleTime: 30_000,
    refetchInterval: (query) => {
      const rows = (query.state.data as { sources?: SrcRow[] } | undefined)?.sources ?? [];
      return rows.some((s) => s.status === "parsing" || s.status === "processing") ? 4_000 : false;
    },
  });

  // ---------------- 详情 ----------------
  const detailQ = useQuery({
    queryKey: ["kb-source", repo, sel],
    queryFn: () => api(`/api/sources/${encodeURIComponent(sel as string)}`) as Promise<SrcRow>,
    enabled: !!repo && !!sel,
    staleTime: 30_000,
  });
  const bibQ = useQuery({
    queryKey: ["kb-source-bib", repo, sel],
    queryFn: () => api(`/api/sources/${encodeURIComponent(sel as string)}/bibtex`) as Promise<{ bibtex: string }>,
    enabled: !!repo && !!sel,
    staleTime: 300_000,
  });
  const [segLimit, setSegLimit] = useState(500);
  const segsQ = useQuery({
    queryKey: ["kb-source-segs", repo, sel, segLimit],
    queryFn: () =>
      api(`/api/sources/${encodeURIComponent(sel as string)}/segments?limit=${segLimit}`) as Promise<{ segments: SegRow[] }>,
    enabled: !!repo && !!sel,
    staleTime: 60_000,
  });
  const hlQ = useQuery({
    queryKey: ["kb-source-hl", repo, sel],
    queryFn: () => api(`/api/sources/${encodeURIComponent(sel as string)}/highlights`) as Promise<{ highlights: HlRow[] }>,
    enabled: !!repo && !!sel,
    staleTime: 60_000,
  });
  // 原件在磁盘上的位置（Paseo 文件标签页打开用）
  const fileQ = useQuery({
    queryKey: ["kb-source-file-path", repo, sel],
    queryFn: () => filePathRpc({ kind: "source-file", repo: repo as string, sourceId: sel as string }),
    enabled: !!repo && !!sel,
    staleTime: 60_000,
  });

  const [openSeg, setOpenSeg] = useState<Record<number, boolean>>({});
  const [editing, setEditing] = useState<Record<number, string>>({});
  const [segBusy, setSegBusy] = useState<Record<string, boolean>>({});
  const [trText, setTrText] = useState("");
  const [trOut, setTrOut] = useState<Record<number, string>>({});

  const pad = layout.compact ? 10 : 12;
  const c = theme.colors;
  const sources: SrcRow[] = (listQ.data as { sources?: SrcRow[] } | undefined)?.sources ?? [];
  const statusLabel = (status?: string) =>
    ({ ready: "已就绪", parsing: "解析中", processing: "处理中", failed: "失败", draft: "草稿" } as Record<string, string>)[status ?? ""] ?? status ?? "未知";

  async function doAdd() {
    const v = addVal.trim();
    if (!v || adding) return;
    setAdding(true);
    try {
      if (addMode === "path") {
        const r = await ingestPathRpc({ repo: repo as string, path: v });
        if (r.duplicate_of) {
          setSel(r.duplicate_of);
          toast.show(`重复来源：已打开 ${r.duplicate_of}`, { variant: "success" });
        } else toast.show(`已入库（${r.status ?? "processing"}）`, { variant: "success" });
        setAddVal("");
      } else if (addMode === "url") {
        const r = (await api("/api/sources/url", { method: "POST", body: { url: v } })) as { duplicate_of?: string };
        if (r.duplicate_of) { setSel(r.duplicate_of); toast.show(`重复来源：已打开 ${r.duplicate_of}`, { variant: "success" }); }
        else toast.show("URL 已提交入库", { variant: "success" });
        setAddVal("");
      } else {
        const r = (await api("/api/sources/arxiv", { method: "POST", body: { arxiv_id: v } })) as { duplicate_of?: string };
        if (r.duplicate_of) { setSel(r.duplicate_of); toast.show(`重复来源：已打开 ${r.duplicate_of}`, { variant: "success" }); }
        else toast.show("arXiv 已提交入库", { variant: "success" });
        setAddVal("");
      }
      void listQ.refetch();
    } catch (e) {
      toast.error((e as Error).message);
    }
    setAdding(false);
  }

  async function segAct(key: string, fn: () => Promise<unknown>, okMsg?: string) {
    setSegBusy((s) => ({ ...s, [key]: true }));
    try {
      await fn();
      if (okMsg) toast.show(okMsg, { variant: "success" });
      void segsQ.refetch();
      void hlQ.refetch();
    } catch (e) {
      toast.error((e as Error).message);
    }
    setSegBusy((s) => {
      const n = { ...s };
      delete n[key];
      return n;
    });
  }

  // ---------------- 详情视图 ----------------
  if (sel && detailQ.data) {
    const s = detailQ.data as SrcRow;
    const segs: SegRow[] = (segsQ.data as { segments?: SegRow[] } | undefined)?.segments ?? [];
    const hls: HlRow[] = (hlQ.data as { highlights?: HlRow[] } | undefined)?.highlights ?? [];
    const hlSeqs = new Set(hls.map((h) => h.seq));
    const file = fileQ.data?.path ?? null;
    // 桌面端用 Paseo 文件标签页（PDF 走本插件的 PDF 面板）；
    // 显示不了的类型、拿不到磁盘路径或宿主没接住 → 系统浏览器
    const openFileUrl = async () => {
      if (file && opensInFileTab(file) && (await fileLink.press(file))) return;
      try {
        const { base } = await webBaseRpc({ repo: repo as string });
        await openExternalUrl(`${base}/api/sources/${encodeURIComponent(sel)}/file?inline=1`);
      } catch (e) {
        toast.error((e as Error).message);
      }
    };
    const openSegmentPage = async (page: number) => {
      try {
        const { base } = await webBaseRpc({ repo: repo as string });
        await openExternalUrl(`${base}/api/sources/${encodeURIComponent(sel)}/file?inline=1${page ? `#page=${page}` : ""}`);
      } catch (e) {
        toast.error((e as Error).message);
      }
    };
    return (
      <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
        <View style={{ flexDirection: "row", alignItems: "center", gap: 8, marginBottom: 10 }}>
          <Pressable
            accessibilityRole="button"
            onPress={() => setSel(null)}
            style={{ backgroundColor: c.surface2, borderRadius: 6, paddingVertical: 4, paddingHorizontal: 8 }}
          >
            <Text style={{ color: c.foreground, fontSize: 14 }}>← 来源</Text>
          </Pressable>
          <Text style={{ color: c.foreground, fontSize: 16, fontWeight: "700", flex: 1 }} numberOfLines={2}>
            {s.title || s.id}
          </Text>
        </View>

        <View style={card(c)}>
          <Text style={{ color: c.foreground, fontSize: 13 }}>
            {[s.source_type, statusLabel(s.status), s.n_segments != null ? `${s.n_segments} 段` : null].filter(Boolean).join(" · ")}
          </Text>
          {!!s.authors && <Text style={muted(c, 12)}>{s.authors}</Text>}
          {!!s.published && <Text style={muted(c, 12)}>{String(s.published).slice(0, 10)}</Text>}
          {!!s.url && (
            <Pressable accessibilityRole="button" onPress={() => void openExternalUrl(String(s.url))}>
              <Text style={{ color: c.accent, fontSize: 12 }} numberOfLines={1}>
                {s.url}
              </Text>
            </Pressable>
          )}
          {!!s.note?.title && (
            <Text style={muted(c, 12)}>📝 笔记：{s.note.title}</Text>
          )}
        </View>

        <View style={{ flexDirection: "row", gap: 6, flexWrap: "wrap", marginBottom: 8 }}>
          <Pressable accessibilityRole="button" onPress={() => void openFileUrl()} style={chipBtn(c)}>
            <Text style={chipText(c)}>原件 ↗</Text>
          </Pressable>
          <Pressable
            accessibilityRole="button"
            disabled={!!segBusy.retry}
            onPress={() =>
              void segAct(
                "retry",
                () => api(`/api/sources/${sel}/retry`, { method: "POST" }),
                "重试已发起（重新解析 + 入库链路）",
              )
            }
            style={chipBtn(c, false, !!segBusy.retry)}
          >
            <Text style={chipText(c)}>{segBusy.retry ? "…" : "重试入库"}</Text>
          </Pressable>
          <Pressable
            accessibilityRole="button"
            onPress={() =>
              Alert.alert("删除来源", "将删除来源、片段与向量（笔记保留，其附件副本不动）。确定？", [
                { text: "取消", style: "cancel" },
                {
                  text: "删除",
                  style: "destructive",
                  onPress: () =>
                    void segAct("del", async () => {
                      await api(`/api/sources/${sel}`, { method: "DELETE" });
                      setSel(null);
                      void listQ.refetch();
                    }, "已删除"),
                },
              ])
            }
            style={{ ...chipBtn(c, false, !!segBusy.del), borderColor: c.statusDanger, borderWidth: 1 }}
          >
            <Text style={{ ...chipText(c), color: c.statusDanger }}>删除来源</Text>
          </Pressable>
          <Pressable accessibilityRole="button" onPress={() => void detailQ.refetch()} style={chipBtn(c)}>
            <Text style={chipText(c)}>刷新</Text>
          </Pressable>
        </View>

        {/* 桌面端「原件 ↗」已直接开文件标签页；这条链接是各平台都可点的同一入口 */}
        {file && opensInFileTab(file) && (
          <FileLink label="在文件标签页打开原件（Paseo 内置查看器）" path={file} />
        )}

        <Text style={sectionTitle(c)}>BibTeX</Text>
        <View style={card(c)}>
          {bibQ.isLoading && <Text style={muted(c)}>加载…</Text>}
          {bibQ.data && (
            <Text selectable style={{ color: c.foregroundMuted, fontSize: 12, fontFamily: "monospace", lineHeight: 16 }}>
              {(bibQ.data as { bibtex: string }).bibtex || "（无）"}
            </Text>
          )}
        </View>

        {/* ---------- 划词翻译 ---------- */}
        <Text style={sectionTitle(c)}>划词翻译</Text>
        <View style={{ ...card(c), flexDirection: "row", gap: 6, alignItems: "center" }}>
          <TextInput
            value={trText}
            onChangeText={(v) => {
              setTrText(v);
              setTrOut({});
            }}
            placeholder="输入英文术语/短语…"
            placeholderTextColor={c.foregroundMuted}
            autoCapitalize="none"
            autoCorrect={false}
            style={{ ...inputStyle(c), flex: 1 }}
          />
          <Pressable
            accessibilityRole="button"
            disabled={!trText.trim() || !!segBusy.translate}
            onPress={() =>
              void segAct(
                "translate",
                async () => {
                  const r = (await api("/api/sources/translate", {
                    method: "POST",
                    body: { text: trText.trim() },
                  })) as { zh?: string };
                  setTrOut({ 0: String(r.zh ?? "") });
                },
              )
            }
            style={{ ...chipBtn(c, true, !trText.trim() || !!segBusy.translate) }}
          >
            <Text style={chipText(c, true)}>{segBusy.translate ? "…" : "翻译"}</Text>
          </Pressable>
        </View>
        {!!trOut[0] && <Text style={{ color: c.foreground, fontSize: 14, marginLeft: 10 }}>{trOut[0]}</Text>}

        {/* ---------- 片段 ---------- */}
        <Text style={sectionTitle(c)}>片段（{segs.length}）</Text>
        {segsQ.isError && <Text style={{ color: c.statusDanger, fontSize: 13 }}>{(segsQ.error as Error)?.message}</Text>}
        {segs.map((sg) => {
          const open = !!openSeg[sg.seq];
          let page = 0;
          try { page = (JSON.parse(sg.locator || "{}") as { page?: number }).page ?? 0; } catch { page = 0; }
          const editingHere = editing[sg.seq] !== undefined;
          const preview = (sg.text || "").replace(/\s+/g, " ").slice(0, 80);
          return (
            <View
              key={sg.seq}
              style={{
                backgroundColor: c.surface1,
                borderRadius: 6,
                borderWidth: 1,
                borderColor: hlSeqs.has(sg.seq) ? c.accent : c.border,
                marginBottom: 4,
                padding: 8,
              }}
            >
              <View style={{ flexDirection: "row", alignItems: "center", gap: 6 }}>
                <Pressable accessibilityRole="button" onPress={() => setOpenSeg((s) => ({ ...s, [sg.seq]: !open }))}>
                  <Text style={{ color: c.foregroundMuted, fontSize: 12, width: 14 }}>{open ? "▾" : "▸"}</Text>
                </Pressable>
                <Text style={{ color: c.foregroundMuted, fontSize: 12 }} numberOfLines={1}>
                  #{sg.seq} {page ? `· p${page}` : ""} · {preview}…
                </Text>
              </View>
              {open && (
                <View style={{ marginTop: 6 }}>
                  {editingHere ? (
                    <>
                      <TextInput
                        value={editing[sg.seq] ?? ""}
                        onChangeText={(v) => setEditing((s) => ({ ...s, [sg.seq]: v }))}
                        multiline
                        numberOfLines={6}
                        style={{
                          ...inputStyle(c),
                          minHeight: 90,
                          textAlignVertical: "top",
                          fontSize: 13,
                        }}
                      />
                      <View style={{ flexDirection: "row", gap: 6, marginTop: 6, justifyContent: "flex-end" }}>
                        <Pressable
                          accessibilityRole="button"
                          onPress={() =>
                            setEditing((s) => {
                              const n = { ...s };
                              delete n[sg.seq];
                              return n;
                            })
                          }
                          style={chipBtn(c)}
                        >
                          <Text style={chipText(c)}>取消</Text>
                        </Pressable>
                        <Pressable
                          accessibilityRole="button"
                          disabled={!!segBusy[`save-${sg.seq}`]}
                          onPress={() =>
                            void segAct(
                              `save-${sg.seq}`,
                              () =>
                                api(`/api/sources/${sel}/segments/${sg.seq}`, {
                                  method: "PUT",
                                  body: { text: editing[sg.seq] ?? "" },
                                }),
                              "已保存并重嵌入",
                            ).then(() =>
                              setEditing((s) => {
                                const n = { ...s };
                                delete n[sg.seq];
                                return n;
                              }),
                            )
                          }
                          style={{ ...chipBtn(c, true, !!segBusy[`save-${sg.seq}`]) }}
                        >
                          <Text style={chipText(c, true)}>{segBusy[`save-${sg.seq}`] ? "…" : "保存"}</Text>
                        </Pressable>
                      </View>
                    </>
                  ) : (
                    <>
                      <Text selectable style={{ color: c.foreground, fontSize: 13, lineHeight: 19 }}>
                        {sg.text}
                      </Text>
                      <View style={{ flexDirection: "row", gap: 6, marginTop: 6, justifyContent: "flex-end" }}>
                        <Pressable
                          accessibilityRole="button"
                          disabled={!!segBusy[`hl-${sg.seq}`]}
                          onPress={() =>
                            void segAct(
                              `hl-${sg.seq}`,
                              () => api(`/api/sources/${sel}/highlights`, { method: "POST", body: { seq: sg.seq } }),
                            )
                          }
                          style={chipBtn(c)}
                        >
                          <Text style={chipText(c)}>{hlSeqs.has(sg.seq) ? "取消高亮" : "高亮"}</Text>
                        </Pressable>
                        <Pressable
                          accessibilityRole="button"
                          onPress={() => setEditing((s) => ({ ...s, [sg.seq]: sg.text ?? "" }))}
                          style={chipBtn(c)}
                        >
                          <Text style={chipText(c)}>纠错</Text>
                        </Pressable>
                        <Pressable accessibilityRole="button" onPress={() => void openSegmentPage(page)} style={chipBtn(c)}>
                          <Text style={chipText(c)}>原文{page ? ` p${page}` : ""}</Text>
                        </Pressable>
                      </View>
                    </>
                  )}
                </View>
              )}
            </View>
          );
        })}
        {segs.length >= segLimit && (
          <Pressable accessibilityRole="button" onPress={() => setSegLimit((n) => n + 500)} style={{ ...chipBtn(c), alignSelf: "center", marginVertical: 6 }}>
            <Text style={chipText(c)}>加载更多片段</Text>
          </Pressable>
        )}

        {/* ---------- 高亮列表 ---------- */}
        {hls.length > 0 && (
          <>
            <Text style={sectionTitle(c)}>高亮（{hls.length}）</Text>
            <View style={card(c)}>
              {hls.map((h, i) => (
                <Text key={i} style={muted(c, 12)}>
                  #{h.seq} p{h.page} · {String(h.text ?? "").slice(0, 60)}
                  {h.ts ? ` · ${String(h.ts).slice(0, 10)}` : ""}
                </Text>
              ))}
            </View>
          </>
        )}
        {fileLink.anchor}
      </ScrollView>
    );
  }
  if (sel) {
    return (
      <View style={{ flex: 1, padding: pad, backgroundColor: c.surface0, alignItems: "center", justifyContent: "center" }}>
        {detailQ.isError ? (
          <Text style={{ color: c.statusDanger, fontSize: 15 }}>{(detailQ.error as Error)?.message ?? "加载失败"}</Text>
        ) : (
          <Text style={{ color: c.foregroundMuted, fontSize: 15 }}>加载中…</Text>
        )}
      </View>
    );
  }

  // ---------------- 列表视图 ----------------
  return (
    <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
      <View style={{ flexDirection: "row", alignItems: "center", gap: 8, marginBottom: 10 }}>
        <Text style={{ color: c.foreground, fontSize: 19, fontWeight: "700", flex: 1 }}>来源 · {sources.length}</Text>
        <Pressable accessibilityRole="button" onPress={() => void listQ.refetch()} style={chipBtn(c)}>
          <Text style={chipText(c)}>{listQ.isFetching ? "…" : "刷新"}</Text>
        </Pressable>
      </View>

      <TextInput
        value={search}
        onChangeText={setSearch}
        placeholder="搜索标题 / 作者…"
        placeholderTextColor={c.foregroundMuted}
        autoCapitalize="none"
        style={{ ...inputStyle(c), marginBottom: 10 }}
      />

      {/* 添加来源 */}
      <View style={card(c)}>
        <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600", marginBottom: 6 }}>添加来源</Text>
        <View style={{ flexDirection: "row", gap: 6, marginBottom: 6 }}>
          {ADD_MODES.map((m) => (
            <Pressable
              key={m.key}
              accessibilityRole="button"
              onPress={() => {
                setAddMode(m.key);
                setAddVal("");
              }}
              style={chipBtn(c, addMode === m.key)}
            >
              <Text style={chipText(c, addMode === m.key)}>{m.label}</Text>
            </Pressable>
          ))}
        </View>
        <View style={{ flexDirection: "row", gap: 6 }}>
          <TextInput
            value={addVal}
            onChangeText={setAddVal}
            placeholder={
              addMode === "path" ? "本机文件路径（PDF/MD…）" : addMode === "url" ? "https://…" : "arXiv ID 如 2610.31667"
            }
            placeholderTextColor={c.foregroundMuted}
            autoCapitalize="none"
            autoCorrect={false}
            style={{ ...inputStyle(c), flex: 1 }}
          />
          <Pressable
            accessibilityRole="button"
            disabled={adding || !addVal.trim()}
            onPress={() => void doAdd()}
            style={{ ...chipBtn(c, true, adding || !addVal.trim()) }}
          >
            <Text style={chipText(c, true)}>{adding ? "…" : "入库"}</Text>
          </Pressable>
        </View>
      </View>

      {listQ.isError && <Text style={{ color: c.statusDanger, fontSize: 14 }}>{(listQ.error as Error)?.message}</Text>}
      {sources.length === 0 && !listQ.isLoading && <Text style={muted(c)}>还没有来源。</Text>}

      {sources.map((s) => (
        <Pressable
          key={s.id}
          accessibilityRole="button"
          onPress={() => {
            setSel(s.id);
            setOpenSeg({});
            setEditing({});
            setTrOut({});
            setSegLimit(500);
          }}
          style={{
            backgroundColor: c.surface1,
            borderRadius: 8,
            borderWidth: 1,
            borderColor: c.border,
            padding: 10,
            marginBottom: 6,
          }}
        >
          <Text style={{ color: c.foreground, fontSize: 14, fontWeight: "600" }} numberOfLines={2}>
            {s.title || s.id}
          </Text>
          <Text style={muted(c, 12)}>
            {[
              s.source_type,
              statusLabel(s.status),
              s.n_segments != null ? `${s.n_segments} 段` : null,
              s.updated_at ? String(s.updated_at).slice(0, 10) : null,
            ]
              .filter(Boolean)
              .join(" · ")}
          </Text>
        </Pressable>
      ))}
    </ScrollView>
  );
}
