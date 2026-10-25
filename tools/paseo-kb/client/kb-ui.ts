/** 面板公共数据通道与样式：useKbApi（经 kb.api 透传直打 /api/*）+ 卡片/按钮通用样式。 */
import { useCallback } from "react";
import { useRpc } from "@getpaseo/plugin/client";
import { kbApi } from "../shared/kb";

export type Colors = Record<string, string>;

/** 经 kb.api 透传调 KB 服务 /api/*：panel 各视图的数据通道（Web 功能迁移的数据层）。 */
export function useKbApi(repo: string | null) {
  const apiRpc = useRpc(kbApi);
  return useCallback(
    async (
      path: string,
      opts?: { method?: "GET" | "POST" | "PUT" | "DELETE"; body?: Record<string, unknown> },
    ) => {
      if (!repo) throw new Error("工作区未就绪");
      const r = await apiRpc({ repo, path, method: opts?.method ?? "GET", body: opts?.body });
      return r.data as never;
    },
    [repo, apiRpc],
  );
}

// ---------------- 通用样式 ----------------

export const card = (c: Colors) =>
  ({
    backgroundColor: c.surface1,
    borderRadius: 8,
    padding: 10,
    marginBottom: 8,
    borderWidth: 1,
    borderColor: c.border,
  }) as const;

export const chipBtn = (c: Colors, active = false, disabled = false) =>
  ({
    backgroundColor: active ? c.accent : c.surface2,
    borderRadius: 6,
    paddingVertical: 5,
    paddingHorizontal: 10,
    opacity: disabled ? 0.45 : 1,
  }) as const;

export const chipText = (c: Colors, active = false) =>
  ({
    color: active ? c.accentForeground : c.foreground,
    fontSize: 14,
    fontWeight: "600" as const,
  });

export const sectionTitle = (c: Colors) =>
  ({ color: c.foreground, fontSize: 15, fontWeight: "700" as const, marginTop: 14, marginBottom: 8 });

export const muted = (c: Colors, size = 13) =>
  ({ color: c.foregroundMuted, fontSize: size, lineHeight: size + 5 });

/** 输入框通用样式 */
export const inputStyle = (c: Colors) =>
  ({
    backgroundColor: c.surface2,
    borderRadius: 6,
    paddingHorizontal: 10,
    paddingVertical: 6,
    color: c.foreground,
    fontSize: 14,
  }) as const;
