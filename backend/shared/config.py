"""应用配置。

集中管理"易变的外部依赖配置"（模型供应商、数据库、邮件），
使业务代码不直接读取环境变量，也便于未来切换实现。

v1（PRD_v2）只有单进程、单库：不再有客户端/服务端角色、服务端连接、
联邦与备份开关；知识库（KB）是索引隔离单位，维度记在每个 KB 上。
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/shared/config.py -> shared -> backend
BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent


def _resolve_data_dir() -> Path:
    """数据目录。

    桌面安装包由 Tauri 传入 A4S_DATA_DIR（%APPDATA%\\A4S），
    开发态不带该变量，仍然落在 backend/data。
    """
    override = os.getenv("A4S_DATA_DIR", "").strip()
    return Path(override).expanduser().resolve() if override else BACKEND_DIR / "data"


DATA_DIR = _resolve_data_dir()

# .env 的位置：桌面版放到可写的数据目录，开发态仍是项目根目录
ENV_PATH = DATA_DIR / ".env" if os.getenv("A4S_DATA_DIR", "").strip() else ROOT_DIR / ".env"

# 上传原文件与解析出的图片都落在 data 下。模块加载即建好，
# 避免导入、切分、解析各处重复 mkdir。
UPLOADS_DIR = DATA_DIR / "uploads"
IMAGES_DIR = DATA_DIR / "images"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
IMAGES_DIR.mkdir(parents=True, exist_ok=True)

# 版本号只有这一处。改版本时改这里，健康检查、设置页、OpenAPI 会一起跟上。
APP_VERSION = "0.2.0"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(ENV_PATH), str(ROOT_DIR / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: str = "dev"
    log_level: str = "INFO"

    # 关系库：v1 固定一个库文件，默认落在 DATA_DIR 下，
    # 不依赖启动目录；显式 DATABASE_URL 仍然优先。
    database_url: str = "sqlite:///./app.db"

    # LLM（OpenAI 兼容协议）
    llm_provider: str = "deepseek"
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    llm_temperature: float = 0.3
    llm_timeout: int = 60

    # Embedding：只作为「新建 KB 的默认值」。
    # 真正参与检索的维度是 knowledge_base.dim（由索引重建时的探针向量写回），
    # 不再用这里的全局值去推断已有索引的维度。
    embedding_provider: str = "local"
    embedding_model: str = "BAAI/bge-base-zh-v1.5"
    embedding_base_url: str = ""
    embedding_api_key: str = ""
    embedding_dimension: int = 768

    # HuggingFace 下载源。国内直连 huggingface.co 常超时，默认走镜像；
    # 置空则使用 huggingface_hub 自身默认（适合海外或已配代理的环境）。
    hf_endpoint: str = "https://hf-mirror.com"

    # SMTP
    smtp_host: str = "smtp.qq.com"
    smtp_port: int = 465
    smtp_use_ssl: bool = True
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_to: str = ""

    # 定时回顾
    scheduler_enabled: bool = False
    scheduler_cron_day_of_week: str = "mon"
    scheduler_cron_hour: int = 9
    scheduler_cron_minute: int = 0

    # 解析：MinerU 不可用时由 ingest 回退到 builtin（只记 warning，不阻断启动）。
    mineru_enabled: bool = True
    mineru_command: str = "mineru"
    # 留空 = 自动探测 soffice（PPTX → PDF 用）。
    libreoffice_path: str = ""

    # 错题调度（FSRS）
    fsrs_enabled: bool = True

    @property
    def resolved_database_url(self) -> str:
        """把 sqlite 相对路径解析到 DATA_DIR 下，避免依赖启动目录。"""
        url = self.database_url
        if url.startswith("sqlite:///./"):
            rel = url.removeprefix("sqlite:///./")
            # 兼容旧的 data/app.db 写法：DATA_DIR 本身已经是 data 目录
            if rel.startswith("data/"):
                rel = rel.removeprefix("data/")
            return f"sqlite:///{(DATA_DIR / rel).as_posix()}"
        return url

    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_api_key and self.llm_base_url and self.llm_model)

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.smtp_user and self.smtp_password and self.smtp_to)


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()

# 必须早于任何 huggingface_hub / sentence_transformers 的 import：
# 它们在校验 endpoint 时把 HF_ENDPOINT 读成模块级常量，之后再设无效。
# config 是项目里最早被导入的模块，放在这里最保险。
if settings.hf_endpoint:
    os.environ.setdefault("HF_ENDPOINT", settings.hf_endpoint)
