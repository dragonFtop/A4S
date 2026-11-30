"""设置接口：LLM / SMTP / 定时回顾 / 默认嵌入（PRD_v2 §5、§6）。

职责边界
--------
- 只做「配置的读写与连接体检」，不承载业务逻辑；
- 写盘交给 infrastructure.config_store，保证 .env 仍是唯一配置源；
- 全局索引维度重建已删除：维度属于每个 KB，由 `/kbs/{id}/rebuild` 负责。
"""

from __future__ import annotations

import smtplib
from typing import Any

from fastapi import APIRouter, HTTPException

from shared.config import settings
from shared.infrastructure.config_store import ConfigWriteError, save_settings
from shared.infrastructure.llm.openai_compat import OpenAICompatibleLLM
from shared.schemas.settings import (
    EmbeddingDefaultsOut,
    LlmSettingsOut,
    SchedulerSettingsOut,
    SettingsIn,
    SettingsOut,
    SmtpSettingsOut,
)

router = APIRouter(prefix="/settings", tags=["settings"])

# 接口字段 -> 扁平配置键。嵌套入参按组拍平后再交给 config_store。
_GROUP_MAPS: dict[str, dict[str, str]] = {
    "llm": {
        "provider": "llm_provider",
        "base_url": "llm_base_url",
        "model": "llm_model",
        "temperature": "llm_temperature",
        "timeout": "llm_timeout",
        "api_key": "llm_api_key",
    },
    "smtp": {
        "host": "smtp_host",
        "port": "smtp_port",
        "use_ssl": "smtp_use_ssl",
        "user": "smtp_user",
        "password": "smtp_password",
        "from_addr": "smtp_from",
        "to": "smtp_to",
    },
    "scheduler": {
        "enabled": "scheduler_enabled",
        "day_of_week": "scheduler_cron_day_of_week",
        "hour": "scheduler_cron_hour",
        "minute": "scheduler_cron_minute",
    },
    "embedding_defaults": {
        "provider": "embedding_provider",
        "model": "embedding_model",
        "dimension": "embedding_dimension",
        "base_url": "embedding_base_url",
        "api_key": "embedding_api_key",
    },
}

_SECRET_KEYS: frozenset[str] = frozenset(
    {"llm_api_key", "smtp_password", "embedding_api_key"}
)


def _snapshot() -> SettingsOut:
    """当前生效配置的对外视图：密钥只回「是否已配置」。"""
    return SettingsOut(
        llm=LlmSettingsOut(
            provider=settings.llm_provider,
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            temperature=settings.llm_temperature,
            timeout=settings.llm_timeout,
            api_key_set=bool(settings.llm_api_key),
        ),
        smtp=SmtpSettingsOut(
            host=settings.smtp_host,
            port=settings.smtp_port,
            use_ssl=settings.smtp_use_ssl,
            user=settings.smtp_user,
            password_set=bool(settings.smtp_password),
            from_addr=settings.smtp_from,
            to=settings.smtp_to,
        ),
        scheduler=SchedulerSettingsOut(
            enabled=settings.scheduler_enabled,
            day_of_week=settings.scheduler_cron_day_of_week,
            hour=settings.scheduler_cron_hour,
            minute=settings.scheduler_cron_minute,
        ),
        embedding_defaults=EmbeddingDefaultsOut(
            provider=settings.embedding_provider,
            model=settings.embedding_model,
            dimension=settings.embedding_dimension,
            base_url=settings.embedding_base_url,
            api_key_set=bool(settings.embedding_api_key),
        ),
    )


def _flatten(payload: SettingsIn) -> dict[str, Any]:
    """把嵌套入参拍平成配置键；未提交的字段不出现。"""
    flat: dict[str, Any] = {}
    data = payload.model_dump(exclude_unset=True)
    for group, mapping in _GROUP_MAPS.items():
        values = data.get(group) or {}
        for field, key in mapping.items():
            if field in values:
                flat[key] = values[field]
    return flat


def _only_changed(flat: dict[str, Any]) -> dict[str, Any]:
    """只保留与当前值不同的字段：没变就不写盘。"""
    changed: dict[str, Any] = {}
    for key, value in flat.items():
        if value is None:
            continue
        # 密钥留空表示「不修改」；打码值同样交给 config_store 忽略
        if key in _SECRET_KEYS and value == "":
            continue
        if getattr(settings, key, None) == value:
            continue
        changed[key] = value
    return changed


@router.get("", response_model=SettingsOut)
def read_settings() -> SettingsOut:
    return _snapshot()


@router.put("")
def update_settings(payload: SettingsIn) -> dict:
    """部分更新：写回 .env（仅在字段变化时）并即时刷新内存配置。"""
    changes = _only_changed(_flatten(payload))
    try:
        saved = save_settings(changes)
    except ConfigWriteError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 定时配置一变，调度器要跟着重装，否则界面显示「已开启」但后台没有任务
    if any(key.startswith("scheduler_") for key in saved):
        from client.infrastructure import scheduler

        scheduler.reload()

    return {"saved": saved, "settings": _snapshot()}


@router.post("/test-llm")
async def test_llm() -> dict:
    """用当前配置发一次极短请求，验证 Base URL / 模型 / Key 可用。"""
    if not settings.llm_configured:
        return {"ok": False, "message": "尚未配置 LLM（base_url / model / api_key）"}

    llm = OpenAICompatibleLLM(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key,
        model=settings.llm_model,
        temperature=0,
        timeout=20,
        provider=settings.llm_provider,
    )
    try:
        reply = await llm.chat([{"role": "user", "content": "回复两个字：可用"}])
    except Exception as exc:  # noqa: BLE001 - 需要把供应商的真实报错透出给用户
        return {"ok": False, "message": _explain_llm_error(exc)}
    return {
        "ok": True,
        "message": f"连接成功，模型 {settings.llm_model} 已响应",
        "detail": reply.strip()[:80],
    }


def _explain_llm_error(exc: Exception) -> str:
    text = str(exc)
    lowered = text.lower()
    if "401" in text or "invalid_api_key" in lowered or "unauthorized" in lowered:
        return "鉴权失败（401）：请检查 API Key 是否正确、是否与所选供应商匹配"
    if "404" in text:
        return "接口不存在（404）：请检查 Base URL 是否包含 /v1，以及模型名是否存在"
    if "429" in text:
        return "请求过多或额度不足（429）：请稍后再试或检查账户余额"
    if "timeout" in lowered or "timed out" in lowered:
        return "连接超时：请检查网络、代理或 Base URL 是否可访问"
    if "connect" in lowered:
        return f"无法连接：{text[:160]}"
    return text[:200] or "未知错误"


@router.post("/test-smtp")
def test_smtp() -> dict:
    """只做登录校验，不发信（避免测试配置时打扰收件人）。"""
    if not settings.smtp_configured:
        return {"ok": False, "message": "请先填写 SMTP 服务器、账号、授权码与收件人"}

    host, port = settings.smtp_host, int(settings.smtp_port)
    try:
        if settings.smtp_use_ssl:
            server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=12)
        else:
            server = smtplib.SMTP(host, port, timeout=12)
            server.starttls()
        server.login(settings.smtp_user, settings.smtp_password)
        server.quit()
    except smtplib.SMTPAuthenticationError:
        return {
            "ok": False,
            "message": "账号或授权码错误（注意多数邮箱需使用「SMTP 授权码」而非登录密码）",
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"{type(exc).__name__}: {str(exc)[:180]}"}

    return {"ok": True, "message": f"SMTP 登录成功（{host}:{port}）"}
