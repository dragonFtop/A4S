"""数据库会话管理（v1 单库）。

- engine 由 DATABASE_URL 决定（默认 backend/data/app.db），切换 PostgreSQL 只需改配置；
- get_db 供 FastAPI 依赖注入；
- init_db 启动时执行 Alembic 迁移到 head（失败回退 create_all），并保证至少有一座知识库。
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session, sessionmaker

from shared.config import BACKEND_DIR, DATA_DIR, settings
from shared.infrastructure.db.base import Base

if TYPE_CHECKING:
    from shared.infrastructure.db.models import KnowledgeBaseORM

logger = logging.getLogger(__name__)

url = settings.resolved_database_url
_connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}

if url.startswith("sqlite"):
    Path(DATA_DIR).mkdir(parents=True, exist_ok=True)

engine = create_engine(url, connect_args=_connect_args, future=True)

if url.startswith("sqlite"):
    # SQLite 默认不启用外键约束（PRAGMA foreign_keys=0），
    # 而 v1 的级联删除（kb→document→chunk、错题关联）完全依赖它。
    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _record) -> None:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, future=True)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_default_kb(db: Session) -> "KnowledgeBaseORM | None":
    """库里一条知识库都没有时，建「我的知识库」。

    返回新建的 ORM 对象；已存在则返回 None。是否提交由调用方决定。
    默认嵌入参数只用于新建 KB——之后每座 KB 的 dim/threshold 由重建流程写回。
    """
    from shared.infrastructure.db.models import KnowledgeBaseORM

    exists = db.scalar(select(KnowledgeBaseORM.id).limit(1))
    if exists is not None:
        return None

    kb = KnowledgeBaseORM(
        id=str(uuid4()),
        name="我的知识库",
        description="",
        embedding_provider=settings.embedding_provider,
        embedding_model=settings.embedding_model,
        dim=settings.embedding_dimension,
        metric="cosine",
        normalized=1,
        threshold=0.42,
        threshold_meta={"method": "default", "samples": 0, "calibrated": False},
        status="ready",
        index_build_id="",
        index_table="",
        created_at=datetime.now(timezone.utc),
    )
    db.add(kb)
    db.flush()
    return kb


def init_db() -> None:
    """执行迁移到最新版本。失败时回退到 create_all（仅用于首次启动的兜底）。"""
    from alembic import command
    from alembic.config import Config

    from shared.infrastructure.db import models  # noqa: F401  注册元数据

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", url)
    try:
        command.upgrade(cfg, "head")
    except Exception as exc:  # 迁移失败不应让应用完全起不来
        logger.warning("Alembic 迁移失败，回退到 create_all：%s", exc)

    # 迁移到 head 后再补一次 create_all：幂等，用于给已到 head 的旧库补齐
    # 后续新增但未生成独立 revision 的表（如 retrieval_log）。
    Base.metadata.create_all(bind=engine)

    with SessionLocal() as db:
        ensure_default_kb(db)
        db.commit()


# ---- 向量库（sqlite-vec）----
# 在 engine 建好后立刻给连接加载扩展，之后所有连接都能用 vec0 语法。
from shared.infrastructure.vectorstore.sqlite_vec_store import (  # noqa: E402
    SqliteVecStore,
    attach_sqlite_vec,
)

VEC_ENABLED = attach_sqlite_vec(engine)

# ---- 全文检索（FTS5）----
# 虚表只能用 DDL 建，迁移脚本无法还原，所以启动时确保存在。
from shared.infrastructure.db import fts  # noqa: E402

FTS_ENABLED = fts.ensure_schema(engine)

_vector_store: SqliteVecStore | None = None


def get_vector_store() -> SqliteVecStore:
    """绑定 engine 的进程内单例。

    维度不再由全局配置决定：每个 KB 的 `dim` 决定访问哪张 `vec_{dim}` 表，
    因此 store 本身无状态，方法都显式接收 dim。
    """
    global _vector_store
    if _vector_store is None:
        _vector_store = SqliteVecStore(engine)
    return _vector_store


def ping_db() -> bool:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
