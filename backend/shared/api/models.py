"""模型管理接口（PRD_v2 增量：可用模型列表）。

所有响应都只回 `public_profiles` 视图：不含 api_key 明文，只告诉前端
`api_key_set`。测试连接是同步慢操作（加载本地模型 / 真实网络），
因此接口用同步函数，由 FastAPI 放进线程池，不阻塞事件循环。
"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from shared.infrastructure import model_registry
from shared.infrastructure.model_registry import ModelError

router = APIRouter(prefix="/models", tags=["models"])

ModelKind = Literal["llm", "embedding"]


class ModelCreateIn(BaseModel):
    """字段缺失交给注册表校验，统一返回 400（而不是 pydantic 的 422）。"""

    kind: str = ""
    name: str = ""
    provider: str = ""
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    dim: int | None = None
    # 仅对话模型有效：勾选后可用于给课件图片写文字说明。
    vision: bool = False


class ModelUpdateIn(BaseModel):
    name: str | None = None
    provider: str | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    dim: int | None = None
    vision: bool | None = None


def _public_one(model_id: str) -> dict:
    """按 id 取公开视图；kind 未知时从两个列表里找。"""
    for kind in ("llm", "embedding"):
        for item in model_registry.public_profiles(kind):
            if item["id"] == model_id:
                return item
    raise HTTPException(status_code=404, detail="模型不存在")


@router.get("")
def list_models(kind: ModelKind | None = Query(default=None)) -> dict:
    """`kind` 只影响返回哪些列表；两个默认 id 始终返回。"""
    llm = model_registry.public_profiles("llm") if kind in (None, "llm") else []
    embedding = (
        model_registry.public_profiles("embedding")
        if kind in (None, "embedding")
        else []
    )
    return {
        "llm": llm,
        "embedding": embedding,
        "default_llm_id": (model_registry.get_default("llm") or {}).get("id", ""),
        "default_embedding_id": (model_registry.get_default("embedding") or {}).get(
            "id", ""
        ),
    }


@router.post("", status_code=201)
def create_model(payload: ModelCreateIn) -> dict:
    try:
        item = model_registry.add_profile(payload.kind, payload.model_dump())
    except ModelError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _public_one(item["id"])


@router.patch("/{model_id}")
def update_model(model_id: str, payload: ModelUpdateIn) -> dict:
    try:
        item = model_registry.update_profile(
            model_id, payload.model_dump(exclude_unset=True)
        )
    except ModelError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _public_one(item["id"])


@router.delete("/{model_id}")
def delete_model(model_id: str) -> dict:
    if not model_registry.delete_profile(model_id):
        raise HTTPException(status_code=404, detail="模型不存在")
    return {"deleted": True}


@router.post("/{model_id}/test")
def test_model(model_id: str) -> dict:
    try:
        return model_registry.test_profile(model_id)
    except ModelError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{model_id}/default")
def set_default_model(model_id: str) -> dict:
    try:
        item = model_registry.make_default(model_id)
    except ModelError as exc:
        # 条目不存在与「未测试不能设默认」都是 400；前端按 message 展示
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "ok": True,
        "kind": item["kind"],
        "default_id": item["id"],
        "item": item,
    }


__all__ = ["router"]
