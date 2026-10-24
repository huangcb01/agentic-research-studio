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

4. **KB 雷达面板**（workspace tab「KB 雷达」）
   - 最新雷达推荐：评分 / 标题 / 作者 / TL;DR / 推荐理由，60s 自动刷新；
   - 每条三个动作，状态与 Web 一致：
     - 「问答」展开多轮追问框（服务端持久会话，入库后回答自动引用该论文全文片段；消息用宿主 Markdown 组件渲染）；
     - 「入库」= Web 的 `POST /api/sources/arxiv`（failed 来源自动转重试；已入库/入库中按钮禁用），任务每 4s 轮询，完成后自动刷新状态；
     - 「忽略」= 推荐反馈（已忽略按钮禁用）。
   - 写门控：入库动作要求 KB `.env` 的 `KB_MCP_WRITABLE=1` + `KB_MCP_TOKEN`，否则提示关闭。

5. **KB 笔记面板**（workspace tab「KB 笔记」）
   - 笔记列表（按更新时间）→ 详情 Markdown 预览（宿主 Markdown 组件；frontmatter / auto 区块标记已剥离）；
   - 选中笔记经 `useTabState` 持久化，关 tab / 重启应用后恢复；
   - 「在 Paseo 编辑器打开」：渲染工作区文件链接（`data/notes/<id>.md`），点击由宿主在文件标签打开——Markdown 面板切 Source 视图即 Paseo 编辑器，Ctrl/Cmd+S 保存；
   - 「在 Web 打开」：Electron 宿主开工作区浏览器标签，其它平台开系统浏览器。

## 开发

```bash
npm install
npm run typecheck   # tsc --noEmit
paseo plugin add /path/to/tools/paseo-kb   # 目录源安装（本插件即目录源）
paseo plugin ls / paseo plugin logs paseo-kb
```

## 依赖

- Paseo 0.13+：workspace 面板统一 props（`tab`/`useTabState`）、宿主 `Markdown`（工作区文件链接行为）、`useToast`、宿主 `TextInput`
- KB 侧：`app/mcp.py`（MCP server）、`app/kbstat.py`（状态 CLI）、`app/kbui.py`（面板数据/动作 CLI）、`app/workers/`（detached 任务）
- 主机：`uv`（daemon PATH 内）、`tailscale`（附件 URL，缺失时回退 127.0.0.1）
