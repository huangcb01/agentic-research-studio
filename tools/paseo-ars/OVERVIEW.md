# Agentic Research Studio (ARS) — Paseo 插件

把 Agentic Research Studio（ARS，仓库 `app/mcp.py` 提供的 stdio MCP server 及 SuperARIS / ARIS 科研课题桥接）接入 Paseo：

## 能力

1. **MCP 注入钩子**（`agent.create.before`）
   - 工作区 cwd 在 KB 仓库内或课题子目录 `projects/<slug>/` 内（向上找到 `app/mcp.py`）时，自动通过 `uv --directory <repo> run python -m app.mcp` 注入 `kb` stdio MCP server；
   - 从 KB `.env` 读 `KB_MCP_WRITABLE` / `KB_MCP_TOKEN`：个人模式只需显式开启 `KB_MCP_WRITABLE`，token 仅作为可选的外部 agent 进程间门控；
   - 显式传 `PYTHONPATH`（仓库根）与 `KB_DATA_DIR`（.env 值绝对化），cwd 不受 provider 归一化或子目录工作区影响；
   - `toolPolicy.preapproved` 在调用方已有条目之后追加全部 `kb_*` 工具（免逐次询问；写权限仍由 KB 侧 token 把关）。

2. **科研课题工作台面板**（「科研课题」独立 tab，`id: "kb-research"`，`locations: ["workspace", "explorer"]`）
   - **双视图自动切换**：在 KB 根目录打开时展示 `projects/` 全部课题总览（支持内联新建课题、可选初始化独立 Git 仓库、可选关联已有 KB 研究笔记一键导入 `RESEARCH_BRIEF.md`、一键创建并进入课题工作区、全局体检）；在 `projects/<slug>/` 独立课题工作区打开时自动锁定到当前课题看板（可随时切回「← 全部课题」）；
   - **调研双向打通**：`/research <问题>` 自动识别当前工作区——在 KB 根目录沉淀个人研究笔记，在课题工作区自动双写 KB 研究笔记与课题 `RESEARCH_BRIEF.md` / `research-wiki/query_pack.md`，与 ARIS 下游角色无缝衔接；
   - **独立课题工作区（1 课题 = 1 本地工作区）**：通过 Paseo SDK 创建 `cwd = projects/<slug>/` 的本地目录工作区（未独立 `git init` 时自动归组到 KB 项目下），实现课题文件、终端与会话隔离；
   - **Paseo 原生三角色团队（全部默认 `antigravity/gemini-4-neon` / `full-access` / `thinking: high`）**：支持 `main` / `engineer` / `writer` 三角色一键拉起或单角色启动，实时显示 Paseo agent 运行/待审批/出错/空闲状态并一键跳转会话；
   - **科研进度与决策闭环**：置顶展示待决策/受阻/投递待核与 24h 回报并支持「去主控拍板 ↗」；展示 `.aris/runs/*.json` 阶段进度、按阶段筛选的任务流水线、交接与 `research-wiki/*.md` 文档直开、离线/实时体检、Token 用量折叠区，以及一键在 Paseo 内嵌浏览器打开 SuperARIS 原生网页看板的兜底入口。

