"""笔记仓储：kb 化的笔记与来源表，写库时同步维护 FTS 索引。

v1 的隔离单位是知识库：note.kb_id 决定归属，note_source 只记 chunk_id /
document_id / snippet，不再有主题、标签、空间、作者这些 v0.1 概念。
正文里的 [[chunk:xxx]] 与 note_source 双向一致由服务层保证，仓储只负责落库。
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from shared.domain.models.entities import (
    Note,
    NoteSource,
    NoteSourceType,
    NoteStatus,
    NoteTemplate,
)
from shared.infrastructure.db import fts
from shared.infrastructure.db.models import NoteORM, NoteSourceORM


def _now() -> datetime:
    # SQLite 存 naive UTC，全链路保持一致，避免时区二次偏移
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _to_note(row: NoteORM, sources: list[NoteSource]) -> Note:
    return Note(
        id=row.id,
        kb_id=row.kb_id,
        title=row.title,
        markdown=row.markdown,
        status=NoteStatus(row.status),
        source_type=NoteSourceType(row.source_type),
        template=NoteTemplate(row.template) if row.template else None,
        ai_model=row.ai_model,
        sources=sources,
        created_at=row.created_at,
        updated_at=row.updated_at,
        confirmed_at=row.confirmed_at,
    )


def _source_item(source: NoteSource | dict) -> dict:
    if isinstance(source, NoteSource):
        return {
            "chunk_id": source.chunk_id,
            "document_id": source.document_id,
            "snippet": source.snippet,
        }
    return {
        "chunk_id": source["chunk_id"],
        "document_id": source.get("document_id"),
        "snippet": source.get("snippet") or "",
    }


class SqlAlchemyNoteRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    # ---------- 来源 ----------

    def list_sources(self, note_id: str) -> list[NoteSource]:
        rows = self.db.execute(
            select(NoteSourceORM).where(NoteSourceORM.note_id == note_id)
        ).scalars()
        return [
            NoteSource(
                chunk_id=row.chunk_id,
                document_id=row.document_id,
                snippet=row.snippet,
            )
            for row in rows
        ]

    def _replace_sources(self, note_id: str, sources: list[NoteSource | dict]) -> None:
        self.db.execute(delete(NoteSourceORM).where(NoteSourceORM.note_id == note_id))
        seen: set[str] = set()
        for source in sources:
            item = _source_item(source)
            chunk_id = item["chunk_id"]
            if not chunk_id or chunk_id in seen:  # PK(note_id, chunk_id) 不允许重复
                continue
            seen.add(chunk_id)
            self.db.add(
                NoteSourceORM(
                    note_id=note_id,
                    chunk_id=chunk_id,
                    document_id=item["document_id"],
                    snippet=item["snippet"][:500],
                )
            )

    def upsert_sources(self, note_id: str, sources: list[NoteSource | dict]) -> None:
        """整体替换某条笔记的来源表（先清后写，与正文保持一致）。"""
        self._replace_sources(note_id, sources)
        self.db.commit()

    # ---------- FTS ----------

    def _sync_fts(self, note_id: str, title: str, markdown: str) -> None:
        from shared.infrastructure.db.session import FTS_ENABLED

        if not FTS_ENABLED:
            return
        fts.upsert(self.db.connection(), note_id, title, markdown)

    def _remove_fts(self, note_id: str) -> None:
        from shared.infrastructure.db.session import FTS_ENABLED

        if not FTS_ENABLED:
            return
        fts.remove(self.db.connection(), note_id)

    # ---------- 笔记 ----------

    def create_note(self, note: Note) -> Note:
        self.db.add(
            NoteORM(
                id=note.id,
                kb_id=note.kb_id,
                title=note.title,
                markdown=note.markdown,
                status=note.status.value,
                source_type=note.source_type.value,
                template=note.template.value if note.template else None,
                ai_model=note.ai_model,
                created_at=note.created_at,
                updated_at=note.updated_at,
                confirmed_at=note.confirmed_at,
            )
        )
        self.db.flush()
        self._replace_sources(note.id, note.sources)
        self._sync_fts(note.id, note.title, note.markdown)
        self.db.commit()
        return self.get_note(note.id) or note

    def get_note(self, note_id: str, kb_id: str | None = None) -> Note | None:
        row = self.db.get(NoteORM, note_id)
        if row is None or (kb_id and row.kb_id != kb_id):
            return None
        return _to_note(row, self.list_sources(note_id))

    def list_notes(
        self, kb_id: str | None = None, status: str | None = None, limit: int = 50
    ) -> list[Note]:
        stmt = select(NoteORM)
        if kb_id:
            stmt = stmt.where(NoteORM.kb_id == kb_id)
        if status:
            stmt = stmt.where(NoteORM.status == status)
        stmt = stmt.order_by(NoteORM.updated_at.desc()).limit(limit)
        rows = list(self.db.execute(stmt).scalars())
        sources = {row.id: self.list_sources(row.id) for row in rows}
        return [_to_note(row, sources.get(row.id, [])) for row in rows]

    def update_note(self, note: Note) -> None:
        row = self.db.get(NoteORM, note.id)
        if row is None or row.kb_id != note.kb_id:
            return
        row.title = note.title
        row.markdown = note.markdown
        row.status = note.status.value
        row.source_type = note.source_type.value
        row.template = note.template.value if note.template else None
        row.ai_model = note.ai_model
        row.updated_at = note.updated_at
        row.confirmed_at = note.confirmed_at
        self._replace_sources(note.id, note.sources)
        self._sync_fts(note.id, note.title, note.markdown)
        self.db.commit()

    def confirm_note(self, note_id: str, kb_id: str | None = None) -> Note | None:
        row = self.db.get(NoteORM, note_id)
        if row is None or (kb_id and row.kb_id != kb_id):
            return None
        now = _now()
        row.status = NoteStatus.CONFIRMED.value
        row.confirmed_at = now
        row.updated_at = now
        self._sync_fts(row.id, row.title, row.markdown)
        self.db.commit()
        return self.get_note(note_id)

    def delete_note(self, note_id: str, kb_id: str | None = None) -> bool:
        row = self.db.get(NoteORM, note_id)
        if row is None or (kb_id and row.kb_id != kb_id):
            return False
        # note_source 虽有 ON DELETE CASCADE，但显式删一层，不依赖 PRAGMA 是否开启
        self.db.execute(delete(NoteSourceORM).where(NoteSourceORM.note_id == note_id))
        self.db.delete(row)
        self._remove_fts(note_id)
        self.db.commit()
        return True
