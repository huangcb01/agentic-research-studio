# Agentic KB — Paseo 插件

把 agentic-knowledge-base（本仓库 `app/mcp.py` 提供的 stdio MCP server）接入 Paseo：

## 能力

1. **MCP 注入钩子**（`agent.create` 前置）
   - 工作区 cwd 在 KB 仓库内（向上找到 `app/mcp.py`）时，自动注入 `kb` stdio MCP server；
   - 从 KB `.env` 读 `KB_MCP_WRITABLE` / `KB_MCP_TOKEN`：开启且解析成功才向 MCP 子进程注入 token（写工具门控），否则 MCP 只读；
   - 显式传 `PYTHONPATH`（仓库根）与 `KB_DATA_DIR`（.env 值绝对化），cwd 不受 provider 归一化影响；
   - `toolPolicy.preapproved` 预批准全部 `kb_*` 工具（免逐次询问；写权限仍由 KB 侧 token 把关）。

2. **工作区仪表盘面板**（workspace tab「知识库」）
   - 数据源 `python -m app.kbstat`（不依赖 uvicorn 运行）：服务探活 / 来源·笔记·片段·分类计数 / 同步冲突 / 最新雷达 Top5 / 最近任务 / 最近事件；
   - 30s 自动刷新 + 手动刷新。

3. **附件源**（composer 附件菜单「KB 笔记 / 来源」）
   - 检索走 `app.kbstat search`（笔记全文快照 / 来源片段摘录），服务端从 daemon workspace 列表自动发现 KB 仓库；
   - 附件 URL 指向 Tailscale 可达的 Web 界面（`/#/notes/<id>`）。

## 开发

```bash
npm install
npm run typecheck   # tsc --noEmit
paseo plugin add /path/to/tools/paseo-kb   # 目录源安装（本插件即目录源）
paseo plugin ls / paseo plugin logs paseo-kb
```

## 依赖

- KB 侧：`app/mcp.py`（MCP server）、`app/kbstat.py`（状态 CLI）、`app/workers/`（detached 任务）
- 主机：`uv`（daemon PATH 内）、`tailscale`（附件 URL，缺失时回退 127.0.0.1）
