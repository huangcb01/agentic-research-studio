/** 知识库笔记面板：分类树（可折叠）→ 详情（Markdown 预览 / 面板内编辑 / 改分类 / 加来源 / 重写 / 版本历史）。 */
import { useQuery } from "@tanstack/react-query";
import {
  openExternalUrl,
  useRpc,
  useWorkspace,
  type PluginWorkspacePanelProps,
} from "@getpaseo/plugin/client";
import { Markdown, TextInput, useToast } from "@getpaseo/plugin/client/ui";
import { useState } from "react";
import { Alert, Pressable, ScrollView, Text, View } from "react-native";
import { kbNote, kbNotes } from "../shared/kb";
import { card, chipBtn, chipText, inputStyle, muted, sectionTitle, useKbApi } from "./kb-ui";

interface FileRow {
  name: string;
  size?: number;
  kind?: string;
  url?: string;
}

interface NoteRow {
  id: string;
  title?: string;
  status?: string;
  created_at?: string;
  updated_at?: string;
  source_ids?: string[];
  category_id?: string;
  files?: FileRow[];
}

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

function fmtSize(n?: number): string {
  if (n === undefined || n === null) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
}

function fileIcon(name: string): string {
  const e = (name.toLowerCase().split(".").pop() ?? "");
  if (e === "pdf") return "📕";
  if (e === "md" || e === "markdown" || e === "txt") return "📄";
  if (["png", "jpg", "jpeg", "gif", "webp", "svg"].includes(e)) return "🖼️";
  if (["pptx", "ppt", "docx", "doc"].includes(e)) return "📙";
  if (["zip", "tar", "gz"].includes(e)) return "📦";
  return "📎";
}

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

// ---------------- 详情视图 ----------------

