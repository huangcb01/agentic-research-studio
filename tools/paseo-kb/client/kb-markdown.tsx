/** 带表格支持的 Markdown 渲染。
 *  Paseo 内置 Markdown 组件不支持表格，这里按块拆分：
 *  表格块用原生 View 画网格（表头加粗+底色），其余块原样交内置 Markdown。
 *  代码围栏内的 | 行不会误判为表格。无表格时走单块快速路径，行为与纯 Markdown 完全一致。 */
import { useMemo } from "react";
import { Markdown } from "@getpaseo/plugin/client/ui";
import { Text, View } from "react-native";
import { Colors } from "./kb-ui";

const TABLE_LINE = /^\s*\|.*\|\s*$/;
const FENCE = /^\s*(```|~~~)/;

/** 拆一行表格为单元格（支持 \| 转义） */
function splitRow(line: string): string[] {
  let s = line.trim();
  if (s.startsWith("|")) s = s.slice(1);
  if (s.endsWith("|")) s = s.slice(0, -1);
  const cells: string[] = [];
  let cur = "";
  for (let i = 0; i < s.length; i++) {
    const ch = s[i];
    if (ch === "\\" && s[i + 1] === "|") {
      cur += "|";
      i++;
      continue;
    }
    if (ch === "|") {
      cells.push(cur.trim());
      cur = "";
      continue;
    }
    cur += ch;
  }
  cells.push(cur.trim());
  return cells;
}

/** 表格分隔行：| --- | :---: | 之类（每个单元格只含 : 与 -） */
function isSepLine(line: string): boolean {
  if (!TABLE_LINE.test(line)) return false;
  const cells = splitRow(line);
  return cells.length > 0 && cells.every((x) => /^:?-+:?$/.test(x));
}

type Block = { kind: "md"; text: string } | { kind: "table"; rows: string[][]; header: boolean };

export function splitKbBlocks(md: string): Block[] {
  const lines = md.split("\n");
  const blocks: Block[] = [];
  let buf: string[] = [];
  let inFence = false;
  const flush = () => {
    const t = buf.join("\n").replace(/^\n+|\n+$/g, "");
    if (t) blocks.push({ kind: "md", text: t });
    buf = [];
  };
  let i = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (FENCE.test(l)) {
      inFence = !inFence;
      buf.push(l);
      i++;
      continue;
    }
    if (!inFence && TABLE_LINE.test(l)) {
      const run: string[] = [];
      while (i < lines.length && TABLE_LINE.test(lines[i])) {
        run.push(lines[i]);
        i++;
      }
      if (run.length >= 2 && isSepLine(run[1]) && !isSepLine(run[0])) {
        // 标准表格：首行表头 + 分隔行 + 数据行
        blocks.push({ kind: "table", rows: [splitRow(run[0]), ...run.slice(2).map(splitRow)], header: true });
        flush();
        continue;
      }
      if (run.length >= 2) {
        // 无分隔行的连续 | 行：当表格渲染但没有表头强调
        blocks.push({ kind: "table", rows: run.map(splitRow), header: false });
        flush();
        continue;
      }
      // 孤行：普通文本
      buf.push(l);
      continue;
    }
    buf.push(l);
    i++;
  }
  flush();
  return blocks;
}

function KbTable({ rows, header, c }: { rows: string[][]; header: boolean; c: Colors }) {
  const nCols = rows.reduce((m, r) => Math.max(m, r.length), 1);
  return (
    <View style={{ borderWidth: 1, borderColor: c.border, borderRadius: 8, overflow: "hidden", marginBottom: 10 }}>
      {rows.map((row, ri) => {
        const isHead = header && ri === 0;
        return (
          <View
            key={ri}
            style={{
              flexDirection: "row",
              backgroundColor: isHead ? c.surface2 : ri % 2 === 0 ? c.surface1 : c.surface0,
              borderTopWidth: ri === 0 ? 0 : 1,
              borderTopColor: c.border,
            }}
          >
            {Array.from({ length: nCols }, (_, ci) => {
              const cell = row[ci] ?? "";
              return (
                <View
                  key={ci}
                  style={{
                    flex: 1,
                    paddingVertical: 6,
                    paddingHorizontal: 8,
                    borderRightWidth: ci === nCols - 1 ? 0 : 1,
                    borderRightColor: c.border,
                  }}
                >
                  {cell ? (
                    <Markdown>{cell}</Markdown>
                  ) : (
                    <Text style={{ color: c.foreground, fontSize: 12 }}>{"\u200B"}</Text>
                  )}
                </View>
              );
            })}
          </View>
        );
      })}
    </View>
  );
}

/** Markdown + 原生表格：笔记正文 / 问答回答等可能含表格的内容统一用它渲染 */
export function KbMarkdown({ text, c }: { text: string; c: Colors }) {
  const blocks = useMemo(() => splitKbBlocks(text), [text]);
  if (blocks.length === 1 && blocks[0].kind === "md") return <Markdown>{text}</Markdown>;
  return (
    <>
      {blocks.map((b, i) =>
        b.kind === "table" ? (
          <KbTable key={i} rows={b.rows} header={b.header} c={c} />
        ) : (
          <View key={i}>
            <Markdown>{b.text}</Markdown>
          </View>
        ),
      )}
    </>
  );
}
