---
name: superaris-research
description: 通过本仓库的 kb-research 桥接工具管理 SuperARIS + ARIS 科研课题、打通个人知识库（KB）MCP 读写、查看课题进展/看板/用量、启动多 agent 科研工作台，以及同步 third_party/aris 和 third_party/superaris 子树。适用于用户说“新建课题”“初始化课题”“启动 SuperARIS”“查看课题列表/进展/看板/用量”“检查 ARIS/KB 联通”“给角色准备 ARIS 技能”“更新 ARIS/SuperARIS 子树”等无需用户手动敲命令的场景。
---

# SuperARIS × Agentic KB 课题管理与联动

本 skill 指导当前 agent 在本仓库内代用户操作 `kb-research` CLI，将集中课题目录 `projects/<课题名>/`、上游子树 `third_party/aris` + `third_party/superaris` 与个人知识库 MCP（`app/mcp.py`）顺畅打通，用户全程用自然语言即可，无需手敲命令。

## 架构与目录约定

- **课题根目录**：`projects/<课题名>/`（课题名仅允许字母、数字、`.`、`_`、`-`，且以字母或数字开头；主仓库 `.gitignore` 默认忽略 `projects/*`，不污染 KB 仓库）。
- **上游子树**：`third_party/aris`（ARIS 88 个科研技能与脚本）与 `third_party/superaris`（已以 editable 方式装入 `.venv`）。
- **桥接入口**：`uv run kb-research <子命令>`，所有经由它的 `start` / `superaris` 调用都会**自动绑定** `SUPERARIS_ARIS_REPO=<repo>/third_party/aris`，不会重复联网拉取缓存。
- **KB MCP 打通**：`init` 会在课题目录写入 `.mcp.json`（Claude Code）、`.codex/config.toml`（Codex CLI）、`KB_INTEGRATION.md` 以及 `CLAUDE.md` / `AGENTS.md` / `GEMINI.md` 的受控指引块（与 SuperARIS 的 recovery 块共存、幂等更新、不覆盖用户手写内容）。
- **切勿直接编辑 `third_party/aris` 或 `third_party/superaris` 内文件**，保持子树干净以便后续 `git subtree pull --squash`。

## 意图路由与执行流程

所有命令都在仓库根目录执行。

### 1. 查看已有课题
用户问“有哪些课题 / 列出课题”时：
```bash
uv run kb-research list
```
向用户简洁汇报每个课题的目录、是否已打通 `kb-mcp`、是否已绑定 `superaris` 以及是否有 `research-wiki`。

### 2. 新建并打通课题
用户说“新建一个 xxx 课题 / 初始化课题 xxx”或“根据某篇研究笔记立项”时：
1. 若用户只给中文主题名，拟定一个简洁合法的英文/拼音 slug（如 `llm-kv-cache`），并在标题保留原中文名（`--title "..."`）；若用户明确给了英文名则直接使用。
2. 如用户希望从已有 KB 研究笔记立项，先列出候选笔记确认 `note_id`：
   ```bash
   uv run kb-research notes --q "<关键词>"
   ```
3. 执行初始化与自检（可按需附带 `--from-note <note_id>` 将 KB 笔记与关联论文灌入 `RESEARCH_BRIEF.md`，以及 `--git-init` 初始化独立 Git 仓库）：
   ```bash
   uv run kb-research init <slug> --title "<课题标题>" [--from-note <note_id>] [--git-init]
   uv run kb-research doctor <slug>
   ```
4. 检查 `doctor` 输出中的 `kb_mcp_handshake` 是否为读写模式；若 `.env` 尚未开启 `KB_MCP_WRITABLE=1`，提醒用户当前为只读模式及开启方式。
5. 简要回报生成的路径、MCP 状态、是否已灌入调研笔记，以及下一步如何在 Paseo「科研课题」面板或 CLI 启动团队。

### 3. 检查课题与环境健康度
用户说“检查课题 / 看看 ARIS 和 KB 通不通 / doctor”时：
- **KB + 子树 + 课题 MCP 联通检查**：
  ```bash
  uv run kb-research doctor            # 全局（子树 + KB MCP 握手）
  uv run kb-research doctor <slug>     # 含指定课题配置
  ```
- **SuperARIS 工作台层只读诊断**（注意 `superaris` 子命令需要传路径 `projects/<slug>`）：
  ```bash
  uv run kb-research superaris doctor projects/<slug> --lang zh
  ```

### 4. 查看课题进展、看板与用量（全只读，可直接跑）
注意透传给 `superaris` 时必须使用课题目录路径 `projects/<slug>`：
- **最近 24 小时进展与待决事项**：
  ```bash
  uv run kb-research superaris brief projects/<slug> --lang zh
  ```
  需要更长窗口可加 `--hours <N>`，顺带看用量可加 `--usage`。
