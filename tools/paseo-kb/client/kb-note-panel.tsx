/** 知识库笔记标签页（当前工作区标签栏里的一个 tab）：
 *  侧边栏点击笔记 → requestNote() + openPanel("kb-note") 打开/聚焦本标签，内容经内置 Markdown 预览渲染。
 *  保留全部能力：面板内编辑 / 改分类 / 加来源 / 全文+单节重写（diff 审批）/ 版本历史。
 *  repo 从本标签所在工作区解析（工作区必须是知识库仓库）。 */
import { useQuery } from "@tanstack/react-query";
import { useRpc, useWorkspace, type PluginWorkspacePanelProps } from "@getpaseo/plugin/client";
import { Markdown, TextInput, useToast } from "@getpaseo/plugin/client/ui";
import { useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { kbNote, kbStage } from "../shared/kb";
import { KbMarkdown } from "./kb-markdown";
import { useNoteRequest } from "./kb-note-store";
import { card, chipBtn, chipText, inputStyle, muted, sectionTitle, useKbApi } from "./kb-ui";

interface CatNode {
  id: string;
  name: string;
  children?: CatNode[];
}

/** 与 app/notes/sections.py 的 CANONICAL_AUTO 一致 */
const AUTO_LABELS: Array<[string, string]> = [
  ["overview", "概述"],
  ["points", "核心要点"],
  ["method", "方法与结构"],
  ["results", "关键数据与结论"],
  ["terms", "术语"],
  ["connections", "与已有知识的联系"],
  ["open_questions", "遗留问题"],
];

/** 从 raw md（含 frontmatter）里解析 auto 区块 key 与 frontmatter 字段 */
function parseRawMd(md: string): { autoKeys: string[]; frontmatter: Record<string, string> } {
  const autoKeys: string[] = [];
  for (const m of md.matchAll(/<!--\s*auto:begin:([A-Za-z0-9_]+)\s*-->/g)) autoKeys.push(m[1]);
  const frontmatter: Record<string, string> = {};
  if (md.startsWith("---")) {
    const end = md.indexOf("\n---", 3);
    if (end > 0) {
      for (const line of md.slice(3, end).split("\n")) {
        const i = line.indexOf(":");
        if (i > 0) frontmatter[line.slice(0, i).trim()] = line.slice(i + 1).trim();
      }
    }
  }
  return { autoKeys, frontmatter };
}

/** raw md → 编辑器实时预览正文：剥 frontmatter 与 auto 标记（引用编号转换仅服务端做，预览为近似渲染） */
function previewBody(md: string): string {
  let t = md;
  if (t.startsWith("---")) {
    const end = t.indexOf("\n---", 3);
    if (end > 0) t = t.slice(end + 4);
  }
  return t.replace(/<!--[\s\S]*?-->\s*/g, "");
}

export function KbNotePanel(props: PluginWorkspacePanelProps) {
  const { theme, workspaceId } = props;
  const req = useNoteRequest();
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));
  const c = theme.colors;
  const pad = props.layout.compact ? 10 : 12;

  if (!req) {
    return (
      <View style={{ flex: 1, padding: pad, backgroundColor: c.surface0, alignItems: "center", justifyContent: "center" }}>
        <Text style={{ color: c.foregroundMuted, fontSize: 15, textAlign: "center" }}>
          在「知识库」面板里点击笔记，
          {"\n"}会在这里以 Markdown 预览打开。
        </Text>
      </View>
    );
  }
  // key=nonce：切换到另一篇笔记时整体重置（编辑草稿/展开状态不串）
  return <KbNoteBody key={req.nonce} {...props} noteId={req.id} repo={repo} />;
}

