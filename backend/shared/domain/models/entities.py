"""业务对象（纯 Python，不依赖 SQLAlchemy / FastAPI）。

为什么表结构和这里要分两份定义
--------------------------------
`infrastructure/db/models.py` 的 ORM 类只管「怎么存」，这里的 dataclass 管
「代码里怎么用」。两者字段相近但不是同一批东西：

- `WrongAnswer` 里的 `snapshot_*` 是题目快照，**不对应任何表**：它被序列化进
  wrong_answer 行的快照列。资料被删、题目不存在，历史错题依然可读、可重练。
- 服务层拿 dataclass 干活，不碰 ORM 对象。ORM 对象绑定在数据库会话上，
  会话一关就取不到属性（detached），跨函数传递会突然报错。

所以这一层不是「为了分层而分层」：它同时承担了 API 出参、服务层数据结构、
JSON 快照三种用途。字段都以业务语义命名，读代码时不必先想数据库。

v1 的隔离单位是知识库（kb_id）：不再有 space / topic / user 概念。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum


def _now() -> datetime:
    return datetime.now(timezone.utc)


class KBStatus(str, Enum):
    """知识库索引状态。rebuilding 期间仍可用旧索引检索。"""

    READY = "ready"
    REBUILDING = "rebuilding"


class DocumentStatus(str, Enum):
    """资料解析状态。"""

    PARSING = "parsing"
    READY = "ready"
    FAILED = "failed"


class DocKind(str, Enum):
    """资料类型：original 参与出题与去重，ai_notes 是衍生笔记。"""

    ORIGINAL = "original"
    AI_NOTES = "ai_notes"


class NoteStatus(str, Enum):
    """笔记状态"""

    DRAFT = "draft"
    CONFIRMED = "confirmed"


class NoteSourceType(str, Enum):
    """笔记来源类型"""

    MANUAL = "manual"
    DOCUMENT = "document"
    CHAT = "chat"
    WRONG_ANSWER = "wrong_answer"
    # AI 起草：粘贴文本 / 上传资料
    PASTE = "paste"
    UPLOAD = "upload"


class NoteTemplate(str, Enum):
    """笔记模板类型"""

    OUTLINE = "outline"  # 章节摘要
    CONCEPT = "concept"  # 概念卡
    CODE = "code"  # 代码笔记
    FORMULA = "formula"  # 公式清单


class QuestionType(str, Enum):
    """题目类型：单选 / 多选 / 判断 / 简答。"""

    SINGLE = "single"
    MULTIPLE = "multiple"
    JUDGE = "judge"
    SHORT = "short"


class PracticeMode(str, Enum):
    """组卷范围：按 KB / 手动文档 / 近 N 天 / 错题重练。"""

    KB = "kb"
    MANUAL = "manual"
    RECENT = "recent"
    WRONG_REVIEW = "wrong_review"


class PracticeStatus(str, Enum):
    """练习状态"""

    DRAFT = "draft"
    IN_PROGRESS = "in_progress"
    SUBMITTED = "submitted"


@dataclass(slots=True)
class KnowledgeBase:
    """知识库：索引隔离单位。

    embedding_* / dim / metric 描述的是这座 KB 实测的事实；
    threshold 是该 KB 标定出来的相似度下限。
    """

    id: str
    name: str
    description: str = ""
    embedding_provider: str = "local"
    embedding_model: str = ""
    dim: int = 768
    metric: str = "cosine"
    normalized: bool = True
    threshold: float = 0.42
    threshold_meta: dict = field(default_factory=dict)
    status: KBStatus = KBStatus.READY
    index_build_id: str = ""
    index_table: str = ""
    created_at: datetime = field(default_factory=_now)
    archived_at: datetime | None = None

    @property
    def is_archived(self) -> bool:
        return self.archived_at is not None


@dataclass(slots=True)
class Document:
    """资料元信息。内容分块存储在 Chunk 里，按 document_id 关联。"""

    id: str
    kb_id: str
    source_name: str
    source_type: str = "pdf"
    doc_kind: DocKind = DocKind.ORIGINAL
    derived_from_document_id: str | None = None
    generation_meta: dict = field(default_factory=dict)
    content_hash: str = ""
    char_count: int = 0
    page_count: int = 0
    size: int = 0
    storage_path: str | None = None
    status: DocumentStatus = DocumentStatus.PARSING
    chunk_count: int = 0
    error: str | None = None
    created_at: datetime = field(default_factory=_now)
    ready_at: datetime | None = None


@dataclass(slots=True)
class Chunk:
    """资料内容分块。嵌入文本 = heading_path + "\\n" + content，不回写 content。"""

    id: str
    document_id: str
    kb_id: str
    index: int
    content: str
    page: int | None = None
    char_start: int = 0
    char_end: int = 0
    heading_path: str = ""
    is_table: bool = False
    is_code: bool = False


@dataclass(slots=True)
class Question:
    """题目实体。题干、答案、解析、选项都存这里，方便错题本和练习卷快照。"""

    id: str
    kb_id: str
    type: QuestionType
    stem: str
    answer: str = ""
    explanation: str = ""
    options: list[str] = field(default_factory=list)
    source_chunk_ids: list[str] = field(default_factory=list)
    explanation_check: dict = field(default_factory=dict)
    duplicate_of: str | None = None
    generated_by: str = "llm"
    created_at: datetime = field(default_factory=_now)


@dataclass(slots=True)
class PracticeSession:
    """练习卷实体。题目在 question 表，逐题作答在 practice_answer 表。"""

    id: str
    kb_id: str
    mode: PracticeMode = PracticeMode.KB
    status: PracticeStatus = PracticeStatus.DRAFT
    score: float = 0.0
    # 组卷参数快照（范围/题型配比/难度/告警），列表页与续答靠它还原现场
    meta: dict = field(default_factory=dict)
    started_at: datetime = field(default_factory=_now)
    finished_at: datetime | None = None


@dataclass(slots=True)
class PracticeAnswer:
    """练习卷里每道题的作答记录。题目被删后 question_id 为 None，记录仍保留。"""

    id: str
    session_id: str
    question_id: str | None
    user_answer: str = ""
    is_correct: bool = False
    self_grade: str | None = None
    answered_at: datetime = field(default_factory=_now)


@dataclass(slots=True)
class WrongAnswer:
    """错题条目：一题一条（question_id 部分唯一），重复答错只累加次数。

    题目整份快照留在 snapshot_* 里——资料被删、题库不存在，历史错题仍然可读可重练。
    """

    id: str
    kb_id: str
    question_id: str | None = None
    snapshot_stem: str = ""
    snapshot_options: list[str] = field(default_factory=list)
    snapshot_answer: str = ""
    snapshot_explanation: str = ""
    snapshot_source_chunk_ids: list[str] = field(default_factory=list)
    # 最近一次答错时写下的答案：错题本要能并排对比「你选的」和「正确答案」
    snapshot_user_answer: str = ""
    snapshot_last_wrong_at: datetime | None = None
    wrong_count: int = 1
    first_wrong_at: datetime = field(default_factory=_now)
    last_wrong_at: datetime = field(default_factory=_now)
    manual_mastered: bool = False
    mastered_at: datetime | None = None
    # FSRS 调度字段
    fsrs_state: str = "new"
    fsrs_stability: float | None = None
    fsrs_difficulty: float | None = None
    fsrs_due_at: datetime | None = None
    fsrs_last_review_at: datetime | None = None
    fsrs_reviews: int = 0
    fsrs_lapses: int = 0


@dataclass(slots=True)
class NoteSource:
    """笔记来源。记录笔记段落的来源片段与摘要。"""

    chunk_id: str
    document_id: str | None = None
    snippet: str = ""


@dataclass(slots=True)
class Note:
    """电子笔记。AI 起草的是 draft，人工确认后才 confirmed。"""

    id: str
    kb_id: str
    title: str = ""
    markdown: str = ""
    status: NoteStatus = NoteStatus.DRAFT
    source_type: NoteSourceType = NoteSourceType.MANUAL
    template: NoteTemplate | None = None
    ai_model: str | None = None
    sources: list[NoteSource] = field(default_factory=list)
    created_at: datetime = field(default_factory=_now)
    updated_at: datetime = field(default_factory=_now)
    confirmed_at: datetime | None = None

    @property
    def ai_written_count(self) -> int:
        """正文中标记为 AI 补写的段落数，用于前端提示条。"""
        return self.markdown.count("<!--ai-->")


@dataclass(slots=True)
class StudyPlan:
    """一次规划会话的产物：一份学习计划 + 单 Agent 的生成过程快照。

    `markdown` 是给人看的，`meta` 是给审计看的——里面按顺序记着每一步调了哪个工具、
    入参是什么、返回摘要是什么。计划里的每个数字都要能在 `meta["steps"]` 里找到出处，
    这是「不许自己算数」这条边界的落地方式。
    """

    id: str
    markdown: str
    kb_id: str | None = None
    goal: str = ""
    meta: dict = field(default_factory=dict)
    created_at: datetime = field(default_factory=_now)


@dataclass(slots=True)
class ReviewReport:
    """定时回顾报告。按周/月/季度生成，按 kb_id 聚合错题和笔记。"""

    id: str
    kb_id: str | None = None
    window_days: int = 7
    period_start: datetime = field(default_factory=_now)
    period_end: datetime = field(default_factory=_now)
    markdown: str = ""
    metrics: dict = field(default_factory=dict)
    trigger: str = "manual"
    push_status: str = "pending"
    push_detail: str = ""
    created_at: datetime = field(default_factory=_now)