- **只读协作进度看板**：
  - 在对话内总结进度：
    ```bash
    uv run kb-research superaris board projects/<slug> --json --lang zh
    ```
  - 用户明确要求在浏览器打开可视化看板（**长驻命令，必须放到后台执行**）：
    ```bash
    uv run kb-research superaris board projects/<slug> --open --lang zh
    ```
- **本地角色用量统计**：
  ```bash
  uv run kb-research superaris usage projects/<slug> --by-role --lang zh
  ```

### 5. 为课题角色准备 ARIS 技能上下文
用户说“给某课题的 main/engineer/writer 准备某个 ARIS 技能”或想查找可用技能时：
1. 查技能名请读 `third_party/aris/docs/SKILLS_CATALOG.md`（例如 `research-pipeline`、`idea-discovery`、`experiment-bridge`、`auto-review-loop`、`paper-writing`、`novelty-check`、`rebuttal` 等）。
2. 为角色准备上下文（只落盘准备包，不发送模型输入）：
   ```bash
   uv run kb-research superaris context projects/<slug> --role <main|engineer|writer> --skill <skill-name>
   ```

### 6. 预览并启动 SuperARIS 团队工作台
用户说“启动 xxx 课题的 SuperARIS / 跑一下多 agent 团队”时，**必须遵循两步确认流程**：

1. **先做离线预览（`--plan`，零副作用、不启进程）**：
   - 如课题目录尚未初始化，先跑 `uv run kb-research init <slug>`。
   - 按用户指定的团队预设/角色/模型/任务拼装参数：
     - 常用 `--preset`：`codex`（默认，全 Codex）、`cc-codex`（Claude 主控+写作，Codex 工程）、`cc-codex-agy`（Claude 主控，Codex 工程，Antigravity 写作）；
     - 也可自定义 `--role main=<codex|claude|agy|pi>`、`--role engineer=...`、`--role writer=...`、`--model ROLE=MODEL`、`--host <herdr|orca|rex>`、`--skill <name>`、`--task "<任务说明>"`、`--only-role <role>`。
   - 执行预览：
     ```bash
     uv run kb-research start <slug> --plan [其他参数]
     ```
   - 用通俗中文向用户汇总即将启动的工作台（host）、各角色所用客户端/模型、写入范围与初始任务，等待用户确认。
2. **用户确认后再真正启动**：
   - 在 agent 非交互环境里优先追加 `--no-attach` 避免抢占终端并把启动结果回传给用户；若命令耗时较长放到后台执行：
     ```bash
     uv run kb-research start <slug> --no-attach [用户确认的参数]
     ```
   - 若用户要求进入交互式菜单向导（`uv run kb-research superaris`）或交互式附着到 Herdr 窗格，明确提示该操作需要在用户自己的终端里运行并给出对应单条命令。
   - 严禁未经用户明确确认就执行 `reset`、`--clear-recovery` 或 `--rebuild-missing`。

### 7. 同步上游 ARIS / SuperARIS 子树更新
用户说“更新 ARIS / SuperARIS 到最新版”时：
1. 先检查 `git status --short`；若主仓库工作区有未提交修改，**立即停止**并告知用户需先提交或暂存（`git subtree pull` 要求工作区干净）。
2. 查看上游最新提交并先向用户确认将要拉取的变更：
   ```bash
   git fetch --no-tags aris main && git log --oneline -n 5 aris/main
   git fetch --no-tags superaris main && git log --oneline -n 5 superaris/main
   ```
3. 用户确认后执行（放到后台避免阻塞，且先刷新索引）：
   ```bash
   git update-index -q --refresh
   git subtree pull --prefix=third_party/aris aris/main --squash
   git subtree pull --prefix=third_party/superaris superaris/main --squash
   ```
4. 更新完成后执行 `uv run kb-research doctor` 验证子树与依赖均正常。

## 与知识库 MCP 及统一调研内核的配合提示

- 需要查个人已有论文、笔记、雷达推荐或直接把 arXiv 论文入库时，直接使用当前会话已注入的 `kb_*` MCP 工具（如 `kb_search`、`kb_list_sources`、`kb_read_note`、`kb_get_bibtex`、`kb_ingest_file(arxiv_id=...)`、`kb_create_note(note_type="research")`）。
- **文献调研统一内核**：无论在知识库根目录还是在 `projects/<slug>/` 课题目录做文献调研，都可直接使用 `.agents/skills/ai-paper-research/SKILL.md`（即 `/research`）及其检索/去重/引用核验脚本；在课题目录中会自动将调研结果双写到个人 KB 研究笔记与课题 `RESEARCH_BRIEF.md` / `research-wiki/query_pack.md`，与 ARIS 下游的 `idea-creator`、`novelty-check`、`experiment-plan`、`paper-write` 无缝衔接。
- 如用户先在 KB 根目录用 `/research` 做了前期摸底，可直接用 `uv run kb-research init <slug> --from-note <note_id>` 或在 Paseo「科研课题」面板新建课题时关联该笔记，一键转为正式课题。
