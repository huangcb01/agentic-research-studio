/** 知识库分类面板：分类树（新建/子分类/改名/移动/合并/锁定/重聚类）+ 条目移动 + 编译 Wiki。 */
import { useQuery } from "@tanstack/react-query";
import { useWorkspace, type PluginWorkspacePanelProps } from "@getpaseo/plugin/client";
import { TextInput, useToast } from "@getpaseo/plugin/client/ui";
import { useEffect, useState } from "react";
import { Pressable, ScrollView, Text, View } from "react-native";
import { KbMarkdown } from "./kb-markdown";
import { chipBtn, chipText, card, inputStyle, muted, sectionTitle, useKbApi, type Colors } from "./kb-ui";

interface CatNode {
  id: string;
  name: string;
  user_locked?: boolean;
  description?: string;
  items?: unknown[];
  children?: CatNode[];
}
interface ItemRow {
  item_kind: string;
  item_id: string;
  origin?: string;
  source_title?: string;
  note_title?: string;
}

function flatten(nodes: CatNode[], acc: CatNode[] = []): CatNode[] {
  for (const n of nodes || []) {
    acc.push(n);
    flatten(n.children ?? [], acc);
  }
  return acc;
}
function subtreeOf(nodes: CatNode[], id: string, acc = new Set<string>()): Set<string> {
  for (const n of nodes || []) {
    if (n.id === id) {
      for (const x of flatten([n])) acc.add(x.id);
      return acc;
    }
    subtreeOf(n.children ?? [], id, acc);
  }
  return acc;
}

const OPS: Array<{ key: string; label: string }> = [
  { key: "child", label: "＋子" },
  { key: "rename", label: "改名" },
  { key: "lock", label: "锁" },
  { key: "merge", label: "并入" },
  { key: "move", label: "移动" },
];

