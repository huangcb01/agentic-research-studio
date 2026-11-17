/** 知识库设置面板：设置表单（白名单键）+ 同步管理 + 重建索引 + 导出 + 任务/事件。 */
import { useQuery } from "@tanstack/react-query";
import { useRpc, useWorkspace, type PluginWorkspacePanelProps } from "@getpaseo/plugin/client";
import { TextInput, useToast } from "@getpaseo/plugin/client/ui";
import { useState } from "react";
import { Alert, Pressable, ScrollView, Text, View } from "react-native";
import { kbExportFile } from "../shared/kb";
import { card, chipBtn, chipText, inputStyle, muted, sectionTitle, useKbApi } from "./kb-ui";

// 与 app/api/admin.py 的 _EDITABLE 白名单及 app/config.py 类型一致
type Kind = "str" | "int" | "list";
const FIELDS: Array<{ key: string; label: string; kind: Kind }> = [
  { key: "arxiv_categories", label: "arXiv 分类", kind: "list" },
  { key: "radar_sources", label: "雷达数据源", kind: "list" },
  { key: "radar_ignore_globs", label: "雷达忽略 glob", kind: "list" },
  { key: "digest_size", label: "雷达条数", kind: "int" },
  { key: "arxiv_daily_limit", label: "论文候选池上限", kind: "int" },
  { key: "radar_lookback_days", label: "论文雷达回看天数", kind: "int" },
  { key: "rerank_candidates", label: "重排候选数", kind: "int" },
  { key: "embed_mode", label: "嵌入模式", kind: "str" },
  { key: "embed_model", label: "嵌入模型", kind: "str" },
  { key: "radar_cron", label: "雷达 cron", kind: "str" },
  { key: "weekly_cron", label: "周报 cron", kind: "str" },
  { key: "lint_cron", label: "体检 cron", kind: "str" },
  { key: "version_check_cron", label: "版本跟踪 cron", kind: "str" },
  { key: "s2_api_key", label: "Semantic Scholar Key", kind: "str" },
  { key: "push_feishu_webhook", label: "飞书推送 Webhook", kind: "str" },
];
const JOB_LABEL: Record<string, string> = {
  queued: "排队中", running: "运行中", done: "已完成", failed: "失败",
};
const KIND_LABEL: Record<string, string> = {
  ingest: "来源入库", "note-generate": "笔记生成", radar: "论文雷达",
  lint: "知识库体检", rebuild: "重建索引", recluster: "重建分类", compile: "编译 Wiki",
};

function fmtVal(kind: Kind, v: unknown): string {
  if (v === null || v === undefined) return "";
  if (kind === "list") return Array.isArray(v) ? v.join(", ") : String(v);
  return String(v);
}
function parseVal(kind: Kind, raw: string, original: unknown): unknown {
  const s = raw.trim();
  if (kind === "int") {
    if (!/^\d+$/.test(s)) throw new Error("请输入非负整数");
    return parseInt(s, 10);
  }
  if (kind === "list")
    return s
      ? s.split(",").map((x) => x.trim()).filter(Boolean)
      : [];
  return s;
}

