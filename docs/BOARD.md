# Collaboration progress / 协作进度

Read the existing project's team, waits and reports without controlling its agents:

```sh
superaris board /path/to/project
superaris board /path/to/project --json
superaris board /path/to/project --open
```

`--open` starts a foreground, read-only browser view on `127.0.0.1` with an
automatically selected port. `--serve` prints the same local URL without opening
a browser; `--port 8765` chooses a port explicitly. Ctrl+C ends only this view,
leaving the original team and receiver unchanged. No model or native host needs
to run to inspect the records.

The browser automatically rereads saved records every two seconds. It highlights
the current handle's owner/worker, waiting item, latest delivery or reply, next
authorized action and original task/evidence pointers. Expand details for earlier
reports and metadata. The language control changes interface labels, retaining
original task text; `--lang en` or `--lang zh` overrides the saved UI preference
for this view without changing the project.

These are project records, not process liveness probes. A saved `idle` or receiver
`running` is not an online indicator. A `completed` report still needs the original
acceptance check; `submitted` is transport delivery, and closing a wait is not a
scientific PASS. Where no acceptance is supplied, follow the original record.
Unknown delivery remains visible and is never cleared or resent from the board.

The view reads the existing `launch.json`, handles, reports, bridge and receiver
records in `.aris/workbench/`. It does not parse arbitrary task Markdown, follow
query commands, read arbitrary evidence files or create a second task ledger.
There are no dispatch, cancellation, restart or editing actions. The server serves
only this selected project's board and JSON data; it has no file-browsing endpoint.

中文：运行 `superaris board 项目目录` 查看终端摘要，加 `--open` 打开暖米色浏览器
协作视图，或用 `--serve` 仅显示本地地址。页面每两秒自动读取项目记录，中英文按钮只切
界面标签，不翻译任务正文、不修改项目语言。活跃等待、最新报告与下一授权动作优先展示，
完整元数据可展开；记录状态不是在线状态，报告完成／已投递不等于验收通过。未知投递仍需
原路径核实，板上没有重发或控制操作。Ctrl+C 只关闭本视图，不停止原团队或收件器。

See [registered results and memory](RESULTS_AND_MEMORY.md) for the actual
`watch` → `report` → original acceptance → `acknowledge` path. A bounded
clarification can target another already-bound role rather than always going
through main; it does not transfer final acceptance or shared-file ownership.

## Terminal refresh and Herdr tab / 终端刷新与 Herdr 标签页

```sh
superaris board /path/to/project --watch
superaris board /path/to/project --tab
```

`--watch` rereads the same project records every two seconds and redraws only when
records change. It works with either host; Ctrl+C stops only this foreground view.
The terminal prioritizes active waits, latest replies, unknown delivery and the next
authorized action, with a compact team summary.

`--tab` checks the existing Herdr project's main PID, effective directory and native
identity through the original owner guard, then creates a separate **Collaboration
progress** tab in that pane's workspace. It queues the same installed Python's
`board --watch` command there, without focusing it or splitting the three original
panes. Each explicit invocation creates a new tab; switch to the returned tab in
Herdr. No team, model, receiver or project record is created or changed. It never
installs Herdr or restarts a server. If the original owner is absent or changed,
use `--watch` or `--open` to read the records. Orca keeps these terminal/browser
options; `--tab` is Herdr-only. Windows command text uses PowerShell.

中文：`--watch` 每两秒读原记录，仅有变化时刷新终端；`--tab` 核实已存在的
Herdr 项目负责人后，在同一工作空间新开「协作进度」独立标签页，不挤占三窗格、
不抢焦点、不启动模型、不改任务或收件器。切到返回的标签页即可查看；每次显式调用
都会新开一页。关闭标签页或 Ctrl+C 只退出视图。负责人不在原位置时可用终端／浏览器
读记录，不会为看进度自动重建团队。

## Research brief / 科研简报

From your project directory, run one of the following commands. Pass a project
path after `brief` or `doctor` to inspect another directory.

在项目目录执行。也可在 `brief` 或 `doctor` 后指定项目路径。

```sh
superaris brief
superaris brief --hours 12 --lang en
superaris brief --usage
superaris brief --json
superaris board . --open
```

Returning through the wizard shows a short brief when there is work to show.
The browser and CLI group the last 24 hours of dated reports separately from
open items of **any age**. Review uncertain deliveries first, then decisions,
blocks and results. Click a recent report to find its task. Reports and
questions come from teammates. Only the latest report on an open task supplies
its current question. A question is not authorization. The optional `--usage`
reads [local usage](USAGE.md) for the same period by role. Missing logs are
unknown and token counts are not a bill.

重回已有项目时，向导会在有进展或待办时显示简报。看板默认列出最近 24 小时的报告，
仍未解决的任务不受时间窗限制。先核实不确定的投递，再看待决定事项、阻塞和结果。
点击简报中的报告即可定位原任务。最新报告里的问题会置顶提醒，旧问题保留在历史记录中。
`--usage` 按需读取同一时段的本地角色用量，缺失数据按未知处理，不能据此推算账单。

Add an optional stage when registering a task and a question when reporting a decision point.
阶段名可自定，下面的示例仅登记等待与上报问题，不会启动实验。

```sh
superaris watch . --id pilot --stage experiment --worker-role engineer --wait-for "Pilot results" --query "See pilot/RESULT.md" --next "Check the original sample and budget"
superaris report . --id pilot --outcome blocked --message "Pilot finished at 8k. See pilot/RESULT.md" --question "Is a 16k run in scope?"
```

Stage filters group handoffs. Separately, if ARIS has recorded runs under
`.aris/runs/*.json`, the board shows their saved phases and blocked gates,
most recently updated first. A provisional review remains provisional even
when the run policy allows advancement. The handoff section lists only paths
and modification times for `HANDOFF.md`, `NEXT_SESSION.md`, `RESEARCH_BRIEF.md`
and `research-wiki/query_pack.md` when present.

阶段筛选按派工标签分组。流程进展直接读取原有 ARIS 运行记录，按更新时间排列。
已执行、临时评审和已验收分别显示。交接区只展示已有交接文件的路径与修改时间，不读取其正文。

## Diagnostics

```sh
superaris doctor
superaris doctor --offline --json
```

The default inspects the local receiver lock and verifies Herdr roles in
the saved session. Orca and Rex roles use recorded data only. The lock shows
occupancy at the time of inspection, not successful delivery. Offline mode
reads only saved metadata. Neither mode controls a session, resets a binding
or retries a prompt. For a recovered Claude lead follow the
[original-pane procedure](WINDOWS.md#main-pane-returns-to-powershell--主控退回终端).

默认检查本地收件器锁，并在已绑定的 Herdr 会话中核实角色。Orca 和 Rex 只显示
保存的角色记录。持锁不代表交付成功。加 `--offline` 只读本地记录。
诊断不会代替你重启、换绑或重发任务。