function NoteDetail({
  theme,
  layout,
  workspaceId,
  noteId,
  onBack,
  onSaved,
}: {
  theme: PluginWorkspacePanelProps["theme"];
  layout: PluginWorkspacePanelProps["layout"];
  workspaceId: string;
  noteId: string;
  onBack(): void;
  onSaved(): void;
}) {
  const noteRpc = useRpc(kbNote);
  const toast = useToast();
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));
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

  async function act(key: string, fn: () => Promise<unknown>, okMsg?: string) {
    setBusy((s) => ({ ...s, [key]: true }));
    try {
      await fn();
      if (okMsg) toast.show(okMsg, { variant: "success" });
      await Promise.all([d.refetch(), rawQ.refetch()]);
      onSaved();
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
      onSaved();
    } catch (e) {
      toast.error((e as Error).message);
    }
    setSaving(false);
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
      onSaved();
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

  return (
    <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
      <View style={{ flexDirection: "row", alignItems: "center", marginBottom: 8, gap: 8 }}>
        <Pressable
          accessibilityRole="button"
          onPress={onBack}
          style={{ backgroundColor: c.surface2, borderRadius: 6, paddingVertical: 4, paddingHorizontal: 8 }}
        >
          <Text style={{ color: c.foreground, fontSize: 14 }}>← 笔记</Text>
        </Pressable>
        <Text style={{ color: c.foreground, fontSize: 17, fontWeight: "700", flex: 1 }} numberOfLines={2}>
          {n.title}
        </Text>
      </View>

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

      {/* 编辑器 */}
      {editMd != null && (
        <View style={card(c)}>
          <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600", marginBottom: 6 }}>
            编辑（含 frontmatter，保存经 API 入库并记录版本）
          </Text>
          <TextInput
            value={editMd}
            onChangeText={(v) => {
              setEditMd(v);
            }}
            multiline
            numberOfLines={16}
            autoCapitalize="none"
            autoCorrect={false}
            style={{ ...inputStyle(c), minHeight: 220, textAlignVertical: "top", fontSize: 12, fontFamily: "monospace" }}
          />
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

      <Markdown>{n.md}</Markdown>
    </ScrollView>
  );
}

// ---------------- 面板 ----------------

export function KbNotesPanel({
  theme,
  layout,
  navigation,
  workspaceId,
  sel,
  onSelect,
}: PluginWorkspacePanelProps & { sel: string | null; onSelect: (sel: string | null) => void }) {
  const notesRpc = useRpc(kbNotes);
  const toast = useToast();
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));
  const api = useKbApi(repo);

  const q = useQuery({
    queryKey: ["kb-notes", repo],
    queryFn: () => notesRpc({ repo: repo as string }),
    enabled: !!repo,
    refetchInterval: 120_000,
    staleTime: 30_000,
  });

  // 新建笔记：来源多选
  const srcsQ = useQuery({
    queryKey: ["kb-srcs-lite", repo],
    queryFn: () =>
      api("/api/sources?limit=100") as Promise<{ sources: Array<{ id: string; title?: string; status?: string }> }>,
    enabled: !!repo,
    staleTime: 120_000,
  });

  const pad = layout.compact ? 10 : 12;
  const c = theme.colors;
  const notes = (q.data as { notes?: NoteRow[] } | undefined)?.notes ?? [];

  // 可折叠树：每级（分类各层 + 笔记文件行）都能展开/收起，默认全部收起
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const toggle = (id: string) =>
    setExpanded((s) => {
      const next = { ...s };
      if (next[id]) delete next[id];
      else next[id] = true;
      return next;
    });
  const openFile = (n: NoteRow, f: FileRow) => {
    if (f.kind === "note" || !f.url) {
      onSelect(n.id);
      return;
    }
    void openExternalUrl(f.url);
  };

  // 新建笔记表单
  const [newTitle, setNewTitle] = useState("");
  const [pickSrc, setPickSrc] = useState<Record<string, boolean>>({});
  const [creating, setCreating] = useState(false);
  const srcs: Array<{ id: string; title?: string; status?: string }> =
    (srcsQ.data as { sources?: Array<{ id: string; title?: string; status?: string }> } | undefined)?.sources ?? [];

  async function createNote() {
    const title = newTitle.trim() || "未命名笔记";
    if (creating) return;
    setCreating(true);
    try {
      const sids = Object.keys(pickSrc).filter((k) => pickSrc[k]);
      const r = (await api("/api/notes", {
        method: "POST",
        body: { title, source_ids: sids },
      })) as { note_id: string };
      toast.show("笔记已生成", { variant: "success" });
      setNewTitle("");
      setPickSrc({});
      void q.refetch();
      onSelect(r.note_id);
    } catch (e) {
      toast.error((e as Error).message);
    }
    setCreating(false);
  }

  if (sel) {
    return (
      <NoteDetail
        theme={theme}
        layout={layout}
        workspaceId={workspaceId}
        noteId={sel}
        onBack={() => onSelect(null)}
        onSaved={() => void q.refetch()}
      />
    );
  }

  // ---------- 列表（按分类树分组，每级可展开/收起，默认全收起） ----------
  const cats: CatNode[] = (q.data as { categories?: CatNode[] } | undefined)?.categories ?? [];
  const knownCats = new Set<string>();
  (function walk(nodes: CatNode[]) {
    for (const node of nodes || []) {
      knownCats.add(node.id);
      walk(node.children ?? []);
    }
  })(cats);
  const byCat = new Map<string, NoteRow[]>();
  const uncategorized: NoteRow[] = [];
  for (const n of notes) {
    if (n.category_id && knownCats.has(n.category_id)) {
      const arr = byCat.get(n.category_id);
      if (arr) arr.push(n);
      else byCat.set(n.category_id, [n]);
    } else {
      // 未设分类，或指向已删除分类 → 兜底
      uncategorized.push(n);
    }
  }
  const catHeader = (node: CatNode, depth: number, count: number) => {
    const isOpen = !!expanded[node.id];
    return (
      <Pressable
        key={node.id}
        accessibilityRole="button"
        onPress={() => toggle(node.id)}
        style={{
          flexDirection: "row",
          alignItems: "center",
          marginTop: 10,
          marginBottom: 6,
          marginLeft: depth * 14,
          backgroundColor: c.surface2,
          borderRadius: 6,
          paddingVertical: 6,
          paddingHorizontal: 8,
          gap: 6,
        }}
      >
        <Text style={{ color: c.foregroundMuted, fontSize: 12, width: 14, textAlign: "center" }}>
          {isOpen ? "▾" : "▸"}
        </Text>
        <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "700", flex: 1 }}>📁 {node.name}</Text>
        <Text style={{ color: c.foregroundMuted, fontSize: 12 }}>{count > 0 ? `${count} 篇` : "暂无笔记"}</Text>
      </Pressable>
    );
  };
  const renderCatTree = (nodes: CatNode[], depth: number) =>
    (nodes || []).map((node) => {
      const list = byCat.get(node.id) ?? [];
      const isOpen = !!expanded[node.id];
      return (
        <View key={node.id}>
          {catHeader(node, depth, list.length)}
          {isOpen && (
            <>
              {list.map(renderNote)}
              {renderCatTree(node.children ?? [], depth + 1)}
            </>
          )}
        </View>
      );
    });
  const renderNote = (n: NoteRow) => {
    const files = n.files ?? [];
    const isCollapsed = !expanded[n.id]; // 默认收起
    return (
      <View
        key={n.id}
        style={{
          backgroundColor: c.surface1,
          borderRadius: 8,
          marginBottom: 6,
          borderWidth: 1,
          borderColor: c.border,
          overflow: "hidden",
        }}
      >
        <View style={{ flexDirection: "row", alignItems: "center", padding: 10, gap: 4 }}>
          <Pressable
            accessibilityRole="button"
            hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
            onPress={() => toggle(n.id)}
          >
            <Text style={{ color: c.foregroundMuted, fontSize: 13, width: 16, textAlign: "center" }}>
              {isCollapsed ? "▸" : "▾"}
            </Text>
          </Pressable>
          <Pressable accessibilityRole="button" style={{ flex: 1 }} onPress={() => onSelect(n.id)}>
            <Text style={{ color: c.foreground, fontSize: 15, fontWeight: "600" }} numberOfLines={2}>
              {n.title || n.id}
            </Text>
            <Text style={{ color: c.foregroundMuted, fontSize: 13, marginTop: 3 }}>
              {n.updated_at ? `更新于 ${String(n.updated_at).slice(0, 16).replace("T", " ")} UTC` : ""}
              {n.source_ids?.length ? ` · ${n.source_ids.length} 个来源` : ""}
              {files.length ? ` · ${files.length} 个文件` : ""}
            </Text>
          </Pressable>
        </View>
        {!isCollapsed && files.length > 0 && (
          <View
            style={{
              borderTopWidth: 1,
              borderTopColor: c.border,
              backgroundColor: c.surface0,
              paddingVertical: 4,
            }}
          >
            {files.map((f) => (
              <Pressable
                key={f.name}
                accessibilityRole="button"
                onPress={() => openFile(n, f)}
                style={{
                  flexDirection: "row",
                  alignItems: "center",
                  paddingVertical: 4,
                  paddingHorizontal: 10,
                  paddingLeft: 34,
                  gap: 6,
                }}
              >
                <Text style={{ fontSize: 13, width: 18 }}>{f.kind === "note" ? "📝" : fileIcon(f.name)}</Text>
                <Text
                  style={{
                    color: f.kind === "note" ? c.foreground : c.foregroundMuted,
                    fontSize: 13,
                    flex: 1,
                  }}
                  numberOfLines={1}
                >
                  {f.name}
                </Text>
                <Text style={{ color: c.foregroundMuted, fontSize: 12 }}>{fmtSize(f.size)}</Text>
              </Pressable>
            ))}
          </View>
        )}
      </View>
    );
  };

  return (
    <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
      <View style={{ flexDirection: "row", alignItems: "center", marginBottom: 10 }}>
        <Text style={{ color: c.foreground, fontSize: 19, fontWeight: "700", flex: 1 }}>
          知识库笔记 · {notes.length}
        </Text>
        <Pressable
          accessibilityRole="button"
          onPress={() => void q.refetch()}
          style={{ backgroundColor: c.surface2, borderRadius: 6, paddingVertical: 4, paddingHorizontal: 10 }}
        >
          <Text style={{ color: c.foreground, fontSize: 14 }}>{q.isFetching ? "…" : "刷新"}</Text>
        </Pressable>
      </View>

      {/* 新建笔记 */}
      <View style={card(c)}>
        <Text style={{ color: c.foreground, fontSize: 13, fontWeight: "600", marginBottom: 6 }}>新建笔记</Text>
        <TextInput
          value={newTitle}
          onChangeText={setNewTitle}
          placeholder="笔记标题（不选来源则建空白笔记）"
          placeholderTextColor={c.foregroundMuted}
          autoCapitalize="none"
          style={{ ...inputStyle(c), marginBottom: 6 }}
        />
        {srcs.length > 0 && (
          <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 4, marginBottom: 6 }}>
            {srcs.slice(0, 12).map((s) => (
              <Pressable
                key={s.id}
                accessibilityRole="button"
                onPress={() => setPickSrc((m) => ({ ...m, [s.id]: !m[s.id] }))}
                style={chipBtn(c, !!pickSrc[s.id])}
              >
                <Text style={chipText(c, !!pickSrc[s.id])}>{(s.title || s.id).slice(0, 18)}</Text>
              </Pressable>
            ))}
          </View>
        )}
        <View style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
          <Text style={muted(c, 11)}>生成走 AI（1-2 分钟）</Text>
          <View style={{ flex: 1 }} />
          <Pressable
            accessibilityRole="button"
            disabled={creating}
            onPress={() => void createNote()}
            style={{ ...chipBtn(c, true, creating) }}
          >
            <Text style={chipText(c, true)}>{creating ? "生成中…" : "生成笔记"}</Text>
          </Pressable>
        </View>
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
      {notes.length === 0 && cats.length === 0 && !q.isLoading && (
        <Text style={{ color: c.foregroundMuted, fontSize: 14 }}>
          暂无笔记。在雷达页点「入库」后自动生成，或用上方表单新建。
        </Text>
      )}

      {renderCatTree(cats, 0)}
      {uncategorized.length > 0 && (
        <View>
          {catHeader({ id: "__uncat__", name: "未分类" }, 0, uncategorized.length)}
          {expanded["__uncat__"] && uncategorized.map(renderNote)}
        </View>
      )}
    </ScrollView>
  );
}
