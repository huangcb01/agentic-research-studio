"""Detached 后台 worker：由 MCP（kb_* 任务工具）或 Paseo 定时任务触发。

与 uvicorn 进程内的 tasks 池解耦：
- 状态统一落 jobs 表（app/core/tasks.py 同一张表），MCP kb_job_status、
  Web /api/jobs、Paseo 面板三处读到的是同一份状态；
- worker 是 detached 子进程（start_new_session），不随 MCP / agent 会话消亡，
  长任务也不阻塞 MCP stdio 通道。

入口约定：python -m app.workers.<kind> --job-id <id> [业务参数]
业务函数签名 fn(job_id: str = "")，进度走 tasks.set_progress，
结束后 base.run_job 在 log 追加一行 `RESULT: <json>` 供 kb_job_status 提取。
"""
