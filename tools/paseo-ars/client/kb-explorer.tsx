/** 知识库统一面板（右侧边栏 / Explorer / 标签页）：9 个 section 切换。
 *  激活 section 经 useTabState 持久化。section 常驻挂载（display 切换）：
 *  切换零延迟，且雷达问答/入库中、编辑草稿等状态不丢。
 *  笔记详情不在面板内：onOpenNote 打开当前工作区的「知识库笔记」标签页（内置 Markdown 预览）。 */
import { useRpc, useTabState, useWorkspace, type PluginWorkspacePanelProps } from "@getpaseo/plugin/client";
import { useEffect, useState } from "react";
import { Pressable, Text, View } from "react-native";
import { z } from "zod";
import { KbCatsPanel } from "./kb-cats";
import { KbLintPanel } from "./kb-lint";
import { type OpenNoteFn, KbNotesPanel } from "./kb-notes";
import { KbPanel } from "./kb-panel";
import { KbRadarPanel } from "./kb-radar";
import { KbSearchPanel } from "./kb-search";
import { KbSettingsPanel } from "./kb-settings";
import { KbSourcesPanel } from "./kb-sources";
import { KbTasksPanel } from "./kb-tasks";
import { kbEnsureService } from "../shared/kb";

const SECTIONS = [
  ["radar", "论文雷达"],
  ["sources", "来源"],
  ["notes", "笔记"],
  ["cats", "分类"],
  ["search", "搜索"],
  ["lint", "体检"],
  ["settings", "设置"],
  ["tasks", "任务"],
  ["dash", "总览"],
] as const;

const schema = z.object({
  section: z.enum(["radar", "sources", "notes", "cats", "search", "lint", "settings", "tasks", "dash"]).default("radar"),
  // 笔记列表排序：time=按更新时间倒序（默认，同 API 顺序），name=按标题自然排序
  noteSort: z.enum(["time", "name"]).default("time"),
});
const initial = { section: "radar" as const, noteSort: "time" as const };

export function KbExplorerPanel(props: PluginWorkspacePanelProps & { onOpenNote: OpenNoteFn }) {
  const { theme, tab } = props;
  const c = theme.colors;
  const repo = useWorkspace(props.workspaceId, (w) => (w ? w.projectRootPath : null));
  const ensureRpc = useRpc(kbEnsureService);
  const [serviceError, setServiceError] = useState("");
  const [serviceStarting, setServiceStarting] = useState(false);
  const [state, setState] = useTabState(tab, schema, initial);

  useEffect(() => {
    if (!repo) return;
    let alive = true;
    setServiceStarting(true);
    void ensureRpc({ repo })
      .then((r) => {
        if (alive) setServiceError(r.error ?? "");
      })
      .catch((e) => {
        if (alive) setServiceError((e as Error).message);
      })
      .finally(() => {
        if (alive) setServiceStarting(false);
      });
    return () => {
      alive = false;
    };
  }, [repo, ensureRpc]);

  const chip = (active: boolean) =>
    ({
      backgroundColor: active ? c.accent : c.surface2,
      borderRadius: 6,
      paddingVertical: 4,
      paddingHorizontal: 10,
    }) as const;
  const chipText = (active: boolean) =>
    ({
      color: active ? c.accentForeground : c.foregroundMuted,
      fontSize: 14,
      fontWeight: "600" as const,
    }) as const;

  return (
    <View style={{ flex: 1, backgroundColor: c.surface0 }}>
      {(serviceStarting || serviceError) && (
        <View style={{ paddingHorizontal: 10, paddingTop: 6 }}>
          <Text style={{ color: serviceError ? c.statusDanger : c.foregroundMuted, fontSize: 12 }}>
            {serviceError || "正在准备知识库后台服务…"}
          </Text>
        </View>
      )}
      {/* 标签自动换行：宽度不够时折到下一行（不用横向 ScrollView：
          它会把高度撑满且超出的标签够不着） */}
      <View
        style={{
          flexDirection: "row",
          flexWrap: "wrap",
          gap: 4,
          paddingTop: 8,
          paddingHorizontal: 8,
          paddingBottom: 6,
        }}
      >
        {SECTIONS.map(([key, label]) => (
          <Pressable
            key={key}
            accessibilityRole="button"
            style={chip(state.section === key)}
            onPress={() => setState({ ...state, section: key })}
          >
            <Text style={chipText(state.section === key)}>{label}</Text>
          </Pressable>
        ))}
      </View>
      <View style={{ flex: 1, display: state.section === "radar" ? "flex" : "none" }}>
        <KbRadarPanel {...props} />
      </View>
      <View style={{ flex: 1, display: state.section === "sources" ? "flex" : "none" }}>
        <KbSourcesPanel {...props} />
      </View>
      <View style={{ flex: 1, display: state.section === "notes" ? "flex" : "none" }}>
        <KbNotesPanel
          {...props}
          noteSort={state.noteSort}
          onNoteSortChange={(noteSort) => setState({ ...state, noteSort })}
        />
      </View>
      <View style={{ flex: 1, display: state.section === "cats" ? "flex" : "none" }}>
        <KbCatsPanel {...props} />
      </View>
      <View style={{ flex: 1, display: state.section === "search" ? "flex" : "none" }}>
        <KbSearchPanel {...props} onOpenNote={props.onOpenNote} />
      </View>
      <View style={{ flex: 1, display: state.section === "lint" ? "flex" : "none" }}>
        <KbLintPanel {...props} />
      </View>
      <View style={{ flex: 1, display: state.section === "settings" ? "flex" : "none" }}>
        <KbSettingsPanel {...props} />
      </View>
      <View style={{ flex: 1, display: state.section === "tasks" ? "flex" : "none" }}>
        <KbTasksPanel {...props} />
      </View>
      <View style={{ flex: 1, display: state.section === "dash" ? "flex" : "none" }}>
        <KbPanel {...props} />
      </View>
    </View>
  );
}