export function KbCatsPanel({ theme, layout, workspaceId }: PluginWorkspacePanelProps) {
  const toast = useToast();
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));
  const api = useKbApi(repo);

  const treeQ = useQuery({
    queryKey: ["kb-cats-tree", repo],
    queryFn: () => api("/api/categories/tree") as Promise<{ tree: CatNode[] }>,
    enabled: !!repo,
    staleTime: 30_000,
  });
  const [sel, setSel] = useState<string | null>(null);
  const itemsQ = useQuery({
    queryKey: ["kb-cats-items", repo, sel],
    queryFn: () => api(`/api/categories/${encodeURIComponent(sel as string)}/items`) as Promise<{ items: ItemRow[] }>,
    enabled: !!repo && !!sel,
    staleTime: 30_000,
  });
  const [compileOpen, setCompileOpen] = useState(false);
  const [compilePending, setCompilePending] = useState(false);
  const compileQ = useQuery({
    queryKey: ["kb-compile", repo, sel, compileOpen],
    queryFn: () => api(`/api/compile/${encodeURIComponent(sel as string)}`) as Promise<{ md: string; rev?: number; ts?: string }>,
    enabled: !!repo && !!sel && compileOpen,
    staleTime: 0,
    // 编译是后台 job（1-2 分钟）：发起过编译就每 5s 轮询直到拿到新产物；从未编译（404）则停
    refetchInterval: (query) => {
      if (query.state.error && /not compiled|404/i.test((query.state.error as Error).message ?? "")) return false;
      if (query.state.data && !compilePending) return false;
      return 5_000;
    },
  });
  useEffect(() => {
    if (compilePending && compileQ.data) setCompilePending(false);
  }, [compilePending, compileQ.data]);

  const [editMode, setEditMode] = useState<Record<string, string>>({});
  const [editVal, setEditVal] = useState<Record<string, string>>({});
  const [topVal, setTopVal] = useState("");
  const [itemPick, setItemPick] = useState<{ kind: string; id: string; from: string } | null>(null);
  const [busy, setBusy] = useState<Record<string, boolean>>({});

  const pad = layout.compact ? 10 : 12;
  const c = theme.colors;
  const tree: CatNode[] = (treeQ.data as { tree?: CatNode[] } | undefined)?.tree ?? [];
  const all = flatten(tree);
  const items: ItemRow[] = (itemsQ.data as { items?: ItemRow[] } | undefined)?.items ?? [];

  async function act(key: string, fn: () => Promise<unknown>, okMsg?: string) {
    setBusy((s) => ({ ...s, [key]: true }));
    try {
      await fn();
      if (okMsg) toast.show(okMsg, { variant: "success" });
      void treeQ.refetch();
      if (sel) void itemsQ.refetch();
    } catch (e) {
      toast.error((e as Error).message);
    }
    setBusy((s) => {
      const n = { ...s };
      delete n[key];
      return n;
    });
  }

  const opBtn = (c2: Colors, label: string, onPress: () => void, disabled = false) => (
    <Pressable accessibilityRole="button" disabled={disabled} onPress={onPress} style={chipBtn(c2, false, disabled)}>
      <Text style={{ ...chipText(c2), fontSize: 12 }}>{label}</Text>
    </Pressable>
  );

  const targetChips = (
    excludeId: string,
    showRoot: boolean,
    onPick: (target: string | null) => void,
  ) => (
    <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 6, marginTop: 6 }}>
      {showRoot && (
        <Pressable accessibilityRole="button" onPress={() => onPick(null)} style={chipBtn(c)}>
          <Text style={chipText(c)}>顶层</Text>
        </Pressable>
      )}
      {all
        .filter((n) => !subtreeOf(tree, excludeId).has(n.id))
        .map((n) => (
          <Pressable key={n.id} accessibilityRole="button" onPress={() => onPick(n.id)} style={chipBtn(c)}>
            <Text style={chipText(c)}>{n.name}</Text>
          </Pressable>
        ))}
    </View>
  );

  const nodeBlock = (node: CatNode, depth: number) => {
    const mode = editMode[node.id] || "";
    const locked = !!node.user_locked;
    return (
      <View key={node.id} style={{ marginLeft: depth * 12, marginBottom: 4 }}>
        <View
          style={{
            flexDirection: "row",
            alignItems: "center",
            backgroundColor: sel === node.id ? c.surface2 : c.surface1,
            borderRadius: 6,
            paddingVertical: 5,
            paddingHorizontal: 8,
            gap: 6,
          }}
        >
          <Pressable accessibilityRole="button" style={{ flex: 1 }} onPress={() => setSel(node.id === sel ? null : node.id)}>
            <Text style={{ color: c.foreground, fontSize: 14, fontWeight: "600" }} numberOfLines={1}>
              {locked ? "🔒 " : ""}📁 {node.name}
              <Text style={muted(c, 12)}> · {node.items?.length ?? 0}</Text>
            </Text>
          </Pressable>
          {OPS.map((op) =>
            op.key === "lock" ? (
              opBtn(c, locked ? "解锁" : "锁定", () =>
                void act(`${node.id}-lock`, () => api(`/api/categories/${node.id}/lock`, { method: "POST", body: { locked: !locked } }), "ok"),
              !!busy[`${node.id}-lock`])
            ) : (
              opBtn(c, op.label, () => setEditMode((s) => ({ ...s, [node.id]: op.key })), !!Object.keys(editMode).length)
            ),
          )}
        </View>

        {(mode === "child" || mode === "rename") && (
          <View style={{ flexDirection: "row", gap: 6, marginTop: 4 }}>
            <TextInput
              value={editVal[node.id] ?? ""}
              onChangeText={(v) => setEditVal((s) => ({ ...s, [node.id]: v }))}
              placeholder={mode === "child" ? "新子分类名" : "新名称"}
              placeholderTextColor={c.foregroundMuted}
              autoCapitalize="none"
              style={{ ...inputStyle(c), flex: 1 }}
            />
            {opBtn(
              c,
              "确定",
              () =>
                void act(
                  `${node.id}-${mode}`,
                  async () => {
                    const name = (editVal[node.id] ?? "").trim();
                    if (!name) throw new Error("名称不能为空");
                    if (mode === "child") await api("/api/categories", { method: "POST", body: { name, parent_id: node.id } });
                    else await api(`/api/categories/${node.id}/rename`, { method: "POST", body: { name } });
                    setEditMode((s) => {
                      const n = { ...s };
                      delete n[node.id];
                      return n;
                    });
                  },
                  mode === "child" ? "子分类已创建" : "已重命名",
                ),
              !!busy[`${node.id}-${mode}`],
            )}
            {opBtn(c, "取消", () => setEditMode((s) => { const n = { ...s }; delete n[node.id]; return n; }))}
          </View>
        )}
        {mode === "merge" && (
          <View style={{ backgroundColor: c.surface1, borderRadius: 6, padding: 8, marginTop: 4 }}>
            <Text style={muted(c, 12)}>把「{node.name}」并入：</Text>
            {targetChips(node.id, false, (t) => {
              if (!t) {
                toast.show("目标必须是一个现有分类");
                return;
              }
              void act(
                `${node.id}-merge`,
                async () => {
                  await api(`/api/categories/${node.id}/merge`, { method: "POST", body: { into: t } });
                  setEditMode((s) => {
                    const n = { ...s };
                    delete n[node.id];
                    return n;
                  });
                  if (sel === node.id) setSel(null);
                },
                "已合并",
              );
            })}
          </View>
        )}
        {mode === "move" && (
          <View style={{ backgroundColor: c.surface1, borderRadius: 6, padding: 8, marginTop: 4 }}>
            <Text style={muted(c, 12)}>把「{node.name}」移到：</Text>
            {targetChips(node.id, true, (t) => {
              void act(
                `${node.id}-move`,
                async () => {
                  await api(`/api/categories/${node.id}/move`, { method: "POST", body: { parent_id: t ?? "" } });
                  setEditMode((s) => {
                    const n = { ...s };
                    delete n[node.id];
                    return n;
                  });
                },
                "已移动",
              );
            })}
          </View>
        )}

        {(node.children ?? []).map((ch) => nodeBlock(ch, depth + 1))}
      </View>
    );
  };

  const selNode = sel ? all.find((n) => n.id === sel) : null;

  return (
    <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
      <View style={{ flexDirection: "row", alignItems: "center", gap: 8, marginBottom: 10 }}>
        <Text style={{ color: c.foreground, fontSize: 19, fontWeight: "700", flex: 1 }}>分类</Text>
        <Pressable
          accessibilityRole="button"
          onPress={() =>
            void act(
              "recluster",
              () => api("/api/categories/recluster", { method: "POST" }),
              "重聚类已发起（全库 embed + 命名，需几分钟）",
            )
          }
          disabled={!!busy.recluster}
          style={chipBtn(c)}
        >
          <Text style={chipText(c)}>{busy.recluster ? "…" : "重聚类"}</Text>
        </Pressable>
        <Pressable accessibilityRole="button" onPress={() => void treeQ.refetch()} style={chipBtn(c)}>
          <Text style={chipText(c)}>{treeQ.isFetching ? "…" : "刷新"}</Text>
        </Pressable>
      </View>

      <View style={{ flexDirection: "row", gap: 6, marginBottom: 10 }}>
        <TextInput
          value={topVal}
          onChangeText={setTopVal}
          placeholder="新建顶层分类…"
          placeholderTextColor={c.foregroundMuted}
          autoCapitalize="none"
          style={{ ...inputStyle(c), flex: 1 }}
        />
        <Pressable
          accessibilityRole="button"
          disabled={!topVal.trim() || !!busy.top}
          onPress={() => {
            const name = topVal.trim();
            setTopVal("");
            void act("top", () => api("/api/categories", { method: "POST", body: { name, parent_id: "" } }), "分类已创建");
          }}
          style={{ ...chipBtn(c, true, !topVal.trim() || !!busy.top) }}
        >
          <Text style={chipText(c, true)}>＋ 新建</Text>
        </Pressable>
      </View>

      {treeQ.isError && <Text style={{ color: c.statusDanger, fontSize: 14 }}>{(treeQ.error as Error)?.message}</Text>}
      {tree.length === 0 && !treeQ.isLoading && <Text style={muted(c)}>还没有分类。新建一个，或等自动分类。</Text>}
      {tree.map((n) => nodeBlock(n, 0))}

      {/* ---------- 选中分类：条目 + 编译 ---------- */}
      {selNode && (
        <>
          <Text style={sectionTitle(c)}>「{selNode.name}」的内容（{items.length}）</Text>
          <View style={card(c)}>
            {items.length === 0 && <Text style={muted(c)}>空分类</Text>}
            {items.map((it) => (
              <View key={it.item_id} style={{ flexDirection: "row", alignItems: "center", gap: 6, marginBottom: 6 }}>
                <Text style={{ fontSize: 13, width: 20 }}>{it.item_kind === "note" ? "📝" : "📄"}</Text>
                <Text style={{ color: c.foreground, fontSize: 13, flex: 1 }} numberOfLines={1}>
                  {it.note_title || it.source_title || it.item_id}
                  <Text style={muted(c, 11)}> · {it.origin === "user" ? "手动" : "自动"}</Text>
                </Text>
                {opBtn(
                  c,
                  "→",
                  () => setItemPick({ kind: it.item_kind, id: it.item_id, from: sel as string }),
                )}
              </View>
            ))}
            {itemPick && itemPick.from === sel && (
              <View style={{ backgroundColor: c.surface0, borderRadius: 6, padding: 8, marginTop: 4 }}>
                <Text style={muted(c, 12)}>移动到：</Text>
                {targetChips(itemPick.from, false, (t) => {
                  if (!t) {
                    toast.show("目标必须是一个现有分类");
                    return;
                  }
                  void act(
                    `item-${itemPick.id}`,
                    () =>
                      api("/api/categories/items/move", {
                        method: "POST",
                        body: { item_kind: itemPick.kind, item_id: itemPick.id, to_cat: t, from_cat: itemPick.from },
                      }),
                    "已移动",
                  );
                  setItemPick(null);
                })}
              </View>
            )}
          </View>

          <Text style={sectionTitle(c)}>编译 Wiki</Text>
          <View style={card(c)}>
            <View style={{ flexDirection: "row", gap: 6, flexWrap: "wrap" }}>
              <Pressable
                accessibilityRole="button"
                disabled={!!busy.compile}
                onPress={() =>
                  void act(
                    "compile",
                    async () => {
                      await api(`/api/compile/${sel}`, { method: "POST" });
                      setCompilePending(true);
                      setCompileOpen(true);
                    },
                    "编译已发起（LLM 汇总，需 1-2 分钟）",
                  )
                }
                style={chipBtn(c, true, !!busy.compile)}
              >
                <Text style={chipText(c, true)}>{busy.compile ? "…" : "重新编译"}</Text>
              </Pressable>
              <Pressable accessibilityRole="button" onPress={() => setCompileOpen((s) => !s)} style={chipBtn(c)}>
                <Text style={chipText(c)}>{compileOpen ? "收起编译页" : "查看编译页"}</Text>
              </Pressable>
            </View>
            {compileOpen && (
              <View style={{ marginTop: 10 }}>
                {compileQ.isLoading && <Text style={muted(c)}>加载编译页…（若还没编译过，点「重新编译」）</Text>}
                {compileQ.isError && (
                  <Text style={{ color: c.statusDanger, fontSize: 13 }}>
                    {(compileQ.error as Error)?.message ?? "加载失败"}
                  </Text>
                )}
                {compileQ.data && <KbMarkdown text={(compileQ.data as { md: string }).md} c={c} />}
              </View>
            )}
          </View>
        </>
      )}
    </ScrollView>
  );
}
