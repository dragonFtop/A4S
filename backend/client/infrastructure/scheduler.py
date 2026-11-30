"""定时回顾的调度器（PRD_v2 §4.7 / §3.1）。

选型：APScheduler 的 **BackgroundScheduler**（独立线程）。回顾任务本质是
「调一次模型 + 发一封邮件」的同步等待，放在事件循环里会卡住同一时刻的请求。

调度配置全部来自 `settings`：
- `scheduler_enabled`
- `scheduler_cron_day_of_week`（mon…sun）
- `scheduler_cron_hour`
- `scheduler_cron_minute`

每周任务对**每座未归档的知识库**各生成一份 7 天回顾，并尝试推送：
- 单库失败只记入 `failed`，不中断其他库；
- SMTP 未配置时报告仍会生成，推送状态记为 `skipped`，不算失败；
- 关机期间错过的周期不补发（单机应用，补发没有价值且会让人误以为时间错乱）。
"""

from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select

from shared.config import settings

logger = logging.getLogger(__name__)

JOB_ID = "weekly_review"
WEEKDAY_CODES = {"mon", "tue", "wed", "thu", "fri", "sat", "sun"}
WINDOW_DAYS = 7

_scheduler: BackgroundScheduler | None = None


def _trigger() -> CronTrigger:
    day = settings.scheduler_cron_day_of_week
    if day not in WEEKDAY_CODES:
        day = "mon"
    return CronTrigger(
        day_of_week=day,
        hour=max(0, min(23, int(settings.scheduler_cron_hour))),
        minute=max(0, min(59, int(settings.scheduler_cron_minute))),
    )


def _run_job() -> dict:
    """生成并推送每座未归档 KB 的 7 天回顾。

    返回 `{reports, pushed, failed}`：`reports` 是成功生成的份数，
    `pushed` 是发送成功的份数，`failed` 里每项带 `kb_id / stage / error`。
    """
    from shared.infrastructure.db.models import KnowledgeBaseORM
    from shared.infrastructure.db.session import SessionLocal
    import client.services.review_service as review_service

    stats: dict = {"reports": 0, "pushed": 0, "failed": []}
    db = SessionLocal()
    try:
        kb_ids = [
            row[0]
            for row in db.execute(
                select(KnowledgeBaseORM.id).where(KnowledgeBaseORM.archived_at.is_(None))
            ).all()
        ]
        if not kb_ids:
            logger.info("还没有未归档的知识库，跳过定时回顾")
            return stats

        for kb_id in kb_ids:
            try:
                report = review_service.build_report(
                    db, kb_id=kb_id, window_days=WINDOW_DAYS, trigger="schedule"
                )
            except Exception as exc:  # noqa: BLE001  单库失败不中断整轮
                logger.exception("知识库 %s 的定时回顾生成失败：%s", kb_id, exc)
                stats["failed"].append(
                    {"kb_id": kb_id, "stage": "build", "error": str(exc)[:200]}
                )
                continue

            stats["reports"] += 1
            try:
                result = review_service.push_report(db, report)
            except Exception as exc:  # noqa: BLE001  推送失败不影响已生成的报告
                logger.exception("知识库 %s 的定时回顾推送失败：%s", kb_id, exc)
                stats["failed"].append(
                    {
                        "kb_id": kb_id,
                        "report_id": report.id,
                        "stage": "push",
                        "error": str(exc)[:200],
                    }
                )
                continue

            if result.get("ok"):
                stats["pushed"] += 1
            elif result.get("status") == "failed":
                stats["failed"].append(
                    {
                        "kb_id": kb_id,
                        "report_id": report.id,
                        "stage": "push",
                        "error": result.get("message", ""),
                    }
                )
    except Exception as exc:  # noqa: BLE001
        logger.exception("定时回顾执行失败：%s", exc)
    finally:
        db.close()
    return stats


def start() -> None:
    """应用启动时调用：按配置装载，未开启就什么都不做。"""
    global _scheduler
    if _scheduler is not None:
        return
    _scheduler = BackgroundScheduler(timezone="Asia/Shanghai", daemon=True)
    _scheduler.start()
    _sync_job()


def _sync_job() -> None:
    """让调度状态与当前配置一致（开启则注册/更新，关闭则移除）。"""
    if _scheduler is None:
        return
    existing = _scheduler.get_job(JOB_ID)
    if not settings.scheduler_enabled:
        if existing is not None:
            _scheduler.remove_job(JOB_ID)
            logger.info("定时回顾已关闭")
        return

    trigger = _trigger()
    if existing is None:
        _scheduler.add_job(
            _run_job,
            trigger=trigger,
            id=JOB_ID,
            replace_existing=True,
            max_instances=1,
            coalesce=True,  # 睡眠唤醒后错过多次只跑一次，不连续补发
            misfire_grace_time=600,
        )
    else:
        _scheduler.reschedule_job(JOB_ID, trigger=trigger)
    logger.info("定时回顾已装载：%s", trigger)


def reload() -> dict:
    """配置变更后调用（保存设置时）。返回最新状态供接口回显。"""
    _sync_job()
    return state()


def state() -> dict:
    next_run = None
    if _scheduler is not None and settings.scheduler_enabled:
        job = _scheduler.get_job(JOB_ID)
        if job is not None and job.next_run_time is not None:
            next_run = job.next_run_time.isoformat()
    return {
        "enabled": bool(settings.scheduler_enabled),
        "job_registered": bool(_scheduler is not None and _scheduler.get_job(JOB_ID) is not None),
        "next_run": next_run,
        "cron": {
            "day_of_week": settings.scheduler_cron_day_of_week,
            "hour": settings.scheduler_cron_hour,
            "minute": settings.scheduler_cron_minute,
        },
        "window_days": WINDOW_DAYS,
        "note": "每周为每座未归档知识库生成一份回顾并尝试推送；关机期间不会补发",
    }


def run_now() -> dict:
    """立即执行一次（前端「立刻跑一次」用）。同步执行，便于直接返回结果。"""
    stats = _run_job()
    message = f"已生成 {stats['reports']} 份回顾，推送成功 {stats['pushed']} 份"
    if stats["failed"]:
        message += f"，{len(stats['failed'])} 项失败"
    return {"ok": True, "message": message, **stats}


def shutdown() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None