function KbNoteBody({
  theme,
  layout,
  noteId,
  repo,
}: PluginWorkspacePanelProps & { noteId: string; repo: string | null }) {
  const noteRpc = useRpc(kbNote);
  const stageRpc = useRpc(kbStage);
  const toast = useToast();
  const api = useKbApi(repo);

  const d = useQuery({
    queryKey: ["kb-note", repo, noteId],
    queryFn: () => noteRpc({ repo: repo as string, noteId }),
    enabled: !!repo,
    staleTime: 0,
  });
  // raw md（含 frontmatter 与 auto 标记）：编辑/重写/版本用
  const rawQ = useQuery({
    queryKey: ["kb-note-raw", repo, noteId],
    queryFn: () => api(`/api/notes/${encodeURIComponent(noteId)}`) as Promise<{ md: string }>,
    enabled: !!repo,
    staleTime: 0,
  });
  const catsQ = useQuery({
    queryKey: ["kb-cats-tree", repo],
    queryFn: () => api("/api/categories/tree") as Promise<{ tree: CatNode[] }>,
    enabled: !!repo,
    staleTime: 120_000,
  });
  const srcsQ = useQuery({
    queryKey: ["kb-srcs-lite", repo],
    queryFn: () =>
      api("/api/sources?limit=100") as Promise<{ sources: Array<{ id: string; title?: string; status?: string }> }>,
    enabled: !!repo,
    staleTime: 120_000,
  });

  const [editMd, setEditMd] = useState<string | null>(null);
  // 源码编辑器选区（onSelectionChange）：选中文字可暂存并附加到 agent 消息
  const [sel, setSel] = useState<{ start: number; end: number } | null>(null);
  // 紧凑布局（窄面板）下源码/预览二选一；宽布局恒分栏并排
  const [compactView, setCompactView] = useState<"edit" | "preview">("edit");
  const [staging, setStaging] = useState(false);
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [addSrcOpen, setAddSrcOpen] = useState(false);
  const [regen, setRegen] = useState<{ key?: string; diff: string; changed: string[]; new_md: string } | null>(null);
  const [versionsOpen, setVersionsOpen] = useState(false);
  const versionsQ = useQuery({
    queryKey: ["kb-note-versions", repo, noteId, versionsOpen],
    queryFn: () =>
      api(`/api/notes/${encodeURIComponent(noteId)}/versions`) as Promise<{
        versions: Array<{ rev: number; ts?: string; actor?: string; note?: string }>;
      }>,
    enabled: !!repo && versionsOpen,
    staleTime: 30_000,
  });
  const [viewRev, setViewRev] = useState<number | null>(null);
  const revQ = useQuery({
    queryKey: ["kb-note-rev", repo, noteId, viewRev],
    queryFn: () =>
      api(`/api/notes/${encodeURIComponent(noteId)}/versions/${viewRev}`) as Promise<{ md?: string }>,
    enabled: !!repo && viewRev != null,
    staleTime: 300_000,
  });

  const pad = layout.compact ? 10 : 12;
  const c = theme.colors;
  const raw = (rawQ.data as { md?: string } | undefined)?.md ?? "";
  const { autoKeys, frontmatter } = parseRawMd(raw);
  const curCat = frontmatter.category || "";
  const flatCats: CatNode[] = [];
  (function walk(ns: CatNode[]) {
    for (const n of ns || []) {
      flatCats.push(n);
      walk(n.children ?? []);
    }
  })((catsQ.data as { tree?: CatNode[] } | undefined)?.tree ?? []);
  const srcs: Array<{ id: string; title?: string; status?: string }> =
    (srcsQ.data as { sources?: Array<{ id: string; title?: string; status?: string }> } | undefined)?.sources ?? [];
  const curSrcIds: string[] = (frontmatter.source_ids || "")
    .replace(/[\[\]]/g, "")
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);

  const n = d.data as { note_id: string; title: string; relpath: string; md: string } | undefined;
  const editorLink = n ? `**[在 Paseo 编辑器打开 ${n.relpath}](${n.relpath})**` : "";

  if (!repo) {
    return (
      <View style={{ flex: 1, padding: pad, backgroundColor: c.surface0, alignItems: "center", justifyContent: "center" }}>
        <Text style={{ color: c.statusDanger, fontSize: 15 }}>
          当前工作区不是知识库仓库（缺 app/mcp.py），无法打开笔记。
        </Text>
      </View>
    );
  }

  async function act(key: string, fn: () => Promise<unknown>, okMsg?: string) {
    setBusy((s) => ({ ...s, [key]: true }));
    try {
      await fn();
      if (okMsg) toast.show(okMsg, { variant: "success" });
      await Promise.all([d.refetch(), rawQ.refetch()]);
    } catch (e) {
      toast.error((e as Error).message);
    }
    setBusy((s) => {
      const next = { ...s };
      delete next[key];
      return next;
    });
  }

  function setFmKey(key: string, value: string) {
    setEditMd((md) => {
      const text = md ?? raw;
      if (!text.startsWith("---")) return text;
      const end = text.indexOf("\n---", 3);
      if (end < 0) return text;
      const head = text.slice(0, end + 4);
      const rest = text.slice(end + 4);
      const re = new RegExp(`^${key}:.*$`, "m");
      const nextHead = re.test(head)
        ? head.replace(re, `${key}: ${value}`)
        : head.replace(/\n---\s*$/, `\n${key}: ${value}\n---`);
      return nextHead + rest;
    });
  }

  async function doSave() {
    if (editMd == null || saving) return;
    setSaving(true);
    try {
      await api(`/api/notes/${encodeURIComponent(noteId)}`, { method: "PUT", body: { md: editMd } });
      setEditMd(null);
      await Promise.all([d.refetch(), rawQ.refetch()]);
      toast.show("已保存（新版本已记录）", { variant: "success" });
    } catch (e) {
      toast.error((e as Error).message);
    }
    setSaving(false);
  }

  // 选中文字 → 服务端暂存 30 分钟 → 附件 picker（KB 笔记/来源）置顶，无需搜索词
  async function doStage() {
    if (sel == null || sel.end <= sel.start || editMd == null || staging || !repo || !n) return;
    const text = editMd.slice(sel.start, sel.end);
    setStaging(true);
    try {
      const r = await stageRpc({ repo, noteId, title: n.title, text });
      toast.show(`已暂存「${r.label}」：在 composer 的 📎 附件（KB 笔记/来源）里点它即可附加到消息`, {
        variant: "success",
      });
    } catch (e) {
      toast.error((e as Error).message);
    }
    setStaging(false);
  }

  async function doRegen(key?: string) {
    try {
      const r = (await api(`/api/notes/${encodeURIComponent(noteId)}/regenerate`, {
        method: "POST",
        body: key ? { key } : {},
      })) as { new_md: string; diff: string; changed: string[]; user_preserved?: boolean };
      setRegen({ key, diff: r.diff, changed: r.changed, new_md: r.new_md });
      if (!r.user_preserved) toast.show("注意：候选内容会丢失用户手写部分，确认后再应用");
    } catch (e) {
      toast.error((e as Error).message);
    }
  }

  async function doApplyRegen() {
    if (!regen) return;
    setBusy((s) => ({ ...s, applyRegen: true }));
    try {
      await api(`/api/notes/${encodeURIComponent(noteId)}/regenerate/apply`, {
        method: "POST",
        body: { md: regen.new_md },
      });
      setRegen(null);
      await Promise.all([d.refetch(), rawQ.refetch()]);
      toast.show("已应用重写（以 ai 身份记录版本）", { variant: "success" });
    } catch (e) {
      toast.error((e as Error).message);
    }
    setBusy((s) => {
      const next = { ...s };
      delete next.applyRegen;
      return next;
    });
  }

  if (d.isError) {
    return (
      <View style={{ flex: 1, padding: pad, backgroundColor: c.surface0, alignItems: "center", justifyContent: "center" }}>
        <Text style={{ color: c.statusDanger, fontSize: 15 }}>{(d.error as Error)?.message ?? "加载失败"}</Text>
      </View>
    );
  }
  if (!n) {
    return (
      <View style={{ flex: 1, padding: pad, backgroundColor: c.surface0, alignItems: "center", justifyContent: "center" }}>
        <Text style={{ color: c.foregroundMuted, fontSize: 15 }}>加载中…</Text>
      </View>
    );
  }

  const versions: Array<{ rev: number; ts?: string; actor?: string; note?: string }> =
    (versionsQ.data as { versions?: Array<{ rev: number; ts?: string; actor?: string; note?: string }> } | undefined)
      ?.versions ?? [];

  const selText = sel != null && editMd != null && sel.end > sel.start ? editMd.slice(sel.start, sel.end) : null;

  return (
    <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
      {/* 笔记标题（标签头是固定的「知识库笔记」，笔记名显示在内容里） */}
      <Text style={{ color: c.foreground, fontSize: 18, fontWeight: "700", marginBottom: 8 }} numberOfLines={2}>
        {n.title}
      </Text>

      {/* 操作行 */}
      <View style={{ flexDirection: "row", gap: 6, marginBottom: 10, flexWrap: "wrap" }}>
        <Pressable
          accessibilityRole="button"
          onPress={() => setEditMd(rawQ.data ? ((rawQ.data as { md?: string }).md ?? "") : raw)}
          disabled={rawQ.isLoading}
          style={chipBtn(c, editMd != null, rawQ.isLoading)}
        >
          <Text style={chipText(c, editMd != null)}>{editMd != null ? "取消编辑" : "编辑"}</Text>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          onPress={() => {
            setVersionsOpen((s) => !s);
            setViewRev(null);
          }}
          style={chipBtn(c, versionsOpen)}
        >
          <Text style={chipText(c, versionsOpen)}>版本历史</Text>
        </Pressable>
        <Pressable accessibilityRole="button" onPress={() => setAddSrcOpen((s) => !s)} style={chipBtn(c, addSrcOpen)}>
          <Text style={chipText(c, addSrcOpen)}>加来源</Text>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          disabled={!!busy.regenAll}
          onPress={() => void doRegen()}
          style={{ ...chipBtn(c, false, !!busy.regenAll) }}
        >
          <Text style={chipText(c)}>{busy.regenAll ? "重写中…" : "全文重写"}</Text>
        </Pressable>
        <Pressable accessibilityRole="button" onPress={() => void d.refetch()} style={chipBtn(c)}>
          <Text style={chipText(c)}>刷新</Text>
        </Pressable>
      </View>

      {/* 可视化编辑器：左源码（可选中）+ 右实时预览；窄布局下二选一 */}
      {editMd != null && (
        <View style={card(c)}>
          <View style={{ flexDirection: "row", alignItems: "center", gap: 6, marginBottom: 6 }}>
            <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600", flex: 1 }}>
              编辑（含 frontmatter；右侧实时预览，选中文字可附加到消息）
            </Text>
            {layout.compact && (
              <>
                <Pressable
                  accessibilityRole="button"
                  onPress={() => setCompactView("edit")}
                  style={chipBtn(c, compactView === "edit")}
                >
                  <Text style={chipText(c, compactView === "edit")}>源码</Text>
                </Pressable>
                <Pressable
                  accessibilityRole="button"
                  onPress={() => setCompactView("preview")}
                  style={chipBtn(c, compactView === "preview")}
                >
                  <Text style={chipText(c, compactView === "preview")}>预览</Text>
                </Pressable>
              </>
            )}
          </View>
          <View style={{ flexDirection: layout.compact ? "column" : "row", gap: 8 }}>
            {(layout.compact ? compactView === "edit" : true) && (
              <View style={{ flex: 1, minWidth: 0 }}>
                <TextInput
                  value={editMd}
                  onChangeText={(v) => {
                    setEditMd(v);
                  }}
                  onSelectionChange={(e) => setSel(e.nativeEvent.selection)}
                  multiline
                  numberOfLines={24}
                  autoCapitalize="none"
                  autoCorrect={false}
                  style={{ ...inputStyle(c), minHeight: 280, textAlignVertical: "top", fontSize: 12, fontFamily: "monospace" }}
                />
                {selText != null && (
                  <View style={{ flexDirection: "row", alignItems: "center", gap: 6, marginTop: 6 }}>
                    <Text style={{ color: c.foreground, fontSize: 12, flex: 1 }}>
                      已选中 {selText.length} 字（含 Markdown 标记）
                    </Text>
                    <Pressable
                      accessibilityRole="button"
                      disabled={staging}
                      onPress={() => void doStage()}
                      style={chipBtn(c, true, staging)}
                    >
                      <Text style={chipText(c, true)}>{staging ? "…" : "附加到消息"}</Text>
                    </Pressable>
                  </View>
                )}
              </View>
            )}
            {(layout.compact ? compactView === "preview" : true) && (
              <View
                style={{
                  flex: 1,
                  minWidth: 0,
                  borderWidth: 1,
                  borderColor: c.border,
                  borderRadius: 6,
                  backgroundColor: c.surface0,
                }}
              >
                <ScrollView style={{ maxHeight: 340 }}>
                  <View style={{ padding: 8 }}>
                    <KbMarkdown text={previewBody(editMd)} c={c} />
                  </View>
                </ScrollView>
              </View>
            )}
          </View>
          <Text style={{ ...muted(c, 11), marginTop: 6 }}>
            预览为近似渲染（引用编号等仅服务端转换）。附加到消息：在 composer 的 📎 附件（KB
            笔记/来源）里点「刚选中：《…》」即把所选文字带进发给 agent 的消息。
          </Text>
          <View style={{ flexDirection: "row", gap: 8, marginTop: 8, alignItems: "center" }}>
            <View style={{ flex: 1 }}>
              <Text style={muted(c, 11)}>标题（同步 frontmatter.title）</Text>
              <TextInput
                value={frontmatter.title ?? n.title}
                onChangeText={(v) => setFmKey("title", v)}
                autoCapitalize="none"
                style={inputStyle(c)}
              />
            </View>
            <Pressable
              accessibilityRole="button"
              disabled={saving}
              onPress={() => void doSave()}
              style={{ ...chipBtn(c, true, saving), alignSelf: "flex-end" }}
            >
              <Text style={chipText(c, true)}>{saving ? "…" : "保存"}</Text>
            </Pressable>
          </View>
        </View>
      )}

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
        <Text style={{ color: c.foregroundMuted, fontSize: 13, marginTop: 4 }}>
          点击上面的文件链接即在本应用打开该笔记文件：Markdown 面板切到 Source 视图就是 Paseo 编辑器。
        </Text>
        <Text selectable style={{ color: c.foregroundMuted, fontSize: 13, marginTop: 4 }}>
          {n.relpath}
        </Text>
      </View>

      {/* 分类 */}
      <Text style={sectionTitle(c)}>分类</Text>
      <View style={{ ...card(c), flexDirection: "row", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
        <Text style={muted(c, 12)}>
          当前：{flatCats.find((x) => x.id === curCat)?.name ?? "未分类"}
        </Text>
        {flatCats.map((cat) => (
          <Pressable
            key={cat.id}
            accessibilityRole="button"
            disabled={!!busy[`cat-${cat.id}`] || cat.id === curCat}
            onPress={() =>
              void act(
                `cat-${cat.id}`,
                () =>
                  api("/api/categories/items/move", {
                    method: "POST",
                    body: { item_kind: "note", item_id: noteId, to_cat: cat.id, from_cat: curCat },
                  }),
                `已移入「${cat.name}」`,
              )
            }
            style={chipBtn(c, cat.id === curCat, cat.id === curCat || !!busy[`cat-${cat.id}`])}
          >
            <Text style={chipText(c, cat.id === curCat)}>{cat.name}</Text>
          </Pressable>
        ))}
      </View>

      {/* 重写候选 diff */}
      {regen && (
        <View style={{ ...card(c), borderColor: c.accent }}>
          <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600" }}>
            重写候选（{regen.changed.map((k) => AUTO_LABELS.find((l) => l[0] === k)?.[1] ?? k).join(" / ")}）
          </Text>
          <Text
            selectable
            style={{
              color: c.foregroundMuted,
              fontSize: 11,
              fontFamily: "monospace",
              lineHeight: 15,
              marginTop: 6,
              maxHeight: 260,
            }}
          >
            {regen.diff}
          </Text>
          <View style={{ flexDirection: "row", gap: 6, marginTop: 8, justifyContent: "flex-end" }}>
            <Pressable accessibilityRole="button" onPress={() => setRegen(null)} style={chipBtn(c)}>
              <Text style={chipText(c)}>取消</Text>
            </Pressable>
            <Pressable
              accessibilityRole="button"
              disabled={!!busy.applyRegen}
              onPress={() => void doApplyRegen()}
              style={{ ...chipBtn(c, true, !!busy.applyRegen) }}
            >
              <Text style={chipText(c, true)}>{busy.applyRegen ? "…" : "应用"}</Text>
            </Pressable>
          </View>
        </View>
      )}

      {/* 单节重写 */}
      <Text style={sectionTitle(c)}>单节重写</Text>
      <View style={{ ...card(c), flexDirection: "row", flexWrap: "wrap", gap: 6, alignItems: "center" }}>
        {AUTO_LABELS.filter(([k]) => autoKeys.includes(k)).map(([k, label]) => (
          <Pressable
            key={k}
            accessibilityRole="button"
            disabled={!!busy[`regen-${k}`] || !!regen}
            onPress={() => void doRegen(k)}
            style={chipBtn(c, false, !!busy[`regen-${k}`] || !!regen)}
          >
            <Text style={chipText(c)}>{busy[`regen-${k}`] ? "…" : label}</Text>
          </Pressable>
        ))}
        {autoKeys.length === 0 && <Text style={muted(c)}>该笔记没有 AI 自动区块（纯手写笔记）。</Text>}
      </View>

      {/* 加来源 */}
      {addSrcOpen && (
        <View style={card(c)}>
          <Text style={muted(c, 12)}>
            加入后以全部来源重新生成笔记内容（现有用户手写区保留）。当前来源：
            {curSrcIds.length ? curSrcIds.join(", ") : "（无）"}
          </Text>
          <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 6, marginTop: 8 }}>
            {srcs.map((s) => (
              <Pressable
                key={s.id}
                accessibilityRole="button"
                disabled={curSrcIds.includes(s.id) || !!busy[`add-${s.id}`]}
                onPress={() =>
                  void act(
                    `add-${s.id}`,
                    () =>
                      api(`/api/notes/${encodeURIComponent(noteId)}/add-source`, {
                        method: "POST",
                        body: { source_id: s.id },
                      }),
                    `已加入来源并重新生成`,
                  )
                }
                style={chipBtn(c, false, curSrcIds.includes(s.id) || !!busy[`add-${s.id}`])}
              >
                <Text style={chipText(c)}>{busy[`add-${s.id}`] ? "…" : (s.title || s.id).slice(0, 24)}</Text>
              </Pressable>
            ))}
            {srcs.length === 0 && <Text style={muted(c)}>还没有来源（先去「来源」页添加）。</Text>}
          </View>
        </View>
      )}

      {/* 版本历史 */}
      {versionsOpen && (
        <View style={card(c)}>
          <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600", marginBottom: 6 }}>版本历史</Text>
          {versionsQ.isLoading && <Text style={muted(c)}>加载…</Text>}
          {versions.length === 0 && !versionsQ.isLoading && <Text style={muted(c)}>还没有版本记录。</Text>}
          {versions.map((v) => (
            <View
              key={v.rev}
              style={{
                flexDirection: "row",
                alignItems: "center",
                gap: 8,
                paddingVertical: 3,
                borderBottomWidth: 1,
                borderBottomColor: c.border,
              }}
            >
              <Pressable
                accessibilityRole="button"
                onPress={() => setViewRev(viewRev === v.rev ? null : v.rev)}
                style={{ flex: 1 }}
              >
                <Text style={{ color: c.accent, fontSize: 13 }}>
                  #{v.rev} · {v.ts ? String(v.ts).slice(0, 16).replace("T", " ") : ""} · {String(v.actor ?? "")}
                  {v.note ? ` · ${String(v.note)}` : ""}
                </Text>
              </Pressable>
              <Pressable
                accessibilityRole="button"
                onPress={() => setViewRev(viewRev === v.rev ? null : v.rev)}
                style={chipBtn(c)}
              >
                <Text style={chipText(c)}>{viewRev === v.rev ? "收起" : "查看"}</Text>
              </Pressable>
            </View>
          ))}
          {viewRev != null && (
            <View style={{ marginTop: 8 }}>
              {revQ.isLoading && <Text style={muted(c)}>加载版本内容…</Text>}
              {revQ.data && (
                <>
                  <Text
                    selectable
                    style={{
                      color: c.foregroundMuted,
                      fontSize: 11,
                      fontFamily: "monospace",
                      lineHeight: 15,
                      maxHeight: 200,
                    }}
                  >
                    {((revQ.data as { md?: string }).md ?? "").slice(0, 2000)}
                  </Text>
                  <View style={{ flexDirection: "row", justifyContent: "flex-end", marginTop: 6 }}>
                    <Pressable
                      accessibilityRole="button"
                      onPress={() => setEditMd(((revQ.data as { md?: string }).md ?? "") as string)}
                      style={chipBtn(c, true)}
                    >
                      <Text style={chipText(c, true)}>载入编辑器</Text>
                    </Pressable>
                  </View>
                </>
              )}
              <Text style={muted(c, 11)}>「载入编辑器」把该版本内容放进上方编辑器，检查后保存即恢复。</Text>
            </View>
          )}
        </View>
      )}

      {/* 笔记正文：Markdown 预览 + 原生表格（服务端已剥 frontmatter 与 auto 标记、引用锚点已转编号） */}
      <KbMarkdown text={n.md} c={c} />
    </ScrollView>
  );
}
