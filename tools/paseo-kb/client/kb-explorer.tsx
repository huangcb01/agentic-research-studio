/** 知识库统一面板（右侧边栏 / Explorer）：雷达 / 笔记 / 总览 三个 section 切换。
 *  激活 section 与选中笔记经 useTabState 持久化（同一 tab state，避免多 schema 互相覆盖）。 */
import { useTabState, type PluginWorkspacePanelProps } from "@getpaseo/plugin/client";
import { Pressable, Text, View } from "react-native";
import { z } from "zod";
import { KbNotesPanel } from "./kb-notes";
import { KbPanel } from "./kb-panel";
import { KbRadarPanel } from "./kb-radar";

const schema = z.object({
  section: z.enum(["radar", "notes", "dash"]).default("radar"),
  sel: z.string().nullable().default(null),
});
const initial = { section: "radar" as const, sel: null as string | null };

export function KbExplorerPanel(props: PluginWorkspacePanelProps) {
  const { theme, tab } = props;
  const c = theme.colors;
  const [state, setState] = useTabState(tab, schema, initial);

  const chip = (active: boolean) =>
    ({
      flex: 1,
      backgroundColor: active ? c.accent : c.surface2,
      borderRadius: 6,
      paddingVertical: 4,
    }) as const;
  const chipText = (active: boolean) =>
    ({
      color: active ? c.accentForeground : c.foregroundMuted,
      fontSize: 12,
      fontWeight: "600" as const,
      textAlign: "center" as const,
    }) as const;

  return (
    <View style={{ flex: 1, backgroundColor: c.surface0 }}>
      <View style={{ flexDirection: "row", gap: 4, padding: 8, paddingBottom: 6 }}>
        <Pressable
          accessibilityRole="button"
          style={chip(state.section === "radar")}
          onPress={() => setState({ ...state, section: "radar" })}
        >
          <Text style={chipText(state.section === "radar")}>雷达</Text>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          style={chip(state.section === "notes")}
          onPress={() => setState({ ...state, section: "notes" })}
        >
          <Text style={chipText(state.section === "notes")}>笔记</Text>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          style={chip(state.section === "dash")}
          onPress={() => setState({ ...state, section: "dash" })}
        >
          <Text style={chipText(state.section === "dash")}>总览</Text>
        </Pressable>
      </View>
      {state.section === "radar" && <KbRadarPanel {...props} />}
      {state.section === "notes" && (
        <KbNotesPanel {...props} sel={state.sel} onSelect={(sel) => setState({ ...state, sel })} />
      )}
      {state.section === "dash" && <KbPanel {...props} />}
    </View>
  );
}
