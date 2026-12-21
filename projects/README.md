# Research Projects

集中存放由 SuperARIS + ARIS 驱动的科研课题目录，每个课题一个子目录（`projects/<topic>/`）。

- 本目录内各课题子目录默认被主仓库 `.gitignore` 忽略，避免实验数据、日志、checkpoint 和 `.aris/` 运行态污染知识库主仓库；
- 如需为某个具体课题单独做版本管理，可在 `projects/<topic>/` 内独立执行 `git init`。

## 快速开始

- **自然语言 / Paseo（推荐）**：直接对 agent 说“新建课题 xxx / 检查课题联通 / 查看课题进展 / 启动 SuperARIS”，或在 Paseo 输入 `/superaris <指令>`（对应项目 skill `.agents/skills/superaris-research/SKILL.md`）。
- **手动命令**：

```bash
# 1. 初始化课题目录并注入 KB MCP 与协作指引
uv run kb-research init my-topic

# 2. 检查 ARIS 子树与 KB MCP 联通状态
uv run kb-research doctor my-topic

# 3. 预览或启动 SuperARIS（自动绑定本仓库 third_party/aris）
uv run kb-research start my-topic --plan
uv run kb-research start my-topic
```
