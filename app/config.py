"""Application settings (env / .env driven, prefix KB_).

完整说明见 .env.example 与 docs/PLAN.md 第 4 节。
"""

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="KB_", extra="ignore")

    # 数据目录（raw / notes / vectors / kb.db，全部本地）
    data_dir: str = "data"

    # --- LLM（OpenAI 兼容端点）---
    # 强模型：笔记写作 / QA / 分类命名 / TL;DR / 研究综合
    llm_strong_base_url: str = ""
    llm_strong_api_key: str = ""
    llm_strong_model: str = ""
    # 廉价模型：关键词抽取 / 反馈解析 / 打分
    llm_cheap_base_url: str = ""
    llm_cheap_api_key: str = ""
    llm_cheap_model: str = ""

    # --- 嵌入 / 重排（本地为主）---
    # embed_mode: ollama | local | openai
    embed_mode: str = "ollama"
    embed_model: str = "bge-m3"
    ollama_base_url: str = "http://127.0.0.1:11434"
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    # 重排是端到端检索的主要耗时来源；先用少量高质量候选控制延迟。
    rerank_candidates: int = Field(default=12, ge=1, le=120)

    # --- MCP（外部 agent 接口：Paseo/OpenCode 等经 stdio MCP 接入）---
    # 开启后暴露写/任务工具（建/改/删笔记、分类管理、入库、雷达等）；默认只读
    mcp_writable: bool = False
    # 写工具共享密钥：客户端（如 Paseo 插件）必须在进程 env 注入一致值才放行写操作
    mcp_token: str = ""

    # --- 应用内调度器 ---
    # false 时不启动 APScheduler（定时任务由 Paseo 计划任务等外部机制接管），避免双跑
    scheduler_enabled: bool = True

    # --- 部署 / 同步 ---
    # 只有主节点跑每日雷达等定时任务（双机一主一从）
    is_primary: bool = True
    bind_host: str = "127.0.0.1"
    # 绑定非 127.0.0.1 时必须开启认证（应用会拒绝裸奔启动）
    auth_enabled: bool = False
    auth_password: str = ""
    # 同步数据目录（外部 Syncthing 同步这个目录，含 notes/ 与 .git）
    sync_notes_dir: str = "notes"

    # --- 每日雷达 / 调度 ---
    arxiv_categories: list[str] = ["cs.CL", "cs.LG", "cs.AI", "cs.IR"]
    digest_size: int = 8
    arxiv_daily_limit: int = 40
    # arXiv 请求：可选显式 HTTP 代理（WSL 下例如 http://127.0.0.1:7897）。
    # 为空时不设置显式代理；httpx 仍会按标准环境变量处理系统代理。
    arxiv_proxy: str = ""
    arxiv_min_interval: float = 5.0
    arxiv_retry_attempts: int = 4
    arxiv_retry_max_delay: float = 300.0
    arxiv_user_agent: str = "AgenticKnowledgeBase/0.1 (personal research tool)"
    # 雷达多源（P2）：arxiv / openreview / biorxiv
    radar_sources: list[str] = ["arxiv"]
    # 忽略规则（glob，匹配标题或作者）
    radar_ignore_globs: list[str] = []
    radar_cron: str = "0 8 * * *"
    weekly_cron: str = "0 9 * * 1"
    lint_cron: str = "0 4 * * *"
    version_check_cron: str = "30 6 * * *"
    s2_api_key: str = ""

    # --- 深度研究 ---
    research_max_rounds: int = 4
    research_subq: int = 5

    # --- PPT 图理解（VLM，OpenAI 兼容，可选）---
    vision_base_url: str = ""
    vision_api_key: str = ""
    vision_model: str = ""

    # --- 音频转写（faster-whisper，可选）---
    whisper_model: str = "base"

    # --- 推送通道（P2，默认关闭）---
    push_feishu_webhook: str = ""
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_to: str = ""


settings = Settings()
