"""模型注册表：可用 LLM / Embedding 的进程内登记 + JSON 持久化。

为什么不是数据库表
------------------
模型配置是"外部依赖"，不是业务实体：换一台机器、删掉数据库，模型清单应该
还能原样恢复。因此单独存 `DATA_DIR/models.json`，测试可用 `MODELS_PATH` 覆盖。

两条约束
--------
1. **api_key 只在内部流转**：`list_profiles` 返回原始条目（含 key），对外接口
   必须走 `public_profiles`，由它统一剥掉 key，只回 `api_key_set`。
2. **测试结果决定可用性**：`status` 只有 `ok` 的条目才能被问答 / 建库选中；
   改过 provider/base_url/model/api_key/dim 后必须重新测试，状态回到 untested。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from shared.config import DATA_DIR, settings

logger = logging.getLogger(__name__)

KINDS = ("llm", "embedding")
STATUSES = ("ok", "untested", "failed")
ALLOWED_EMBEDDING_DIMS = (512, 768, 1024)

TEST_TEXT = "A4S 连接测试"
LLM_TEST_PROMPT = "回复两个字：可用"

_LOCAL_ALIASES = {"local", "bge"}
_CLOUD_ALIASES = {"cloud", "openai"}

_EDITABLE_FIELDS = ("name", "provider", "base_url", "model", "api_key", "dim", "vision")
# 这些字段一变，之前那次连接的结论就不再成立。
_RESET_FIELDS = frozenset({"provider", "base_url", "model", "api_key", "dim"})

_LOCK = threading.RLock()


class ModelError(ValueError):
    """模型配置不合法（名称缺失、条目不存在、未测试就设默认等）。"""


# ---------- 存储 ----------


def _path() -> Path:
    override = os.environ.get("MODELS_PATH", "").strip()
    return Path(override) if override else DATA_DIR / "models.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _provider_key(provider: str) -> str:
    """把 local/bge、cloud/openai 这些别名归一，避免换个叫法就匹配不上。"""
    value = (provider or "").strip().lower()
    if value in _LOCAL_ALIASES:
        return "local"
    if value in _CLOUD_ALIASES:
        return "cloud"
    return value


def _new_id() -> str:
    return uuid.uuid4().hex


def _coerce_dim(value: Any, *, allow_empty: bool) -> int | None:
    if value is None or value == "":
        if allow_empty:
            return None
        raise ModelError("向量维度不能为空")
    try:
        dim = int(value)
    except (TypeError, ValueError) as exc:
        raise ModelError("向量维度必须是整数") from exc
    if dim <= 0:
        raise ModelError("向量维度必须大于 0")
    return dim


def _normalize_item(kind: str, raw: dict) -> dict:
    status = str(raw.get("status") or "untested")
    if status not in STATUSES:
        status = "untested"
    dim = raw.get("dim")
    if dim in ("", 0):
        dim = None
    elif dim is not None:
        try:
            dim = int(dim)
        except (TypeError, ValueError):
            dim = None
    return {
        "id": str(raw.get("id") or _new_id()),
        "name": str(raw.get("name") or ""),
        "provider": str(raw.get("provider") or ""),
        "base_url": str(raw.get("base_url") or ""),
        "model": str(raw.get("model") or ""),
        "api_key": str(raw.get("api_key") or ""),
        "dim": dim if kind == "embedding" else None,
        # 只有对话模型可能读图；嵌入模型固定 False。
        "vision": bool(raw.get("vision")) if kind == "llm" else False,
        "status": status,
        "tested_at": str(raw.get("tested_at") or ""),
        "error": str(raw.get("error") or ""),
    }


def _normalize_document(raw: dict) -> dict:
    doc: dict[str, Any] = {
        "version": 1,
        "llm": [],
        "embedding": [],
        "default_llm_id": str(raw.get("default_llm_id") or ""),
        "default_embedding_id": str(raw.get("default_embedding_id") or ""),
    }
    for kind in KINDS:
        items = raw.get(kind) or []
        if isinstance(items, list):
            doc[kind] = [
                _normalize_item(kind, item) for item in items if isinstance(item, dict)
            ]
    return doc


def _bootstrap_document() -> dict:
    """文件不存在时按 settings 生成一份可用的初始清单。"""
    llm_id = _new_id()
    embedding_id = _new_id()
    llm = {
        "id": llm_id,
        "name": settings.llm_model or "默认对话模型",
        "provider": settings.llm_provider,
        "base_url": settings.llm_base_url,
        "model": settings.llm_model,
        "api_key": settings.llm_api_key,
        "dim": None,
        "vision": False,
        "status": "ok" if settings.llm_api_key else "untested",
        "tested_at": "",
        "error": "",
    }
    embedding_ok = (
        _provider_key(settings.embedding_provider) == "local"
        or bool(settings.embedding_api_key)
    )
    embedding = {
        "id": embedding_id,
        "name": settings.embedding_model or "默认嵌入模型",
        "provider": settings.embedding_provider,
        "base_url": settings.embedding_base_url,
        "model": settings.embedding_model,
        "api_key": settings.embedding_api_key,
        "dim": settings.embedding_dimension,
        "vision": False,
        "status": "ok" if embedding_ok else "untested",
        "tested_at": "",
        "error": "",
    }
    return {
        "version": 1,
        "llm": [llm],
        "embedding": [embedding],
        "default_llm_id": llm_id,
        "default_embedding_id": embedding_id,
    }


def _save(data: dict) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp, path)


def _load() -> dict:
    path = _path()
    if not path.exists():
        data = _bootstrap_document()
        _save(data)
        return data
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("模型配置文件不可读，按当前设置重新生成：%s", exc)
        data = _bootstrap_document()
        _save(data)
        return data
    if not isinstance(raw, dict):
        logger.warning("模型配置文件结构不合法，按当前设置重新生成")
        data = _bootstrap_document()
        _save(data)
        return data
    return _normalize_document(raw)


# ---------- 查询 ----------


def _check_kind(kind: str | None) -> str:
    if kind not in KINDS:
        raise ModelError(f"模型类型只允许 {' / '.join(KINDS)}")
    return kind


def _locate(data: dict, model_id: str) -> tuple[dict | None, str | None]:
    for kind in KINDS:
        for item in data.get(kind) or []:
            if item.get("id") == model_id:
                return item, kind
    return None, None


def _public_item(item: dict, kind: str, default_id: str) -> dict:
    return {
        "id": item.get("id", ""),
        "name": item.get("name", ""),
        "provider": item.get("provider", ""),
        "base_url": item.get("base_url", ""),
        "model": item.get("model", ""),
        "dim": item.get("dim"),
        "vision": bool(item.get("vision")),
        "status": item.get("status", "untested"),
        "tested_at": item.get("tested_at", ""),
        "error": item.get("error", ""),
        "api_key_set": bool(item.get("api_key")),
        "is_default": bool(default_id) and item.get("id") == default_id,
        "kind": kind,
    }


def list_profiles(kind: str | None = None) -> list[dict]:
    """内部视图（含 api_key）。只给服务层用，接口一律走 public_profiles。"""
    with _LOCK:
        data = _load()
        if kind is not None:
            kind = _check_kind(kind)
            return [dict(item) for item in data.get(kind) or []]
        return [dict(item) for kind_name in KINDS for item in data.get(kind_name) or []]


def public_profiles(kind: str) -> list[dict]:
    kind = _check_kind(kind)
    with _LOCK:
        data = _load()
        default_id = str(data.get(f"default_{kind}_id") or "")
        return [
            _public_item(item, kind, default_id) for item in data.get(kind) or []
        ]


def get_profile(model_id: str) -> dict | None:
    with _LOCK:
        data = _load()
        item, _kind = _locate(data, model_id)
        return dict(item) if item is not None else None


def get_default(kind: str) -> dict | None:
    kind = _check_kind(kind)
    with _LOCK:
        data = _load()
        item, _kind = _locate(data, str(data.get(f"default_{kind}_id") or ""))
        return dict(item) if item is not None else None


def _find_ok_embedding(data: dict, provider: str, model: str) -> dict | None:
    provider_key = _provider_key(provider)
    target_model = (model or "").strip()
    for item in data.get("embedding") or []:
        if item.get("status") != "ok":
            continue
        if _provider_key(item.get("provider", "")) != provider_key:
            continue
        if (item.get("model") or "").strip() != target_model:
            continue
        return item
    return None


def find_embedding(provider: str, model: str) -> dict | None:
    """找到与 provider+model 匹配且已测试通过的嵌入条目（内部视图）。"""
    with _LOCK:
        data = _load()
        item = _find_ok_embedding(data, provider, model)
        return dict(item) if item is not None else None


def embedding_credentials(provider: str, model: str) -> tuple[str, str]:
    """按 provider+model 解析嵌入凭据；local 不需要凭据，返回空串。

    匹配不到时回退 settings 的全局配置，保证老配置（models.json 之前）不受影响。
    """
    if _provider_key(provider) == "local":
        return "", ""
    item = find_embedding(provider, model)
    if item is not None:
        return item.get("base_url", ""), item.get("api_key", "")
    return settings.embedding_base_url, settings.embedding_api_key


def resolve_llm(model_id: str | None = None) -> dict | None:
    """解析本次问答要用的 LLM 条目。

    - 指定 id：必须存在、属于 llm 且 status=ok，否则返回 None（调用方报错）；
    - 未指定：取默认 llm，默认不可用时返回 None（调用方回退 build_llm）。
    """
    with _LOCK:
        data = _load()
        if model_id:
            item, kind = _locate(data, model_id)
            if item is None or kind != "llm" or item.get("status") != "ok":
                return None
            return dict(item)
        item, kind = _locate(data, str(data.get("default_llm_id") or ""))
        if item is None or kind != "llm" or item.get("status") != "ok":
            return None
        return dict(item)


def caption_model() -> dict | None:
    """挑选用来给图片写说明的对话模型。

    优先默认模型（若它支持读图），否则取第一个测试通过且支持读图的模型。
    没有可用视觉模型时返回 None，调用方跳过图片说明、不阻断入库。
    """
    with _LOCK:
        data = _load()
        default, kind = _locate(data, str(data.get("default_llm_id") or ""))
        if (
            default is not None
            and kind == "llm"
            and default.get("status") == "ok"
            and default.get("vision")
        ):
            return dict(default)
        for item in data.get("llm") or []:
            if item.get("status") == "ok" and item.get("vision"):
                return dict(item)
    return None


# ---------- 变更 ----------


def add_profile(kind: str, payload: dict) -> dict:
    kind = _check_kind(kind)
    name = str(payload.get("name") or "").strip()
    provider = str(payload.get("provider") or "").strip()
    model = str(payload.get("model") or "").strip()
    if not name:
        raise ModelError("模型名称不能为空")
    if not provider:
        raise ModelError("模型来源不能为空")
    if not model:
        raise ModelError("模型标识不能为空")

    item = {
        "id": _new_id(),
        "name": name,
        "provider": provider,
        "base_url": str(payload.get("base_url") or "").strip(),
        "model": model,
        "api_key": str(payload.get("api_key") or "").strip(),
        "dim": _coerce_dim(payload.get("dim"), allow_empty=True)
        if kind == "embedding"
        else None,
        "vision": bool(payload.get("vision")) if kind == "llm" else False,
        "status": "untested",
        "tested_at": "",
        "error": "",
    }
    with _LOCK:
        data = _load()
        data[kind].append(item)
        _save(data)
    return dict(item)


def update_profile(model_id: str, payload: dict) -> dict:
    with _LOCK:
        data = _load()
        item, _kind = _locate(data, model_id)
        if item is None:
            raise ModelError("模型不存在")

        reset = False
        for field in _EDITABLE_FIELDS:
            if field not in payload:
                continue
            value = payload[field]
            if field == "dim":
                new_value = _coerce_dim(value, allow_empty=True)
            elif field == "vision":
                new_value = bool(value)
            elif field in ("name", "provider", "model"):
                new_value = str(value or "").strip()
                if not new_value:
                    label = {"name": "模型名称", "provider": "模型来源", "model": "模型标识"}[field]
                    raise ModelError(f"{label}不能为空")
            else:
                new_value = str(value or "").strip()
            if new_value != item.get(field):
                item[field] = new_value
                if field in _RESET_FIELDS:
                    reset = True

        if reset:
            item["status"] = "untested"
            item["tested_at"] = ""
            item["error"] = ""
        _save(data)
        return dict(item)


def delete_profile(model_id: str) -> bool:
    with _LOCK:
        data = _load()
        item, kind = _locate(data, model_id)
        if item is None or kind is None:
            return False
        data[kind].remove(item)
        default_key = f"default_{kind}_id"
        if data.get(default_key) == model_id:
            replacement = next(
                (
                    candidate["id"]
                    for candidate in data[kind]
                    if candidate.get("status") == "ok"
                ),
                "",
            )
            data[default_key] = replacement
        _save(data)
        return True


def make_default(model_id: str) -> dict:
    with _LOCK:
        data = _load()
        item, kind = _locate(data, model_id)
        if item is None or kind is None:
            raise ModelError("模型不存在")
        if item.get("status") != "ok":
            raise ModelError("模型尚未通过测试，不能设为默认")
        data[f"default_{kind}_id"] = model_id
        _save(data)
        return _public_item(item, kind, model_id)


# ---------- 连通性测试 ----------


def _explain_llm_error(exc: Exception) -> str:
    text = str(exc)
    lowered = text.lower()
    if "model not exist" in lowered or "model_not_found" in lowered or "invalid model" in lowered:
        return "模型名不存在：请填写供应商控制台里的准确模型名（如 deepseek-flash）"
    if "401" in text or "invalid_api_key" in lowered or "unauthorized" in lowered:
        return "鉴权失败（401）：请检查 API Key 是否正确、是否与所选供应商匹配"
    if "404" in text:
        return "接口不存在（404）：请检查 Base URL 是否包含 /v1，以及模型名是否存在"
    if "429" in text:
        return "请求过多或额度不足（429）：请稍后再试或检查账户余额"
    if "timeout" in lowered or "timed out" in lowered:
        return "连接超时：请检查网络、代理或 Base URL 是否可访问"
    return text[:200] or "未知错误"


def _test_llm(item: dict) -> tuple[bool, str, None]:
    from shared.infrastructure.llm.openai_compat import OpenAICompatibleLLM

    api_key = item.get("api_key") or ""
    if not api_key:
        return False, "尚未填写 API Key", None

    llm = OpenAICompatibleLLM(
        base_url=item.get("base_url") or None,
        api_key=api_key,
        model=item.get("model") or "",
        temperature=0,
        timeout=20,
        provider=item.get("provider") or "openai",
    )
    try:
        reply = asyncio.run(llm.chat([{"role": "user", "content": LLM_TEST_PROMPT}]))
    except Exception as exc:  # noqa: BLE001 - 供应商真实报错要透出
        return False, _explain_llm_error(exc), None

    detail = (reply or "").strip()[:40]
    message = f"连接成功，模型 {item.get('model')} 已响应"
    if detail:
        message += f"：{detail}"
    return True, message, None


def _test_embedding(item: dict) -> tuple[bool, str, int | None]:
    from shared.infrastructure.llm.bge_local import build_embedding_for

    provider = item.get("provider") or "local"
    model = item.get("model") or ""
    dim = item.get("dim") or 512
    try:
        embedder = build_embedding_for(
            provider,
            model,
            int(dim),
            item.get("base_url") or "",
            item.get("api_key") or "",
        )
        vector = embedder.embed_one(TEST_TEXT)
    except Exception as exc:  # noqa: BLE001 - 真实报错要透出给用户
        return False, f"{type(exc).__name__}: {str(exc)[:200]}", None

    actual = len(vector or [])
    if actual not in ALLOWED_EMBEDDING_DIMS:
        allowed = ", ".join(map(str, ALLOWED_EMBEDDING_DIMS))
        return False, f"实测维度 {actual} 不受支持，仅支持 {allowed}", actual
    return True, f"连接成功，实测维度 {actual}", actual


def test_profile(model_id: str) -> dict:
    with _LOCK:
        data = _load()
        candidate, kind = _locate(data, model_id)
        if candidate is None or kind is None:
            raise ModelError("模型不存在")
        item = dict(candidate)

    # 网络 / 模型加载可能很慢，不能持锁。
    if kind == "llm":
        ok, message, dim = _test_llm(item)
    else:
        ok, message, dim = _test_embedding(item)

    with _LOCK:
        data = _load()
        stored, stored_kind = _locate(data, model_id)
        default_id = ""
        if stored is not None and stored_kind is not None:
            stored["status"] = "ok" if ok else "failed"
            stored["tested_at"] = _now_iso() if ok else ""
            stored["error"] = "" if ok else message
            if stored_kind == "embedding" and dim is not None:
                stored["dim"] = dim
            _save(data)
            item = dict(stored)
            kind = stored_kind
            default_id = str(data.get(f"default_{kind}_id") or "")
        else:
            default_id = ""

    result: dict[str, Any] = {
        "ok": ok,
        "message": message,
        "item": _public_item(item, kind, default_id),
    }
    if dim is not None:
        result["dim"] = dim
    return result


__all__ = [
    "ALLOWED_EMBEDDING_DIMS",
    "ModelError",
    "add_profile",
    "delete_profile",
    "embedding_credentials",
    "find_embedding",
    "get_default",
    "get_profile",
    "list_profiles",
    "make_default",
    "public_profiles",
    "resolve_llm",
    "test_profile",
    "update_profile",
]
