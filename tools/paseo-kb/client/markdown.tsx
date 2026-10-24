/** 紧凑 Markdown → React Native 渲染器（问答消息 / 笔记预览共用）。
 *
 * 支持：标题、段落、有序/无序列表、引用、代码块、分隔线、
 * 行内 **粗体** / *斜体* / `代码` / [链接](url)。
 * 表格 v1 不解析（按纯文本渲染）。跨平台：无 DOM、无 CSS、颜色全走 theme。
 */
import type { ReactNode } from "react";
import { useMemo } from "react";
import { openExternalUrl, type PluginSurfaceProps } from "@getpaseo/plugin/client";
import { Text, View } from "react-native";

type Theme = PluginSurfaceProps["theme"];

type Block =
  | { kind: "p"; lines: string[] }
  | { kind: "h"; level: number; text: string }
  | { kind: "code"; lines: string[] }
  | { kind: "ul"; items: string[] }
  | { kind: "ol"; items: string[] }
  | { kind: "quote"; lines: string[] }
  | { kind: "hr" };

const IS_BLOCK_START = (l: string) =>
  /^\s*$/.test(l) ||
  /^\s*```/.test(l) ||
  /^#{1,6}\s/.test(l) ||
  /^\s*[-*]\s+/.test(l) ||
  /^\s*\d+[.)]\s+/.test(l) ||
  /^\s*>/.test(l) ||
  /^\s*(-{3,}|\*{3,})\s*$/.test(l);

function parseBlocks(src: string): Block[] {
  const lines = src.replace(/\r\n/g, "\n").split("\n");
  const blocks: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i++;
      continue;
    }
    if (/^\s*```/.test(line)) {
      const buf: string[] = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) {
        buf.push(lines[i]);
        i++;
      }
      i++;
      blocks.push({ kind: "code", lines: buf });
      continue;
    }
    const h = line.match(/^(#{1,6})\s+(.*)$/);
    if (h) {
      blocks.push({ kind: "h", level: h[1].length, text: h[2].trim() });
      i++;
      continue;
    }
    if (/^\s*(-{3,}|\*{3,})\s*$/.test(line)) {
      blocks.push({ kind: "hr" });
      i++;
      continue;
    }
    if (/^\s*>/.test(line)) {
      const buf: string[] = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) {
        buf.push(lines[i].replace(/^\s*>\s?/, ""));
        i++;
      }
      blocks.push({ kind: "quote", lines: buf });
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*[-*]\s+/, ""));
        i++;
      }
      blocks.push({ kind: "ul", items });
      continue;
    }
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        items.push(lines[i].replace(/^\s*\d+[.)]\s+/, ""));
        i++;
      }
      blocks.push({ kind: "ol", items });
      continue;
    }
    const buf: string[] = [line];
    i++;
    while (i < lines.length && lines[i].trim() && !IS_BLOCK_START(lines[i])) {
      buf.push(lines[i]);
      i++;
    }
    blocks.push({ kind: "p", lines: buf });
  }
  return blocks;
}

