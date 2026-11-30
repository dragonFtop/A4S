"""回顾报告生成与推送编排（PRD_v2 §4.7）。

生成分三步，任何一步失败都不让报告整体失败：

1. **算**：`review_repo.collect_metrics` 出窗口指标快照（按 kb_id 过滤）；
2. **写**：LLM 已配置时，把指标与知识库名交给 `review_prompts` 生成中文
   「本周学习回顾」；未配置或调用失败时，用确定性模板写同等结构的报告；
3. **存**：写入 `review_report`，初始 `push_status="pending"`。

推送与生成分离：`push_report` 只负责发信并回写状态。没配 SMTP 时返回
`{ok: False, ...}` 并把状态置为 `skipped`，而不是抛异常——报告本身必须保住。
"""

from __future__ import annotations

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from sqlalchemy.orm import Session

import shared.services.review_prompts as review_prompts
from shared.config import settings
from shared.infrastructure.db.models import KnowledgeBaseORM, ReviewReportORM
from shared.repositories import review_repo

logger = logging.getLogger(__name__)


class ReviewError(Exception):
    """报告生成的业务错误（窗口不合法等）。"""


class ReviewNotFound(ReviewError):
    def __init__(self, report_id: str) -> None:
        super().__init__(f"报告不存在：{report_id}")
        self.report_id = report_id


def _kb_name(db: Session, kb_id: str | None) -> str:
    if not kb_id:
        return "全部知识库"
    kb = db.get(KnowledgeBaseORM, kb_id)
    return kb.name if kb is not None else "已删除知识库"


def _call_llm(messages: list[dict]) -> str:
    """同步调用异步 LLM。

    `build_report` 本身是同步函数（API 走线程池、调度器在独立线程），
    正常情况下没有运行中的事件循环，直接用 `asyncio.run` 即可；
    若未来被异步上下文调用，则在临时线程里跑，避免 RuntimeError。
    """
    from shared.infrastructure.llm.openai_compat import build_llm

    def _run() -> str:
        return asyncio.run(build_llm().chat(messages))

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return _run()

    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(_run).result()


def _build_markdown(
    db: Session,
    *,
    kb_id: str | None,
    metrics: dict,
    window_days: int,
    period_start: datetime,
    period_end: datetime,
) -> str:
    kb_name = _kb_name(db, kb_id)

    if settings.llm_configured:
        try:
            messages = review_prompts.build_messages(
                metrics,
                kb_name=kb_name,
                window_days=window_days,
                period_start=period_start,
                period_end=period_end,
            )
            text = (_call_llm(messages) or "").strip()
            if text:
                return text if text.startswith("#") else f"# 本周学习回顾\n\n{text}"
            logger.warning("回顾报告模型输出为空，降级为规则模板")
        except Exception as exc:  # noqa: BLE001  模型侧任何异常都降级，不阻断报告
            logger.warning("回顾报告模型生成失败，降级为规则模板：%s", exc)

    return review_prompts.fallback_markdown(
        metrics,
        kb_name=kb_name,
        window_days=window_days,
        period_start=period_start,
        period_end=period_end,
    )


def build_report(
    db: Session,
    *,
    kb_id: str | None,
    window_days: int = 7,
    trigger: str = "manual",
) -> ReviewReportORM:
    """生成并保存一份回顾报告。

    `trigger` 记录来源（manual / schedule），列表里据此区分手动与定时报告。
    """
    if int(window_days) < 1:
        raise ReviewError("统计窗口至少为 1 天")

    period_start, period_end, metrics = review_repo.collect_metrics(
        db, kb_id=kb_id, window_days=window_days
    )
    markdown = _build_markdown(
        db,
        kb_id=kb_id,
        metrics=metrics,
        window_days=window_days,
        period_start=period_start,
        period_end=period_end,
    )
    return review_repo.create_report(
        db,
        kb_id=kb_id,
        window_days=window_days,
        period_start=period_start,
        period_end=period_end,
        markdown=markdown,
        metrics=metrics,
        trigger=trigger,
        push_status="pending",
    )


def push_report(db: Session, report: ReviewReportORM) -> dict:
    """把报告发到配置的邮箱；未配置 SMTP 不算异常。

    返回 `{ok, status, message, report_id}`，同时把结果写回 `push_status`。
    """
    if not settings.smtp_configured:
        detail = "尚未配置 SMTP（服务器 / 账号 / 授权码 / 收件人）"
        review_repo.update_push_status(db, report.id, "skipped", detail)
        return {
            "ok": False,
            "status": "skipped",
            "message": detail,
            "report_id": report.id,
        }

    try:
        from shared.infrastructure.mail.smtp_notifier import build_notifier

        result = build_notifier().send_report(report)
        ok = bool(result.ok)
        detail = result.detail
    except Exception as exc:  # noqa: BLE001  发信侧异常同样落库，不向上抛
        logger.warning("回顾报告推送失败：%s", exc)
        ok = False
        detail = f"推送失败：{exc}"

    status = "sent" if ok else "failed"
    review_repo.update_push_status(db, report.id, status, detail)
    if not ok:
        logger.warning("回顾报告推送失败：%s", detail)
    return {
        "ok": ok,
        "status": status,
        "message": detail,
        "report_id": report.id,
    }
