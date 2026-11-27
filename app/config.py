"""配置：pydantic-settings，环境变量一键切换本地/生产。

本地默认零外部服务（内存 checkpointer）；生产只改环境变量即可切到
Postgres + Redis，代码不动——这是生产级应用的标准做法。
"""
from __future__ import annotations

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_prefix="FW2_", extra="ignore")

    # 模型：deepseek:deepseek-chat 走官方 provider；留空则降级 Mock
    model: str = "deepseek:deepseek-chat"
    # 同时认 FW2_DEEPSEEK_API_KEY（带前缀）和 DEEPSEEK_API_KEY（通用）
    deepseek_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("FW2_DEEPSEEK_API_KEY", "DEEPSEEK_API_KEY"),
    )
    system_prompt: str = (
        "你是 fastWork 助手。可以调用工具完成计算、读写工作区文件、搜索和运行 Python。"
        "调用工具后基于真实结果回答，不要编造。回答保持简洁。"
    )

    # checkpointer 后端：memory | sqlite | postgres
    checkpointer: str = "memory"
    sqlite_path: str = "data/checkpoints.sqlite"
    postgres_dsn: str = ""

    # 数据目录
    data_dir: str = "data"

    # 工具边界
    workspace: str = "."

    # 服务
    host: str = "127.0.0.1"
    port: int = 8000
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    @property
    def use_mock(self) -> bool:
        return self.model.startswith("mock:") or not self.deepseek_api_key

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
