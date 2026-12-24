/** Web（含桌面端）专用的 DOM 操作，原生端不执行这里的任何 DOM 代码。
 *  tsconfig 不带 DOM 库：这里只声明本模块用到的最小接口。 */
import { Platform } from "react-native";

interface DomNode {
  getAttribute(name: string): string | null;
  click(): void;
  querySelector(selector: string): DomNode | null;
}

/** 在 container 里找到指向 href 的链接并模拟点击，把它交给宿主的链接处理。
 *  宿主解析 Markdown 可能比 React 提交晚一拍，所以短暂轮询；超时返回 false。 */
export function pressFileLink(container: unknown, href: string): Promise<boolean> {
  if (Platform.OS !== "web") return Promise.resolve(false);
  const root = container as DomNode | null;
  if (!root) return Promise.resolve(false);
  const deadline = Date.now() + 1500;
  return new Promise((resolve) => {
    const attempt = (): void => {
      const link = root.querySelector("a");
      if (link && link.getAttribute("href") === href) {
        link.click();
        resolve(true);
        return;
      }
      if (Date.now() >= deadline) {
        resolve(false);
        return;
      }
      setTimeout(attempt, 25);
    };
    attempt();
  });
}
