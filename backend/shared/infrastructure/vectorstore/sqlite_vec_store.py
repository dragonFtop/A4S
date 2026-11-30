"""sqlite-vec 向量存储（v1 按 KB 维度分表 + staging 原子切换）。

设计要点
--------
- **每个维度一张活跃表**：`vec_512 / vec_768 / vec_1024`。KB 的维度由探针向量
  实测写回，因此同一进程里可能同时存在不同维度的 KB，不能再用「一张表 + 全局维度」。
- **分区键是 `kb_id`**：向量查询每次都必须带 KB，kb_id 作为 partition key 让 KNN
  只扫本库数据，既保证隔离，也避免别的库把 Top-K 名额挤掉。
- **staging 表 `vec_stage_{dim}`**：索引重建时先把新向量写进 staging，全部成功后再
  用一个事务「删旧活跃行 + 搬 staging 行」完成原子切换；重建失败只需丢弃 staging，
  旧索引始终可查。
- vec0 0.1.9 只有一列能做 partition key，所以 staging 里的 `kb_id/build_id` 是普通
  元数据列，切换时用 SQL 过滤。
- chunk 正文与定位信息在关系库 `chunk` 表；本模块只存 `chunk_id + 向量 + kb_id`。
"""

from __future__ import annotations

import logging
import struct

from sqlalchemy import bindparam, text
from sqlalchemy.engine import Engine

logger = logging.getLogger(__name__)

# 允许的向量维度。与 knowledge_base.dim 的取值一致；其它维度直接拒绝，
# 避免悄悄建出一张没人会查的表。
ALLOWED_DIMS = (512, 768, 1024)
VEC_LOADER_ATTR = "_a4s_vec_loaded"


def attach_sqlite_vec(engine: Engine) -> bool:
    """给 SQLAlchemy engine 的每条新连接加载 sqlite-vec 扩展。

    返回 False 表示当前不是 SQLite 或扩展不可用——调用方应降级而非崩溃。
    """
    if engine.dialect.name != "sqlite":
        logger.info("非 SQLite 后端，跳过 sqlite-vec（未来走 pgvector）")
        return False
    try:
        import sqlite_vec  # noqa: F401
    except ImportError:
        logger.warning("未安装 sqlite-vec，向量检索不可用（pip install sqlite-vec）")
        return False

    from sqlalchemy import event

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn, _record):  # pragma: no cover - 由驱动触发
        try:
            dbapi_conn.enable_load_extension(True)
            sqlite_vec.load(dbapi_conn)
            dbapi_conn.enable_load_extension(False)
        except Exception as exc:
            logger.error("加载 sqlite-vec 失败：%s", exc)

    setattr(engine, VEC_LOADER_ATTR, True)
    return True


class VecDimensionMismatch(RuntimeError):
    """向量维度不合法或与已有索引不一致，必须重建索引。"""


def _validate_dim(dim: int) -> int:
    if dim not in ALLOWED_DIMS:
        raise VecDimensionMismatch(
            f"不支持的向量维度 {dim}，只允许 {', '.join(map(str, ALLOWED_DIMS))}"
        )
    return dim


def _serialize(vector: list[float]) -> bytes:
    import sqlite_vec

    return sqlite_vec.serialize_float32(vector)


def _deserialize(blob: bytes, dim: int) -> list[float]:
    if len(blob) != dim * 4:
        raise VecDimensionMismatch(
            f"向量字节长度 {len(blob)} 与维度 {dim} 不符，请重建索引"
        )
    return list(struct.unpack(f"<{dim}f", blob))


