"""配置：pydantic-settings，环境变量驱动。

数据层只有一种 SQLite（WAL），零外部服务、重启不丢会话。
不为"可切换"而维护多套后端——那是框架能力，不是产品功能。
"""
from __future__ import annotations

from pathlib import Path

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# 项目根（app/ 的上一层）。所有相对路径都以它为锚点。
#
# 为什么不用「进程当前目录」（2026-12-01 修复）：
# 之前 sqlite_path / data_dir / workspace / static_dir 全是裸相对路径，只有在
# 项目根目录下启动才正确。一旦用户从别处 `uvicorn api.main:app`（或在 IDE 里
# 用别的 Working directory 跑），会静默出现两类事故：
#   1. 数据库落到别处 → 历史上全是空会话；
#   2. web/out 找不到 → 首页 404，但 /api 一切正常，极难定位。
# 主流做法都是锚定包/项目根（Next 的 next.config 目录、Django 的 BASE_DIR），
# 而不是依赖 cwd。这里用 __file__ 反推，与启动目录彻底解耦。
PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # .env 也锚到项目根，避免「在别的目录启动就读不到 .env」
        env_file=str(PROJECT_ROOT / ".env"),
        env_prefix="FW2_",
        extra="ignore",
    )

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

    @model_validator(mode="after")
    def _anchor_relative_paths(self) -> "Settings":
        """把四个裸相对路径就地改成以项目根为锚的绝对路径。

        放在校验后统一改写，是为了让 20 多处 `Path(settings.xxx)` 的调用点
        一行都不用动；环境变量里给了绝对路径则原样保留（容器挂载 / 自定义目录）。
        """
        for name in ("sqlite_path", "data_dir", "workspace", "static_dir"):
            raw = getattr(self, name, "")
            if raw and not Path(raw).is_absolute():
                object.__setattr__(self, name, str((PROJECT_ROOT / raw).resolve()))
        return self


settings = Settings()
