"""练习的请求 / 响应模型（PRD_v2 §4.5 / §4.6 / §5）。

练习链路被拆成两段：

- 出题：`POST /practice/generate` 立即返回 job，前端轮询 `GET /practice/jobs/{id}`；
- 作答：先建会话（题目不含答案），逐题保存，最后提交统一判分。

回答「提交前不含答案」这条：`QuestionOut` 只有题干与选项，答案/解析只出现在
`QuestionResultOut`（提交结果）、`QuestionPreviewOut`（出题任务完成后预览）
和错题本快照里。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from shared.schemas.common import UtcDateTime

QuestionTypeStr = str
AnswerStatus = Literal["correct", "wrong", "unanswered", "pending"]
PracticeModeStr = Literal["kb", "manual", "recent", "wrong_review"]
SessionStatusStr = Literal["draft", "in_progress", "submitted"]


class KbBrief(BaseModel):
    """练习页 KB 选择器用：带资料与片段计数，避免再单独请求 KB 列表。"""

    id: str
    name: str
    document_count: int = 0
    chunk_count: int = 0


class PracticeStatsOut(BaseModel):
    questions: int = 0
    wrongs: int = 0
    # 「今日到期」= 到期时间 <= 现在（含逾期未复习）
    due: int = 0


class PracticeMetaOut(BaseModel):
    """题型与限制由服务端给出，前端不硬编码。"""

    types: list[str] = Field(default_factory=list)
    count: dict[str, int] = Field(default_factory=dict)
    kbs: list[KbBrief] = Field(default_factory=list)
    stats: PracticeStatsOut = Field(default_factory=PracticeStatsOut)


class GenerateIn(BaseModel):
    """组卷请求：KB 必填，资料与近期天数可叠加（取交集）。"""

    kb_id: str
    document_ids: list[str] = Field(default_factory=list)
    recent_days: int | None = Field(default=None, ge=1, le=365)
    count: int = Field(default=10, ge=1, le=30)
    types: list[str] = Field(default_factory=list)


class GenerateOut(BaseModel):
    job_id: str
    state: str


class QuestionPreviewOut(BaseModel):
    """出题完成后的预览：带答案与解析，方便确认后再组卷。"""

    id: str
    kb_id: str
    type: QuestionTypeStr
    stem: str
    options: list[str] = Field(default_factory=list)
    source_chunk_ids: list[str] = Field(default_factory=list)
    answer: str = ""
    explanation: str = ""


class JobOut(GenerateOut):
    """出题任务快照。`state=done` 时附带题目预览。"""

    total: int = 0
    done: int = 0
    message: str = ""
    question_ids: list[str] = Field(default_factory=list)
    questions: list[QuestionPreviewOut] = Field(default_factory=list)
    started_at: UtcDateTime | None = None
    finished_at: UtcDateTime | None = None


class QuestionOut(BaseModel):
    """作答前的题目：不含 answer / explanation。"""

    id: str
    kb_id: str
    type: QuestionTypeStr
    stem: str
    options: list[str] = Field(default_factory=list)
    source_chunk_ids: list[str] = Field(default_factory=list)


class QuestionResultOut(QuestionOut):
    answer: str = ""
    explanation: str = ""
    user_answer: str = ""
    status: AnswerStatus
    is_correct: bool | None = None


class AnswerIn(BaseModel):
    question_id: str
    user_answer: str = ""
    # 简答题自评：correct 算对；partial 记为错但不进错题本；wrong 进错题本
    self_grade: Literal["correct", "partial", "wrong"] | None = None


class AnswerOut(BaseModel):
    question_id: str
    user_answer: str = ""
    is_correct: bool | None = None
    self_grade: Literal["correct", "partial", "wrong"] | None = None
    status: AnswerStatus


class SessionCreateIn(BaseModel):
    kb_id: str
    mode: PracticeModeStr = "kb"
    question_ids: list[str] = Field(default_factory=list)


class SessionOut(BaseModel):
    id: str
    kb_id: str
    mode: PracticeModeStr
    status: SessionStatusStr
    score: float = 0.0
    started_at: UtcDateTime
    finished_at: UtcDateTime | None = None
    questions: list[QuestionOut] = Field(default_factory=list)
    answers: list[AnswerOut] = Field(default_factory=list)


class SessionBriefOut(BaseModel):
    """会话列表行：不带题目正文。"""

    id: str
    kb_id: str
    mode: PracticeModeStr
    status: SessionStatusStr
    score: float = 0.0
    started_at: UtcDateTime
    finished_at: UtcDateTime | None = None
    question_count: int = 0


class SubmitIn(BaseModel):
    """整卷提交：前端可只发未自动保存的作答，服务端与已保存记录合并。"""

    answers: list[AnswerIn] = Field(default_factory=list)


class SubmitOut(BaseModel):
    session_id: str
    score: float = 0.0
    correct: int = 0
    wrong: int = 0
    unanswered: int = 0
    pending: int = 0
    results: list[QuestionResultOut] = Field(default_factory=list)


class WrongAnswerOut(BaseModel):
    """错题快照：原题被删也能读、可重练。"""

    id: str
    kb_id: str
    question_id: str | None = None
    stem: str = ""
    options: list[str] = Field(default_factory=list)
    answer: str = ""
    explanation: str = ""
    source_chunk_ids: list[str] = Field(default_factory=list)
    user_answer: str = ""
    wrong_count: int = 0
    last_wrong_at: UtcDateTime | None = None
    first_wrong_at: UtcDateTime | None = None
    manual_mastered: bool = False
    fsrs_due_at: UtcDateTime | None = None
    fsrs_state: str = "new"


class DueOut(BaseModel):
    items: list[WrongAnswerOut] = Field(default_factory=list)
    # 该 KB 到期总数（items 受 limit 截断，计数不受影响）
    today_count: int = 0


class RetryIn(BaseModel):
    wrong_answer_ids: list[str] = Field(min_length=1, max_length=20)
