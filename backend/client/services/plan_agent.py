"""学习计划助理（单 Agent）：规划 → 取数 → 成文。

一次请求只走一个循环，没有协调员、没有多角色交接：

1. **规划**：模型从只读工具清单里选 1~4 个，返回 `{"tools": [...]}`；
2. **取数**：按顺序执行工具，逐个把结果下发给前端（作为计划的依据）；
3. **成文**：把工具事实交给模型流式写 Markdown，落库后返回 `plan_id`。

事件契约（SSE）
---------------
- `step`：`{name, status, detail?}`，name 为 `planning` / `tool:<name>` / `writing`，
  status 为 `start` / `done`；
- `tool`：`{name, result}`，取数完成后下发，前端可展示依据；
- `delta`：`{text}`，成文阶段的流式增量；
- `done`：`{plan_id}`；
- `error`：`{detail}`，配置、模型或空正文错误。

工具失败不中断流程：错误写进该工具的 `result`，继续下一个工具，正文仍可基于
其余事实产出。写库只发生在最后一步，产物是 `study_plan` 的一行。
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator

from sqlalchemy.orm import Session

from shared.config import settings
from shared.infrastructure.db.models import KnowledgeBaseORM
from shared.infrastructure.db.session import SessionLocal
from shared.infrastructure.llm.openai_compat import build_llm
import client.services.plan_prompts as plan_prompts
import client.services.plan_tools as plan_tools
from shared.repositories import plans as plan_repo

logger = logging.getLogger(__name__)


def _event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _step(name: str, status: str, detail: str = "") -> str:
    data: dict = {"name": name, "status": status}
    if detail:
        data["detail"] = detail
    return _event("step", data)


def _horizon(value) -> int:
    try:
        days = int(value)
    except (TypeError, ValueError):
        days = 14
    return max(1, min(days, 90))


def _explain(message: str) -> str:
    lowered = message.lower()
    if "401" in message or "unauthorized" in lowered or "api key" in lowered:
        return "模型鉴权失败（401）：请检查设置页的 API Key"
    if "timeout" in lowered or "timed out" in lowered:
        return "模型响应超时：请稍后重试"
    if "429" in message:
        return "模型额度不足或请求过快（429）：请稍后重试"
    return message[:400] or "未知错误"


async def stream_plan(
    db: Session | None, payload: dict
) -> AsyncIterator[str]:
    """单 Agent 规划主循环。

    `db` 为空时自建独立 `SessionLocal`，并在 `finally` 关闭（HTTP 接口走这条）；
    传入会话时由调用方负责生命周期，这里不关闭。
    """
    session = db if db is not None else SessionLocal()
    owns_session = db is None
    try:
        if not settings.llm_configured:
            yield _event(
                "error", {"detail": "尚未配置大模型 API Key，请先在设置页填写"}
            )
            return

        goal = str(payload.get("goal") or "").strip()
        horizon_days = _horizon(payload.get("horizon_days"))
        kb_id = payload.get("kb_id") or None
        kb = session.get(KnowledgeBaseORM, kb_id) if kb_id else None
        if kb is not None:
            kb_name = kb.name
        else:
            kb_name = "全部知识库" if not kb_id else "所选知识库"

        llm = build_llm()

        # ---- 1. 规划：只决定取哪些数据 ----
        yield _step("planning", "start")
        try:
            raw = await llm.chat(
                plan_prompts.build_planning_messages(
                    goal, kb_name, list(plan_tools.TOOLS)
                ),
                temperature=0.2,
            )
        except Exception as exc:  # noqa: BLE001 - 供应商报错要原样转给人
            logger.exception("计划规划失败")
            yield _event("error", {"detail": _explain(str(exc) or exc.__class__.__name__)})
            return

        tool_names = plan_prompts.parse_plan_tools(raw)[: plan_prompts.MAX_TOOLS]
        yield _step("planning", "done", "、".join(tool_names))

        # ---- 2. 取数：顺序执行，单个失败不中断 ----
        tool_results: dict[str, dict] = {}
        for name in tool_names:
            yield _step(f"tool:{name}", "start")
            try:
                result = plan_tools.run_tool(session, name, kb_id)
                detail = "已取数"
            except Exception as exc:  # noqa: BLE001 - 工具异常要记录但不中断
                logger.exception("计划工具执行失败：%s", name)
                result = {"error": str(exc)[:200] or exc.__class__.__name__}
                detail = f"取数失败：{result['error']}"
            tool_results[name] = result
            yield _event("tool", {"name": name, "result": result})
            yield _step(f"tool:{name}", "done", detail)

        # ---- 3. 成文：流式输出并落库 ----
        yield _step("writing", "start")
        parts: list[str] = []
        try:
            async for delta in llm.stream(
                plan_prompts.build_writing_messages(
                    goal, kb_name, tool_results, horizon_days
                ),
                temperature=0.4,
            ):
                if not delta:
                    continue
                parts.append(delta)
                yield _event("delta", {"text": delta})
        except Exception as exc:  # noqa: BLE001
            logger.exception("计划成文失败")
            yield _event("error", {"detail": _explain(str(exc) or exc.__class__.__name__)})
            return

        markdown = "".join(parts).strip()
        if not markdown:
            yield _event("error", {"detail": "模型没有返回计划正文，请重试"})
            return

        plan = plan_repo.create_plan(
            session,
            kb_id=kb_id,
            goal=goal,
            markdown=markdown,
            meta={
                "tools": tool_names,
                "horizon_days": horizon_days,
                "kb_name": kb_name,
            },
        )
        yield _step("writing", "done", f"{len(markdown)} 字")
        yield _event("done", {"plan_id": plan.id})
    finally:
        if owns_session:
            session.close()
