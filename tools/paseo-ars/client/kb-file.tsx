/** 用 Paseo 内置文件查看器打开 KB 的磁盘文件（图片 → 内置图片面板，PDF → 本插件的 PDF 面板）。
 *
 *  插件 API 没有 openFile。宿主 Markdown 里的文件链接被点击后，Paseo 把该文件在工作区的文件
 *  标签页打开（与聊天里的路径链接同一机制，见 client/kb-note-panel.tsx 的编辑器链接）。两种用法：
 *  - <FileLink>：可见链接，用户点击（各平台可用）。
 *  - useFileLinkPress()：面板里挂一个隐藏链接，由代码模拟点击，让图片 / 按钮的 onPress 直接打开。
 *    仅 Web/桌面（依赖宿主 DOM，见 web.ts）；其余平台 press() 返回 false，调用方回退浏览器打开。 */
import { Markdown } from "@getpaseo/plugin/client/ui";
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { Platform, View } from "react-native";
import { pressFileLink } from "./web";

/** 路径 → Markdown 链接地址：逐段百分号编码，只留字母数字和 - . _ ~。
 *  含空格的地址不构成 Markdown 链接；宿主要求地址里不出现 # 和 ?（之后才解码）。 */
export function encodeFileHref(path: string): string {
  return path
    .split("/")
    .map((segment) =>
      encodeURIComponent(segment).replace(
        /[!'()*]/g,
        (ch) => `%${ch.charCodeAt(0).toString(16).toUpperCase()}`,
      ),
    )
    .join("/");
}

/** 一条指向磁盘文件的 Markdown 链接（交给宿主 Markdown 渲染）。 */
export function fileLinkMarkdown(label: string, path: string): string {
  return `[${label.replace(/[\\`*_[\]]/g, "\\$&")}](${encodeFileHref(path)})`;
}

export function FileLink({ label, path }: { label: string; path: string }) {
  return <Markdown>{fileLinkMarkdown(label, path)}</Markdown>;
}

/** Paseo 文件标签页能直接显示的类型：图片（内置图片面板）、PDF（本插件的 PDF 面板）、
 *  常见文本（内置 Markdown / HTML / 源码面板）。其余（docx / pptx / zip …）没有面板能画，
 *  照旧交给系统浏览器。 */
const FILE_TAB_EXTENSIONS = new Set([
  "pdf",
  "png",
  "jpg",
  "jpeg",
  "gif",
  "webp",
  "svg",
  "md",
  "markdown",
  "txt",
  "html",
  "htm",
  "tex",
  "bib",
  "csv",
  "json",
]);

export function opensInFileTab(path: string): boolean {
  const name = path.split("/").pop() ?? "";
  const dot = name.lastIndexOf(".");
  return dot >= 0 && FILE_TAB_EXTENSIONS.has(name.slice(dot + 1).toLowerCase());
}

export interface FileLinkPress {
  /** 当前平台能否模拟点击（仅 Web/桌面）。false 时 press() 必定返回 false，调用方可先走别的路。 */
  supported: boolean;
  /** 让 Paseo 在文件标签页打开 path。false = 当前平台不支持或宿主没接住，调用方回退。 */
  press(path: string): Promise<boolean>;
  /** 挂在面板里的隐藏链接（不占布局）；press 期间才有内容。 */
  anchor: ReactNode;
}

const hiddenStyle = { display: "none" as const };

export function useFileLinkPress(): FileLinkPress {
  const container = useRef<View>(null);
  const [pending, setPending] = useState<{ href: string; nonce: number } | null>(null);
  const nonce = useRef(0);
  const settle = useRef<((opened: boolean) => void) | null>(null);
  const supported = Platform.OS === "web";

  const press = useCallback(
    (path: string): Promise<boolean> => {
      if (Platform.OS !== "web") return Promise.resolve(false);
      nonce.current += 1;
      const id = nonce.current;
      return new Promise<boolean>((resolve) => {
        // 上一次还没点出去（用户连点）：让位给这次
        settle.current?.(false);
        settle.current = resolve;
        setPending({ href: encodeFileHref(path), nonce: id });
      });
    },
    [],
  );

  // 链接随 pending 渲染出来后才在 DOM 里，所以点击放在提交后的 effect 里
  useEffect(() => {
    if (!pending) return;
    const done = settle.current;
    let alive = true;
    void pressFileLink(container.current, pending.href).then((opened) => {
      if (!alive) return;
      if (settle.current === done) settle.current = null;
      done?.(opened);
      setPending((cur) => (cur?.nonce === pending.nonce ? null : cur));
    });
    return () => {
      alive = false;
    };
  }, [pending]);

  // 卸载时结束还没点出去的 press，调用方不至于一直等
  useEffect(
    () => () => {
      settle.current?.(false);
      settle.current = null;
    },
    [],
  );

  const anchor = pending ? (
    <View ref={container} style={hiddenStyle}>
      <Markdown>{`[open](${pending.href})`}</Markdown>
    </View>
  ) : null;
  return { supported, press, anchor };
}