const INLINE_RE = /(\*\*[^*\n]+\*\*|\*[^*\n]+\*|`[^`\n]+`|\[[^\]\n]+\]\([^)\s]+\))/g;

interface InlineColors {
  codeBg: string;
  codeFg: string;
  accent: string;
}

function inline(text: string, key: string, c: InlineColors): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  let k = 0;
  INLINE_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  while ((m = INLINE_RE.exec(text))) {
    if (m.index > last) {
      out.push(<Text key={`${key}-${k++}`}>{text.slice(last, m.index)}</Text>);
    }
    const tok = m[0];
    if (tok.startsWith("**")) {
      out.push(
        <Text key={`${key}-${k++}`} style={{ fontWeight: "700" }}>
          {tok.slice(2, -2)}
        </Text>,
      );
    } else if (tok.startsWith("`")) {
      out.push(
        <Text key={`${key}-${k++}`} style={{ backgroundColor: c.codeBg, color: c.codeFg }}>
          {tok.slice(1, -1)}
        </Text>,
      );
    } else if (tok.startsWith("[")) {
      const lm = tok.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
      if (lm) {
        const href = lm[2];
        out.push(
          <Text
            key={`${key}-${k++}`}
            style={{ color: c.accent, textDecorationLine: "underline" }}
            onPress={() => {
              void openExternalUrl(href);
            }}
          >
            {lm[1]}
          </Text>,
        );
      } else {
        out.push(<Text key={`${key}-${k++}`}>{tok}</Text>);
      }
    } else {
      out.push(
        <Text key={`${key}-${k++}`} style={{ fontStyle: "italic" }}>
          {tok.slice(1, -1)}
        </Text>,
      );
    }
    last = m.index + tok.length;
  }
  if (last < text.length) {
    out.push(<Text key={`${key}-end`}>{text.slice(last)}</Text>);
  }
  return out;
}

export function Markdown({
  source,
  theme,
  size = 13,
}: {
  source: string;
  theme: Theme;
  size?: number;
}) {
  const blocks = useMemo(() => parseBlocks(source ?? ""), [source]);
  const c = theme.colors;
  const ic: InlineColors = { codeBg: c.surface2, codeFg: c.foreground, accent: c.accent };
  const fg = c.foreground;

  return (
    <View>
      {blocks.map((b, i) => {
        switch (b.kind) {
          case "h": {
            const s = b.level <= 1 ? size + 5 : b.level === 2 ? size + 3 : size + 1;
            return (
              <Text
                key={i}
                style={{ color: fg, fontSize: s, fontWeight: "700", marginVertical: 6 }}
              >
                {inline(b.text, `h${i}`, ic)}
              </Text>
            );
          }
          case "code":
            return (
              <View
                key={i}
                style={{
                  backgroundColor: c.surface2,
                  borderRadius: 6,
                  padding: 8,
                  marginVertical: 6,
                }}
              >
                <Text style={{ color: fg, fontSize: Math.max(size - 2, 10) }}>
                  {b.lines.join("\n") || " "}
                </Text>
              </View>
            );
          case "ul":
            return (
              <View key={i} style={{ marginVertical: 4 }}>
                {b.items.map((it, j) => (
                  <Text key={j} style={{ color: fg, fontSize: size, marginBottom: 3 }}>
                    {"•  "}
                    {inline(it, `ul${i}-${j}`, ic)}
                  </Text>
                ))}
              </View>
            );
          case "ol":
            return (
              <View key={i} style={{ marginVertical: 4 }}>
                {b.items.map((it, j) => (
                  <Text key={j} style={{ color: fg, fontSize: size, marginBottom: 3 }}>
                    {`${j + 1}. `}
                    {inline(it, `ol${i}-${j}`, ic)}
                  </Text>
                ))}
              </View>
            );
          case "quote":
            return (
              <View
                key={i}
                style={{
                  borderLeftWidth: 3,
                  borderLeftColor: c.border,
                  paddingLeft: 8,
                  marginVertical: 4,
                }}
              >
                {b.lines.map((l, j) => (
                  <Text key={j} style={{ color: c.foregroundMuted, fontSize: size }}>
                    {inline(l, `q${i}-${j}`, ic)}
                  </Text>
                ))}
              </View>
            );
          case "hr":
            return <View key={i} style={{ height: 1, backgroundColor: c.border, marginVertical: 8 }} />;
          default:
            return (
              <Text
                key={i}
                style={{ color: fg, fontSize: size, marginBottom: 8, lineHeight: size * 1.55 }}
              >
                {b.lines.map((l, j) => (
                  <Text key={j}>
                    {inline(l, `p${i}-${j}`, ic)}
                    {"\n"}
                  </Text>
                ))}
              </Text>
            );
        }
      })}
    </View>
  );
}