export function KbSettingsPanel({ theme, layout, workspaceId }: PluginWorkspacePanelProps) {
  const toast = useToast();
  const repo = useWorkspace(workspaceId, (w) => (w ? w.projectRootPath : null));
  const api = useKbApi(repo);
  const exportRpc = useRpc(kbExportFile);

  const [draft, setDraft] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [busy, setBusy] = useState<Record<string, boolean>>({});
  const [showEvents, setShowEvents] = useState(false);
  const [selectedConflict, setSelectedConflict] = useState("");

  const settingsQ = useQuery({
    queryKey: ["kb-settings", repo],
    queryFn: () => api("/api/admin/settings") as Promise<{ settings: Record<string, unknown> }>,
    enabled: !!repo,
    staleTime: 60_000,
  });
  const syncQ = useQuery({
    queryKey: ["kb-sync", repo],
    queryFn: () => api("/api/admin/sync/status") as Promise<{
      has_repo?: boolean;
      dirty?: boolean;
      conflicts?: string[];
      head?: string;
    }>,
    enabled: !!repo,
    refetchInterval: 30_000,
  });
  const syncthingQ = useQuery({
    queryKey: ["kb-syncthing", repo],
    queryFn: () => api("/api/admin/sync/syncthing") as Promise<{ installed?: boolean; running?: boolean }>,
    enabled: !!repo,
    refetchInterval: 30_000,
  });
  const conflictQ = useQuery({
    queryKey: ["kb-conflict", repo, selectedConflict],
    queryFn: () => api(`/api/admin/sync/conflict?rel=${encodeURIComponent(selectedConflict)}`) as Promise<{ base?: string; ours?: string; theirs?: string; main_rel?: string }>,
    enabled: !!repo && !!selectedConflict,
    staleTime: 0,
  });
  const jobsQ = useQuery({
    queryKey: ["kb-settings-jobs", repo],
    queryFn: () => api("/api/jobs?limit=10") as Promise<{ jobs: Array<Record<string, unknown>> }>,
    enabled: !!repo,
    staleTime: 15_000,
  });
  const eventsQ = useQuery({
    queryKey: ["kb-settings-events", repo],
    queryFn: () => api("/api/admin/events?limit=30") as Promise<{ events: Array<Record<string, unknown>> }>,
    enabled: !!repo && showEvents,
    staleTime: 15_000,
  });

  const pad = layout.compact ? 10 : 12;
  const c = theme.colors;
  const settings = (settingsQ.data as { settings?: Record<string, unknown> } | undefined)?.settings ?? {};
  const sync = syncQ.data as { has_repo?: boolean; dirty?: boolean; conflicts?: string[]; head?: string } | undefined;
  const st = syncthingQ.data as { installed?: boolean; running?: boolean } | undefined;
  const jobs: Array<Record<string, unknown>> = (jobsQ.data as { jobs?: Array<Record<string, unknown>> } | undefined)?.jobs ?? [];
  const events: Array<Record<string, unknown>> = (eventsQ.data as { events?: Array<Record<string, unknown>> } | undefined)?.events ?? [];

  const valOf = (f: (typeof FIELDS)[number]) =>
    draft[f.key] !== undefined ? draft[f.key] : fmtVal(f.kind, settings[f.key]);

  async function saveSettings() {
    setSaving(true);
    try {
      const body: Record<string, unknown> = {};
      for (const f of FIELDS) {
        if (draft[f.key] === undefined) continue; // 只提交改过的
        const v = parseVal(f.kind, draft[f.key], settings[f.key]);
        if (JSON.stringify(v) === JSON.stringify(settings[f.key])) continue;
        body[f.key] = v;
      }
      if (!Object.keys(body).length) {
        toast.show("没有需要保存的修改");
        return;
      }
      await api("/api/admin/settings", { method: "PUT", body });
      setDraft({});
      toast.show(`已保存 ${Object.keys(body).length} 项设置（cron 即时生效）`, { variant: "success" });
      void settingsQ.refetch();
    } catch (e) {
      toast.error((e as Error).message);
    }
    setSaving(false);
  }

  async function doAction(key: string, path: string, okMsg: string, body?: Record<string, unknown>) {
    setBusy((s) => ({ ...s, [key]: true }));
    try {
      await api(path, { method: "POST", body });
      toast.show(okMsg, { variant: "success" });
      void syncQ.refetch();
      void jobsQ.refetch();
    } catch (e) {
      toast.error((e as Error).message);
    }
    setBusy((s) => {
      const n = { ...s };
      delete n[key];
      return n;
    });
  }

  function confirmAction(key: string, msg: string, path: string, okMsg: string, body?: Record<string, unknown>) {
    Alert.alert("确认操作", msg, [
      { text: "取消", style: "cancel" },
      {
        text: "确定",
        style: "destructive",
        onPress: () => void doAction(key, path, okMsg, body),
      },
    ]);
  }

  async function doExport(what: "bib" | "notes" | "backup") {
    if (!repo) return;
    setBusy((s) => ({ ...s, [`exp-${what}`]: true }));
    try {
      const r = await exportRpc({ repo, what, scope: what === "bib" ? {} : undefined });
      toast.show(`已导出：${r.file_path}`, { variant: "success" });
    } catch (e) {
      toast.error((e as Error).message);
    }
    setBusy((s) => {
      const n = { ...s };
      delete n[`exp-${what}`];
      return n;
    });
  }

  const btn = (onPress: () => void, label: string, active = false, disabled = false) => (
    <Pressable
      accessibilityRole="button"
      disabled={disabled}
      onPress={onPress}
      style={chipBtn(c, active, disabled)}
    >
      <Text style={chipText(c, active)}>{label}</Text>
    </Pressable>
  );

  return (
    <ScrollView style={{ flex: 1, padding: pad, backgroundColor: c.surface0 }}>
      <Text style={{ color: c.foreground, fontSize: 19, fontWeight: "700", marginBottom: 4 }}>设置</Text>
      <Text style={muted(c, 12)}>改动即时生效（cron 类保存即重排，不用重启服务）</Text>

      {/* ---------- 设置表单 ---------- */}
      <Text style={sectionTitle(c)}>运行参数</Text>
      {settingsQ.isError && <Text style={{ color: c.statusDanger, fontSize: 13 }}>{(settingsQ.error as Error)?.message}</Text>}
      <View style={card(c)}>
        {FIELDS.map((f, i) => (
          <View key={f.key} style={{ marginBottom: i < FIELDS.length - 1 ? 10 : 0 }}>
            <Text style={{ color: c.foregroundMuted, fontSize: 12, marginBottom: 3 }}>{f.label}（{f.key}）</Text>
            <TextInput
              value={valOf(f)}
              onChangeText={(v) => setDraft((d) => ({ ...d, [f.key]: v }))}
              placeholder="（空）"
              placeholderTextColor={c.foregroundMuted}
              autoCapitalize="none"
              autoCorrect={false}
              style={inputStyle(c)}
            />
          </View>
        ))}
        <View style={{ flexDirection: "row", gap: 8, marginTop: 10, alignItems: "center" }}>
          <Text style={muted(c, 12)}>
            {Object.keys(draft).length ? `${Object.keys(draft).length} 项待保存` : "未修改"}
          </Text>
          <View style={{ flex: 1 }} />
          <Pressable
            accessibilityRole="button"
            onPress={() => setDraft({})}
            disabled={!Object.keys(draft).length}
            style={chipBtn(c, false, !Object.keys(draft).length)}
          >
            <Text style={chipText(c)}>还原</Text>
          </Pressable>
          <Pressable
            accessibilityRole="button"
            onPress={() => void saveSettings()}
            disabled={saving || !Object.keys(draft).length}
            style={{ ...chipBtn(c, true, saving || !Object.keys(draft).length) }}
          >
            <Text style={chipText(c, true)}>{saving ? "…" : "保存"}</Text>
          </Pressable>
        </View>
      </View>

      {/* ---------- 同步管理 ---------- */}
      <Text style={sectionTitle(c)}>同步（两机）</Text>
      <View style={card(c)}>
        <Text style={{ color: c.foreground, fontSize: 13 }}>
          数据仓库 git：{sync ? (sync.has_repo ? "✓" : "未初始化") : "…"}
          {sync?.dirty ? " · 有未提交改动" : ""}
          {sync?.head ? ` · ${String(sync.head).slice(0, 10)}` : ""}
        </Text>
        {(sync?.conflicts?.length ?? 0) > 0 && (
          <Text style={{ color: c.statusDanger, fontSize: 13, marginTop: 6 }}>
            冲突文件：
            {sync!.conflicts!.map((rel) => (
              <Text key={rel} onPress={() => setSelectedConflict(rel)} style={{ color: selectedConflict === rel ? c.accent : c.statusDanger }}>
                {` ${rel}`}
              </Text>
            ))}
          </Text>
        )}
        {!!selectedConflict && conflictQ.data && (
          <View style={{ backgroundColor: c.surface0, borderRadius: 6, padding: 8, marginTop: 8 }}>
            <Text style={{ color: c.foreground, fontSize: 12, fontWeight: "600" }}>三方预览：{conflictQ.data.main_rel}</Text>
            <Text selectable style={{ color: c.foregroundMuted, fontSize: 11, lineHeight: 15, maxHeight: 180, marginTop: 5 }}>
              {`共同版本\n${(conflictQ.data.base || "").slice(0, 800)}\n\n本机版本\n${(conflictQ.data.ours || "").slice(0, 800)}\n\n对端版本\n${(conflictQ.data.theirs || "").slice(0, 800)}`}
            </Text>
          </View>
        )}
        <View style={{ flexDirection: "row", gap: 6, marginTop: 8, flexWrap: "wrap" }}>
          {btn(() => void doAction("absorb", "/api/admin/sync/absorb", "已吸收对端改动"), "吸收对端改动", false, !!busy.absorb)}
          {btn(() => void doAction("resolve", "/api/admin/sync/resolve", "已消解冲突"), "消解冲突", false, !!busy.resolve)}
          {(sync?.conflicts?.length ?? 0) > 0 && (
            <Pressable
              accessibilityRole="button"
              onPress={() =>
                confirmAction("revert", `回滚 ${sync!.conflicts!.length} 个冲突文件到本机版本？`, "/api/admin/sync/revert", "已回滚", {
                  rel: sync!.conflicts![0],
                  commits: 1,
                })
              }
              style={chipBtn(c, false, !!busy.revert)}
            >
              <Text style={chipText(c)}>回滚首个冲突文件</Text>
            </Pressable>
          )}
        </View>
        <Text style={muted(c, 12)}>
          Syncthing：{st ? (st.installed ? (st.running ? "已安装 · 运行中" : "已安装 · 未运行") : "未安装") : "…"}
        </Text>
        {st?.installed && !st?.running && (
          <View style={{ flexDirection: "row", gap: 6, marginTop: 6 }}>
            {btn(() => void doAction("st", "/api/admin/sync/syncthing/start", "Syncthing 已启动"), "启动 Syncthing", false, !!busy.st)}
          </View>
        )}
      </View>

      {/* ---------- 索引 / 导出 ---------- */}
      <Text style={sectionTitle(c)}>索引与导出</Text>
      <View style={card(c)}>
        <View style={{ flexDirection: "row", gap: 6, flexWrap: "wrap" }}>
          {btn(() => void doAction("rebuild", "/api/admin/rebuild", "索引重建已发起"), "重建索引", false, !!busy.rebuild)}
          {btn(() => void doExport("bib"), "导出 BibTeX", false, !!busy["exp-bib"])}
          {btn(() => void doExport("notes"), "导出笔记 zip", false, !!busy["exp-notes"])}
          {btn(() => void doExport("backup"), "全量备份 zip", false, !!busy["exp-backup"])}
        </View>
        <Text style={muted(c, 12)}>导出文件落在系统临时目录，toast 里给出完整路径。</Text>
      </View>

      {/* ---------- 任务 ---------- */}
      <Text style={sectionTitle(c)}>最近任务</Text>
      <View style={card(c)}>
        {jobs.length === 0 && <Text style={muted(c)}>暂无任务</Text>}
        {jobs.map((j, i) => (
          <View key={String(j.id ?? i)} style={{ marginBottom: i < jobs.length - 1 ? 6 : 0 }}>
            <Text style={{ color: c.foreground, fontSize: 13 }}>
              {KIND_LABEL[String(j.kind ?? "")] ?? String(j.kind ?? j.agent ?? "任务")} · <Text style={{ color: c.foregroundMuted }}>{JOB_LABEL[String(j.status ?? "")] ?? String(j.status ?? "")}</Text>
            </Text>
            {j.progress != null && <Text style={muted(c, 12)}>进度 {String(j.progress)}</Text>}
          </View>
        ))}
      </View>

      {/* ---------- 事件 ---------- */}
      <Pressable accessibilityRole="button" onPress={() => setShowEvents((s) => !s)}>
        <Text style={{ color: c.accent, fontSize: 14, marginTop: 12 }}>
          {showEvents ? "收起事件流" : "展开事件流（最近 30 条）"}
        </Text>
      </Pressable>
      {showEvents && (
        <View style={{ ...card(c), marginTop: 8 }}>
          {events.length === 0 && <Text style={muted(c)}>暂无事件</Text>}
          {events.map((ev, i) => (
            <Text key={i} style={muted(c, 12)}>
              {String(ev.ts ?? "").slice(5, 16).replace("T", " ")} {String(ev.actor ?? "")} {String(ev.action ?? "")}
              {ev.target ? ` ${String(ev.target)}` : ""}
            </Text>
          ))}
        </View>
      )}
    </ScrollView>
  );
}