3. **知识库统一面板**（「知识库」tab，`locations: ["workspace", "explorer"]`）
   - 两个位置都能打开：右侧边栏（Explorer）或主窗口「新建标签页」——按布局需要任选；
   - 3 个旧 tab（知识库/论文雷达/KB 笔记）已收敛为本面板，若还留着直接关闭；
   - 数据通道以本地 REST 为主；总览、雷达、笔记等只读路径在服务未运行时可回退 CLI，写操作会先静默启动本地后台；
   - 所有 section 常驻挂载（display 切换）：切换零延迟，雷达问答/入库中状态不丢；
   - 面板内「论文雷达 / 来源 / 笔记 / 分类 / 搜索 / 体检 / 设置 / 任务 / 总览」切换，激活 section 与选中笔记经 `useTabState` 持久化；
   - Agent composer 支持 `/research <问题>`，向当前 agent 注入深度研究 skill，由 agent 使用知识库 MCP 和可用网络工具完成研究并写入研究笔记；
   - Agent composer 支持 `/superaris [指令]`，向当前 agent 注入 `.agents/skills/superaris-research/SKILL.md`，由 agent 自动代跑 `kb-research` 管理 `projects/` 课题、校验 KB MCP 打通、查看 SuperARIS 进展/看板/用量及启动多 agent 工作台；
   - AI 论文深度研究 skill 位于工作区 `.agents/skills/ai-paper-research/`，SuperARIS / ARIS 课题管理 skill 位于 `.agents/skills/superaris-research/`；
   - **总览 section**：数据源 `python -m app.kbstat`（不依赖 uvicorn 运行）：服务探活 / 来源·笔记·片段·分类计数 / 同步冲突 / 最新论文雷达 Top5 / 最近任务 / 最近事件；30s 自动刷新 + 手动刷新；
   - **论文雷达 section**：
     - 最新论文雷达推荐：评分 / 标题 / 作者 / TL;DR / 推荐理由，60s 自动刷新；
     - 每条动作，状态与 Web 一致：
       - 「问答」展开多轮追问框（服务端持久会话，入库后回答自动引用该论文全文片段；消息用宿主 Markdown 组件渲染）；
       - 「问 agent ↗」带论文上下文（标题/摘要/入库状态 + 面板内已有问答）创建一个临时 Paseo agent（`antigravity/gemini-4-neon`，`full-access` 模式，thinking `high`，label `kb:paper-qa`），并直接打开其会话——深读对话在 agent 自己的 UI 里进行（原生多轮、工具调用透明、可全文检索核验；cwd=KB 仓库故自动注入 kb_* MCP），面板不做桥接；
       - 「入库」= Web 的 `POST /api/sources/arxiv`（failed 来源自动转重试；已入库/入库中按钮禁用），任务每 4s 轮询，完成后自动刷新状态；
       - 「忽略」= 隐藏当前推荐；“入库”才会下载全文并生成可检索的来源/笔记。兴趣主题固定在画像区域完成，不在每篇论文卡片上重复提供“收藏/拉黑”；
      - 「图」展开论文图：桌面端点图片直接在文件标签页打开原图（Paseo 内置图片面板，可缩放）。拿不到磁盘文件或宿主没接住时，回退到工作区浏览器标签。
      - 「PDF」：Paseo 内置浏览器标签渲染不了 PDF，所以桌面端用文件标签页里的 PDF 面板打开。已入库的论文打开来源原件；未入库的由 KB 服务按需下载一份到 `data/cache/radar-pdf/`（文件名是 arXiv id，首次打开要等下载，之后直接用缓存）。下载失败或不在桌面端时照旧开系统浏览器；
   - 写门控：个人 Paseo 工作区只需 KB `.env` 的 `KB_MCP_WRITABLE=1`；`KB_MCP_TOKEN` 仅作为外部 agent 的可选进程间门控，不提供登录；
   - **笔记 section**：
     - 笔记列表（按更新时间）→ 详情 Markdown 预览（宿主 Markdown 组件；frontmatter / auto 区块标记已剥离）；
     - 「在 Paseo 编辑器打开」：渲染工作区文件链接（笔记本体在 `data/notes/` 下），点击由宿主在文件标签打开——主区分屏后把文件 tab 拖到右窗格，即「Agent 对话｜笔记」并排，Markdown 面板切 Source 视图就是 Paseo 编辑器，Ctrl/Cmd+S 保存；
   - 「打开原件」（来源页「原件 ↗」、搜索页「打开原文」、笔记里的附件）：
     - PDF、图片、常见文本：桌面端直接在文件标签页打开，图片用 Paseo 内置图片面板，PDF 用本插件注册的 PDF 面板（Paseo 没有内置 PDF 面板）。来源页的「在文件标签页打开原件」链接是同一入口，各平台可点；
     - 其余类型（docx / pptx / zip …）、带页码的「原文 pN」跳转、拿不到磁盘文件或非桌面端：照旧开系统浏览器。

4. **PDF 文件面板**（`kb-pdf`）：接管工作区里 `.pdf` 文件的文件标签页，用平台自带的 PDF 查看器显示；Android 不支持内联 PDF。雷达里的「PDF」按钮、来源页的「原件 ↗」、笔记里的 PDF 附件都经它显示。

3. **附件源**（composer 附件菜单「KB 笔记 / 来源」）
   - 检索走 `app.kbstat search`（笔记全文快照 / 来源片段摘录），服务端从 daemon workspace 列表自动发现 KB 仓库；
   - 附件 URL 指向本机后台的原件/笔记接口。

## 推荐布局

左侧边栏 ｜ Agent 对话 ｜ 笔记（主区右窗格，分屏）｜ 右侧边栏 Explorer（知识库统一面板）：

1. 右侧边栏（Explorer，文件树所在栏）的 tab 栏「+」里打开「知识库」tab；
2. 主区分屏（把某个 tab 拖到主区右缘），在右窗格点笔记详情里的文件链接打开笔记文件。

## 开发

```bash
npm install
npm run typecheck   # tsc --noEmit
paseo plugin add /path/to/tools/paseo-ars   # 目录源安装（本插件即目录源）
paseo plugin ls / paseo plugin logs paseo-ars
```

## 依赖

- Paseo 0.15+：`server.addHook`（0.15 起；旧的 `server.before` 已废弃）、workspace 面板统一 props（`tab`/`useTabState`）、面板 `locations: ["explorer"]`（右侧边栏）、宿主 `Markdown`（工作区文件链接行为）、文件面板 `addFilePanel` + `DocumentFrame`、`useToast`、宿主 `TextInput`
- KB 侧：`app/mcp.py`（MCP server）、`app/kbstat.py`（状态 CLI）、`app/kbui.py`（面板数据/动作 CLI）、`app/workers/`（detached 任务）
- 主机：`uv`（daemon PATH 内）；个人模式附件和原件链接固定走 `127.0.0.1`
