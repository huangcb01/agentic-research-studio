/** 知识库统一面板（右侧边栏 / Explorer / 标签页）：8 个 section 切换。
 *  激活 section 经 useTabState 持久化。section 常驻挂载（display 切换）：
 *  切换零延迟，且雷达问答/入库中、编辑草稿等状态不丢。
 *  笔记详情不在面板内：onOpenNote 打开当前工作区的「知识库笔记」标签页（内置 Markdown 预览）。 */
import { useTabState, type PluginWorkspacePanelProps } from "@getpaseo/plugin/client";
import { Pressable, Text, View } from "react-native";
import { z } from "zod";
import { KbCatsPanel } from "./kb-cats";
import { KbLintPanel } from "./kb-lint";
import { type OpenNoteFn, KbNotesPanel } from "./kb-notes";
import { KbPanel } from "./kb-panel";
import { KbRadarPanel } from "./kb-radar";
import { KbResearchPanel } from "./kb-research";
import { KbSettingsPanel } from "./kb-settings";
import { KbSourcesPanel } from "./kb-sources";

const SECTIONS = [
  ["radar", "雷达"],
  ["sources", "来源"],
  ["notes", "笔记"],
  ["cats", "分类"],
  ["research", "研究"],
  ["lint", "体检"],
  ["settings", "设置"],
  ["dash", "总览"],
] as const;

const schema = z.object({
  section: z.enum(["radar", "sources", "notes", "cats", "research", "lint", "settings", "dash"]).default("radar"),
  // 笔记列表排序：time=按更新时间倒序（默认，同 API 顺序），name=按标题自然排序
  noteSort: z.enum(["time", "name"]).default("time"),
});
const initial = { section: "radar" as const, noteSort: "time" as const };

export function KbExplorerPanel(props: PluginWorkspacePanelProps & { onOpenNote: OpenNoteFn }) {
  const { theme, tab } = props;
  const c = theme.colors;
  const [state, setState] = useTabState(tab, schema, initial);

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
      <View style={{ flex: 1, display: state.section === "research" ? "flex" : "none" }}>
        <KbResearchPanel {...props} />
      </View>
      <View style={{ flex: 1, display: state.section === "lint" ? "flex" : "none" }}>
        <KbLintPanel {...props} />
      </View>
      <View style={{ flex: 1, display: state.section === "settings" ? "flex" : "none" }}>
        <KbSettingsPanel {...props} />
      </View>
      <View style={{ flex: 1, display: state.section === "dash" ? "flex" : "none" }}>
        <KbPanel {...props} />
      </View>
    </View>
  );
}
