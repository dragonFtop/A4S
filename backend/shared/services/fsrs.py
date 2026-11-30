"""FSRS 错题调度（spec §4.6）。

对外只暴露三个东西：

- `schedule_new(now=None)`：新错题的初始调度，次日到期
- `review(state, rating, now=None)`：按 Again/Hard/Good/Easy 推进调度
- `RATINGS`：合法评分值

实现策略：装了 `py-fsrs` 且 `settings.fsrs_enabled=True` 时优先用它；
否则（未安装或显式关闭）用等价简化调度。两条路径返回同样的字段结构，
仓储层不需要知道自己跑在哪条路径上。

时间约定：返回值里的 datetime 都是 **naive UTC**，与 SQLite DateTime 列
读出来的值一致，避免 aware/naive 比较时抛 TypeError。纯函数，不碰数据库。
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from shared.config import settings

logger = logging.getLogger(__name__)

RATINGS = ("again", "hard", "good", "easy")

_ONE_DAY = timedelta(days=1)
_MAX_INTERVAL_DAYS = 365
_MIN_STABILITY = 0.5

try:  # pragma: no cover - 是否安装取决于运行环境
    import fsrs as _pyfsrs
except Exception:  # noqa: BLE001 - 导入失败等价于未安装
    _pyfsrs = None

PY_FSRS_AVAILABLE = _pyfsrs is not None

_STATE_NAMES = {
    "new": "new",
    "learning": "learning",
    "review": "review",
    "relearning": "relearning",
}


def _now_naive(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc).replace(tzinfo=None)
    if now.tzinfo is not None:
        return now.astimezone(timezone.utc).replace(tzinfo=None)
    return now


def _to_naive(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _to_aware_utc(value: datetime | None) -> datetime:
    if value is None:
        value = _now_naive(None)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _as_float(value, default: float | None) -> float | None:
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def schedule_new(now: datetime | None = None) -> dict:
    """新错题：state=new，次日到期，不携带稳定性/难度。"""
    due = _now_naive(now) + _ONE_DAY
    return {
        "state": "new",
        "stability": None,
        "difficulty": None,
        "due_at": due,
        "last_review_at": None,
        "reviews": 0,
        "lapses": 0,
    }


def _simplified_review(state: dict, rating: str, now: datetime) -> dict:
    stability = _as_float(state.get("stability"), None)
    difficulty = _as_float(state.get("difficulty"), None)
    reviews = int(state.get("reviews") or 0)
    lapses = int(state.get("lapses") or 0)

    base = stability if stability and stability > 0 else 1.0
    base_difficulty = difficulty if difficulty is not None else 5.0

    if rating == "again":
        new_stability = max(_MIN_STABILITY, base * 0.5)
        interval_days = 1
        new_state = "relearning"
        lapses += 1
        difficulty = base_difficulty + 0.8
    elif rating == "hard":
        new_stability = max(1.0, base * 1.2)
        interval_days = new_stability
        new_state = "review"
        difficulty = base_difficulty + 0.4
    elif rating == "good":
        new_stability = base * 2.0
        interval_days = new_stability
        new_state = "review"
        difficulty = base_difficulty - 0.2
    else:  # easy
        new_stability = base * 3.0
        interval_days = new_stability
        new_state = "review"
        difficulty = base_difficulty - 0.6

    interval_days = min(interval_days, _MAX_INTERVAL_DAYS)

    return {
        "state": new_state,
        "stability": round(new_stability, 6),
        "difficulty": round(min(10.0, max(1.0, difficulty)), 6),
        "due_at": now + timedelta(days=interval_days),
        "last_review_at": now,
        "reviews": reviews + 1,
        "lapses": lapses,
    }


def _pyfsrs_review(state: dict, rating: str, now: datetime) -> dict:
    from fsrs import Card, Rating, Scheduler  # type: ignore[import-not-found]

    stability = _as_float(state.get("stability"), None)
    difficulty = _as_float(state.get("difficulty"), None)
    reviews = int(state.get("reviews") or 0)

    kwargs: dict = {}
    if stability is not None:
        kwargs["stability"] = stability
    if difficulty is not None:
        kwargs["difficulty"] = difficulty
    due = _to_naive(state.get("due_at"))
    if due is not None:
        kwargs["due"] = _to_aware_utc(due)
    last_review = _to_naive(state.get("last_review_at"))
    if last_review is not None:
        kwargs["last_review"] = _to_aware_utc(last_review)

    try:
        card = Card(**kwargs)
    except TypeError:  # 不同 py-fsrs 版本构造参数可能不同
        card = Card()
        card.due = _to_aware_utc(due) if due else _to_aware_utc(now)
        if stability is not None:
            card.stability = stability
        if difficulty is not None:
            card.difficulty = difficulty
        if last_review is not None:
            card.last_review = _to_aware_utc(last_review)

    scheduler = Scheduler()
    rating_enum = getattr(Rating, rating.capitalize())
    try:
        result = scheduler.review_card(card, rating_enum, _to_aware_utc(now))
    except TypeError:  # 旧版 py-fsrs 的 review_card 只接收两个参数
        result = scheduler.review_card(card, rating_enum)
    new_card = result[0] if isinstance(result, tuple) else result

    state_attr = getattr(new_card, "state", "review")
    state_name = str(getattr(state_attr, "name", state_attr)).lower()
    return {
        "state": _STATE_NAMES.get(state_name, "review"),
        "stability": _as_float(getattr(new_card, "stability", None), stability),
        "difficulty": _as_float(getattr(new_card, "difficulty", None), difficulty),
        "due_at": _to_naive(getattr(new_card, "due", None)) or (now + _ONE_DAY),
        "last_review_at": now,
        "reviews": reviews + 1,
        "lapses": int(getattr(new_card, "lapses", 0) or 0),
    }


def review(state: dict, rating: str, now: datetime | None = None) -> dict:
    """推进一次调度。`state` 是上次返回的调度字段字典（可含 None）。"""
    rating = (rating or "").strip().lower()
    if rating not in RATINGS:
        raise ValueError(f"不支持的评分：{rating!r}，仅支持 {RATINGS}")

    moment = _now_naive(now)
    if settings.fsrs_enabled and PY_FSRS_AVAILABLE:
        try:
            return _pyfsrs_review(state or {}, rating, moment)
        except Exception as exc:  # noqa: BLE001 - 第三方调度异常时降级，不阻断错题本
            logger.warning("py-fsrs 调度失败，降级到简化调度：%s", exc)
    return _simplified_review(state or {}, rating, moment)


def state_from_fields(
    *,
    state: str | None,
    stability: float | None,
    difficulty: float | None,
    due_at: datetime | None,
    last_review_at: datetime | None,
    reviews: int,
    lapses: int,
) -> dict:
    """把仓储里的 fsrs_* 列拼成 `review()` 需要的 state 字典。"""
    return {
        "state": state or "new",
        "stability": stability,
        "difficulty": difficulty,
        "due_at": due_at,
        "last_review_at": last_review_at,
        "reviews": int(reviews or 0),
        "lapses": int(lapses or 0),
    }
