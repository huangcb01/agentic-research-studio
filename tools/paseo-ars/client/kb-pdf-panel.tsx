/** PDF 文件面板：Paseo 没有内置的 PDF 面板，这里用平台自带的 PDF 查看器在文件标签页里显示。
 *  来源原件 / 笔记附件的 PDF 链接到文件标签页后由本面板渲染（同官方 plugin-examples/pdf-panel）。
 *  桌面与 Web 内联显示；平台显示不了（如 Android）时 DocumentFrame 给出提示。 */
import { type PluginFilePanelProps, useFileUrl } from "@getpaseo/plugin/client";
import { DocumentFrame, Loading } from "@getpaseo/plugin/client/ui";
import { useMemo } from "react";
import { Text, View } from "react-native";

export function KbPdfPanel({ file, theme }: PluginFilePanelProps) {
  const url = useFileUrl(file);
  const messageStyle = useMemo(
    () => ({ flex: 1, alignItems: "center", justifyContent: "center", padding: 24 }) as const,
    [],
  );
  const textStyle = useMemo(() => ({ color: theme.colors.statusDanger }), [theme]);
  if (url.status === "loading") return <Loading />;
  if (url.status === "error") {
    return (
      <View style={messageStyle}>
        <Text style={textStyle}>{url.error.message}</Text>
      </View>
    );
  }
  return <DocumentFrame url={url.url} testID="kb-pdf-panel" />;
}
