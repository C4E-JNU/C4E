"""配置：pydantic-settings，环境变量驱动。

数据层只有一种 SQLite（WAL），零外部服务、重启不丢会话。
不为"可切换"而维护多套后端——那是框架能力，不是产品功能。
"""
from __future__ import annotations

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="FW2_", extra="ignore")

    # 模型：官方 provider 全名。2026-12 起供应商只保留 deepseek-flash（多模态）
    # 与 deepseek-v4-pro（纯文本）两个 id，旧的 deepseek-chat / v4.1-flash 会 400
    model: str = "deepseek:deepseek-flash"
    # 同时认 FW2_DEEPSEEK_API_KEY（带前缀）和 DEEPSEEK_API_KEY（通用）
    deepseek_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("FW2_DEEPSEEK_API_KEY", "DEEPSEEK_API_KEY"),
    )
    system_prompt: str = (
        "你是 fastWork 助手。可以调用工具完成计算、读写工作区文件、搜索网页、执行命令。"
        "调用工具后基于真实结果回答，不要编造；引用网页时保留标题与链接。"
        "工具被权限拒绝时，向用户说明原因并给出替代方案，不要反复重试同一个调用。"
        "回答保持简洁。"
    )

    # 会话持久化：单一 SQLite，WAL 模式，零外部服务
    sqlite_path: str = "data/checkpoints.sqlite"

    # 数据目录
    data_dir: str = "data"

    # 默认工作区：分组文件夹都建在它下面（容器里挂到 /workspace）
    workspace: str = "workspace"

    # 上下文预算：达到 80% 触发摘要压缩（见 agent.py 的 SummarizationMiddleware）
    context_budget: int = 64000

    # 静态前端产物（web/out）。存在就由后端直接托管，单端口跑完整应用
    static_dir: str = "web/out"

    # 服务
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
