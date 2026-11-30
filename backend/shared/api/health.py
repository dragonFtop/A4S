"""系统健康检查：回答「服务活着吗、依赖配好了吗」。"""

from __future__ import annotations

import shutil

from fastapi import APIRouter

from shared.config import APP_VERSION, settings
from shared.infrastructure.db.session import ping_db
from shared.schemas.common import HealthResponse

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    return HealthResponse(
        status="ok",
        version=APP_VERSION,
        env=settings.app_env,
        db=ping_db(),
        llm_configured=settings.llm_configured,
        mineru_available=shutil.which(settings.mineru_command) is not None,
        libreoffice_available=shutil.which(settings.libreoffice_path or "soffice") is not None,
    )