class SqliteVecStore:
    """向量库端口的具体实现。短事务、不持有业务状态。"""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    # ---------- 结构 ----------

    def table_name(self, dim: int) -> str:
        return f"vec_{_validate_dim(dim)}"

    def stage_table_name(self, dim: int) -> str:
        return f"vec_stage_{_validate_dim(dim)}"

    def _create_active_sql(self, dim: int) -> str:
        return f"""CREATE VIRTUAL TABLE IF NOT EXISTS {self.table_name(dim)} USING vec0(
            chunk_id TEXT PRIMARY KEY,
            embedding FLOAT[{dim}] distance_metric=cosine,
            kb_id TEXT partition key
        )"""

    def _create_stage_sql(self, dim: int) -> str:
        # 只有一列能当 partition key，这里留给向量本身；kb_id/build_id 是元数据列。
        return f"""CREATE VIRTUAL TABLE IF NOT EXISTS {self.stage_table_name(dim)} USING vec0(
            chunk_id TEXT PRIMARY KEY,
            embedding FLOAT[{dim}],
            kb_id TEXT,
            build_id TEXT
        )"""

    def ensure_dim_table(self, dim: int) -> None:
        """确保该维度的活跃表与 staging 表存在；已有表的维度必须一致。"""
        _validate_dim(dim)
        self._assert_existing_dim(self.table_name(dim), dim)
        self._assert_existing_dim(self.stage_table_name(dim), dim)
        with self.engine.begin() as conn:
            conn.execute(text(self._create_active_sql(dim)))
            conn.execute(text(self._create_stage_sql(dim)))

    def _assert_existing_dim(self, table: str, dim: int) -> None:
        schema = self._table_sql(table)
        if schema is None:
            return
        existing = self._parse_dim(schema)
        if existing is not None and existing != dim:
            raise VecDimensionMismatch(
                f"向量表 {table} 实际维度为 {existing}，期望 {dim}，请重建索引"
            )

    def _table_sql(self, table: str) -> str | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT sql FROM sqlite_master WHERE type='table' AND name = :n"),
                {"n": table},
            ).fetchone()
        if not row or not row[0]:
            return None
        return str(row[0])

    @staticmethod
    def _parse_dim(schema: str) -> int | None:
        import re

        match = re.search(r"FLOAT\[(\d+)\]", schema, re.IGNORECASE)
        return int(match.group(1)) if match else None

    def exists(self, dim: int) -> bool:
        """活跃向量表是否存在。"""
        return self._table_sql(self.table_name(dim)) is not None

    # ---------- 写入 ----------

    def upsert(self, dim: int, rows: list[tuple[str, list[float], str]]) -> None:
        """增量入库：rows = [(chunk_id, vector, kb_id)]。

        vec0 不支持 INSERT OR REPLACE，所以先按 chunk_id 删除再插入；
        两步放在同一事务里，避免出现「删了没插」的空窗。
        """
        if not rows:
            return
        _validate_dim(dim)
        self._check_vector_lengths(dim, rows)
        self.ensure_dim_table(dim)

        table = self.table_name(dim)
        delete_stmt = text(f"DELETE FROM {table} WHERE chunk_id IN :ids").bindparams(
            bindparam("ids", expanding=True)
        )
        with self.engine.begin() as conn:
            conn.execute(delete_stmt, {"ids": [row[0] for row in rows]})
            conn.exec_driver_sql(
                f"INSERT INTO {table}(chunk_id, embedding, kb_id) VALUES (?, ?, ?)",
                [(chunk_id, _serialize(vector), kb_id) for chunk_id, vector, kb_id in rows],
            )

    def stage(self, dim: int, build_id: str, rows: list[tuple[str, list[float], str]]) -> None:
        """把一批重建结果追加到 staging。

        同一个 build_id 允许分多次调用（分页/分批）；调用方在开始前用
        ``discard_build`` 清空旧的同 id 数据，避免重复。
        """
        _validate_dim(dim)
        if not build_id:
            raise ValueError("stage 必须带 build_id")
        self.ensure_dim_table(dim)
        if not rows:
            return
        self._check_vector_lengths(dim, rows)

        table = self.stage_table_name(dim)
        with self.engine.begin() as conn:
            conn.exec_driver_sql(
                f"INSERT INTO {table}(chunk_id, embedding, kb_id, build_id) "
                "VALUES (?, ?, ?, ?)",
                [
                    (chunk_id, _serialize(vector), kb_id, build_id)
                    for chunk_id, vector, kb_id in rows
                ],
            )

    def commit_build(self, dim: int, kb_id: str, build_id: str) -> int:
        """单事务完成索引切换：删该 KB 活跃行 → 搬 staging → 清 staging。"""
        _validate_dim(dim)
        if not kb_id or not build_id:
            raise ValueError("commit_build 需要 kb_id 与 build_id")
        self.ensure_dim_table(dim)

        table = self.table_name(dim)
        stage = self.stage_table_name(dim)
        with self.engine.begin() as conn:
            count = conn.execute(
                text(f"SELECT count(*) FROM {stage} WHERE build_id = :b AND kb_id = :k"),
                {"b": build_id, "k": kb_id},
            ).scalar()
            conn.execute(text(f"DELETE FROM {table} WHERE kb_id = :k"), {"k": kb_id})
            conn.execute(
                text(
                    f"INSERT INTO {table}(chunk_id, embedding, kb_id) "
                    f"SELECT chunk_id, embedding, kb_id FROM {stage} "
                    "WHERE build_id = :b AND kb_id = :k"
                ),
                {"b": build_id, "k": kb_id},
            )
            conn.execute(text(f"DELETE FROM {stage} WHERE build_id = :b"), {"b": build_id})
        return int(count or 0)

    def discard_build(self, dim: int, build_id: str) -> None:
        _validate_dim(dim)
        if not build_id:
            return
        if self._table_sql(self.stage_table_name(dim)) is None:
            return
        with self.engine.begin() as conn:
            conn.execute(
                text(f"DELETE FROM {self.stage_table_name(dim)} WHERE build_id = :b"),
                {"b": build_id},
            )

    def delete_chunks(self, dim: int, chunk_ids: list[str]) -> None:
        if not chunk_ids:
            return
        _validate_dim(dim)
        if not self.exists(dim):
            return
        stmt = text(f"DELETE FROM {self.table_name(dim)} WHERE chunk_id IN :ids").bindparams(
            bindparam("ids", expanding=True)
        )
        with self.engine.begin() as conn:
            conn.execute(stmt, {"ids": list(chunk_ids)})

    # ---------- 检索 / 读取 ----------

    def search(
        self,
        dim: int,
        vector: list[float],
        kb_id: str,
        k: int = 5,
    ) -> list[tuple[str, float]]:
        """返回 [(chunk_id, distance)]，按距离升序（越小越相似）。

        kb_id 必填：它同时是分区键和隔离边界，漏传应直接报错而不是返回全库。
        """
        _validate_dim(dim)
        if not kb_id:
            raise ValueError("向量检索必须带 kb_id：索引按知识库隔离")
        if len(vector) != dim:
            raise VecDimensionMismatch(
                f"查询向量维度 {len(vector)} 与索引维度 {dim} 不一致"
            )
        if not self.exists(dim):
            return []

        sql = (
            f"SELECT chunk_id, distance FROM {self.table_name(dim)} "
            "WHERE embedding MATCH :v AND k = :k AND kb_id = :kb "
            "ORDER BY distance"
        )
        with self.engine.connect() as conn:
            rows = conn.exec_driver_sql(
                sql,
                {"v": _serialize(vector), "k": max(int(k), 1), "kb": kb_id},
            ).fetchall()
        return [(row[0], float(row[1])) for row in rows]

    def read_vectors(self, dim: int, kb_id: str, limit: int = 2000) -> list[list[float]]:
        """读取某 KB 的活跃向量（阈值标定采样用）。"""
        _validate_dim(dim)
        if not self.exists(dim):
            return []
        with self.engine.connect() as conn:
            rows = conn.exec_driver_sql(
                f"SELECT embedding FROM {self.table_name(dim)} WHERE kb_id = ? LIMIT ?",
                (kb_id, max(int(limit), 0)),
            ).fetchall()
        return [_deserialize(row[0], dim) for row in rows]

    def count(self, dim: int, kb_id: str | None = None) -> int:
        _validate_dim(dim)
        if not self.exists(dim):
            return 0
        table = self.table_name(dim)
        sql = f"SELECT count(*) FROM {table}"
        params: dict = {}
        if kb_id is not None:
            sql += " WHERE kb_id = :kb"
            params["kb"] = kb_id
        with self.engine.connect() as conn:
            row = conn.execute(text(sql), params).fetchone()
        return int(row[0]) if row else 0

    @staticmethod
    def _check_vector_lengths(
        dim: int, rows: list[tuple[str, list[float], str]]
    ) -> None:
        for chunk_id, vector, _kb_id in rows:
            if len(vector) != dim:
                raise VecDimensionMismatch(
                    f"片段 {chunk_id} 的向量维度为 {len(vector)}，索引维度为 {dim}"
                )
