# Agentic KB — Paseo 插件

把 agentic-knowledge-base（本仓库 `app/mcp.py` 提供的 stdio MCP server）接入 Paseo：

## 能力

1. **MCP 注入钩子**（`agent.create` 前置）
   - 工作区 cwd 在 KB 仓库内（向上找到 `app/mcp.py`）时，自动注入 `kb` stdio MCP server；
   - 从 KB `.env` 读 `KB_MCP_WRITABLE` / `KB_MCP_TOKEN`：开启且解析成功才向 MCP 子进程注入 token（写工具门控），否则 MCP 只读；
   - 显式传 `PYTHONPATH`（仓库根）与 `KB_DATA_DIR`（.env 值绝对化），cwd 不受 provider 归一化影响；
   - `toolPolicy.preapproved` 预批准全部 `kb_*` 工具（免逐次询问；写权限仍由 KB 侧 token 把关）。

2. **知识库统一面板**（「知识库」tab，`locations: ["workspace", "explorer"]`）
   - 两个位置都能打开：右侧边栏（Explorer）或主窗口「新建标签页」——按布局需要任选；
   - 3 个旧 tab（知识库/KB 雷达/KB 笔记）已收敛为本面板，若还留着直接关闭；
   - 数据通道双轨：Web 服务在跑时走本地 REST（`/api/notes`、`/api/digest/latest`、`/api/jobs`、`/api/admin/stats` 等，5~15ms），服务未运行时自动回退 `uv run app.kbui/kbstat` 子进程（~1s）；
   - 三个 section 常驻挂载（display 切换）：切换零延迟，雷达问答/入库中状态不丢；
   - 面板内「雷达 / 笔记 / 总览」三个 section 切换，激活 section 与选中笔记经 `useTabState` 持久化（关 tab / 重启应用后恢复）；
   - **总览 section**：数据源 `python -m app.kbstat`（不依赖 uvicorn 运行）：服务探活 / 来源·笔记·片段·分类计数 / 同步冲突 / 最新雷达 Top5 / 最近任务 / 最近事件；30s 自动刷新 + 手动刷新；
   - **雷达 section**：
     - 最新雷达推荐：评分 / 标题 / 作者 / TL;DR / 推荐理由，60s 自动刷新；
     - 每条动作，状态与 Web 一致：
       - 「问答」展开多轮追问框（服务端持久会话，入库后回答自动引用该论文全文片段；消息用宿主 Markdown 组件渲染）；
       - 「问 agent ↗」带论文上下文（标题/摘要/入库状态 + 面板内已有问答）创建一个临时 Paseo agent（`opencode/newapi/qwen3.8-27b`，build 模式，auto_accept，label `kb:paper-qa`），并直接打开其会话——深读对话在 agent 自己的 UI 里进行（原生多轮、工具调用透明、可全文检索核验；cwd=KB 仓库故自动注入 kb_* MCP），面板不做桥接；
       - 「入库」= Web 的 `POST /api/sources/arxiv`（failed 来源自动转重试；已入库/入库中按钮禁用），任务每 4s 轮询，完成后自动刷新状态；
       - 「忽略」= 推荐反馈（已忽略按钮禁用）。
     - 写门控：入库动作要求 KB `.env` 的 `KB_MCP_WRITABLE=1` + `KB_MCP_TOKEN`，否则提示关闭；
   - **笔记 section**：
     - 笔记列表（按更新时间）→ 详情 Markdown 预览（宿主 Markdown 组件；frontmatter / auto 区块标记已剥离）；
     - 「在 Paseo 编辑器打开」：渲染工作区文件链接（`data/notes/<id>/note.md`），点击由宿主在文件标签打开——主区分屏后把文件 tab 拖到右窗格，即「Agent 对话｜笔记」并排，Markdown 面板切 Source 视图就是 Paseo 编辑器，Ctrl/Cmd+S 保存；
     - 「在 Web 打开」：Electron 宿主开工作区浏览器标签，其它平台开系统浏览器。

3. **附件源**（composer 附件菜单「KB 笔记 / 来源」）
   - 检索走 `app.kbstat search`（笔记全文快照 / 来源片段摘录），服务端从 daemon workspace 列表自动发现 KB 仓库；
   - 附件 URL 指向 Tailscale 可达的 Web 界面（`/#/notes/<id>`）。

## 推荐布局

左侧边栏 ｜ Agent 对话 ｜ 笔记（主区右窗格，分屏）｜ 右侧边栏 Explorer（知识库统一面板）：

1. 右侧边栏（Explorer，文件树所在栏）的 tab 栏「+」里打开「知识库」tab；
2. 主区分屏（把某个 tab 拖到主区右缘），在右窗格点笔记详情里的文件链接打开笔记文件。

## 开发

```bash
npm install
npm run typecheck   # tsc --noEmit
paseo plugin add /path/to/tools/paseo-kb   # 目录源安装（本插件即目录源）
paseo plugin ls / paseo plugin logs paseo-kb
```

## 依赖

- Paseo 0.13+：workspace 面板统一 props（`tab`/`useTabState`）、面板 `locations: ["explorer"]`（右侧边栏）、宿主 `Markdown`（工作区文件链接行为）、`useToast`、宿主 `TextInput`
- KB 侧：`app/mcp.py`（MCP server）、`app/kbstat.py`（状态 CLI）、`app/kbui.py`（面板数据/动作 CLI）、`app/workers/`（detached 任务）
- 主机：`uv`（daemon PATH 内）、`tailscale`（附件 URL，缺失时回退 127.0.0.1）
