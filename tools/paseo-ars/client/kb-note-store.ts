/** 「知识库笔记」标签页的打开请求（插件 client bundle 内共享）。
 *  workspace 面板的 openPanel 不能带参数（params 恒为空），
 *  侧边栏点击笔记时把 {id, title} 写进这个 store，标签页组件订阅渲染。
 *  同一标签页重复点击不同笔记 = 重定位（nonce 递增让组件按新笔记重置）。 */
import { useSyncExternalStore } from "react";

export interface NoteRequest {
  id: string;
  title?: string;
  nonce: number;
}

let current: NoteRequest | null = null;
const listeners = new Set<() => void>();

export function requestNote(id: string, title?: string): void {
  current = { id, title, nonce: (current?.nonce ?? 0) + 1 };
  for (const l of [...listeners]) l();
}

export function getNoteRequest(): NoteRequest | null {
  return current;
}

function subscribe(l: () => void): () => void {
  listeners.add(l);
  return () => {
    listeners.delete(l);
  };
}

export function useNoteRequest(): NoteRequest | null {
  return useSyncExternalStore(subscribe, getNoteRequest);
}
