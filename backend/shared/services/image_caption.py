"""给课件里的图片生成文字说明。

课件图片本身不会被向量检索命中，因此把「看得懂图」的模型生成的描述写进
正文，让图示、流程图、图表里的信息也能被问答用到。

设计约束：
- 没有可用视觉模型（models.json 中 status=ok 且 vision=true）时直接返回空串，
  调用方跳过说明，入库照常进行；
- 任何网络/协议错误都只记 warning，不抛异常，避免一张图片拖垮整份资料；
- 图片以 data URL 传给 OpenAI 兼容接口，不依赖额外文件服务。
"""

from __future__ import annotations

import base64
import logging
import mimetypes
from pathlib import Path

import httpx

from shared.config import settings
from shared.infrastructure import model_registry

logger = logging.getLogger(__name__)

_PROMPT = (
    "这是一张课件/教材里的图片。请用中文简明描述它的内容，"
    "保留图中的关键文字、公式、流程关系或结构；控制在 120 字以内。"
    "如果它只是装饰图、logo、空白背景，请只回复：装饰图。"
)

# 扫描页转写：要求保留公式与表格，方便后续切分和检索。
_TRANSCRIBE_PROMPT = (
    "这是一页扫描或拍照的课件/教材。请把整页内容完整转写成 Markdown："
    "保留标题层级、列表和表格；数学公式用 LaTeX（行内 $...$，独立公式 $$...$$）；"
    "不要补充页面上没有的内容；如果整页只有图示，用一句话描述图示内容。"
)

# 单张图片说明的最大长度，防止模型输出长篇大论挤占正文
MAX_CAPTION_CHARS = 300
# 一页扫描件的转写上限，避免异常输出撑爆正文
MAX_TRANSCRIBE_CHARS = 6000


def vision_ready() -> bool:
    """当前是否配置了可读图的模型。"""
    return model_registry.caption_model() is not None


def _vision_chat(
    path: str | Path,
    prompt: str,
    *,
    max_tokens: int,
    max_chars: int,
) -> str:
    """把图片和提示词发给支持读图的模型，返回纯文本；任何失败都返回空串。"""
    profile = model_registry.caption_model()
    if profile is None:
        return ""

    file_path = Path(path)
    if not file_path.is_file():
        return ""
    try:
        raw = file_path.read_bytes()
    except OSError as exc:
        logger.warning("读取图片失败：%s（%s）", file_path, exc)
        return ""

    mime = mimetypes.guess_type(file_path.name)[0] or "image/png"
    data_url = f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"

    base_url = (profile.get("base_url") or "").rstrip("/")
    api_key = profile.get("api_key") or ""
    if not base_url or not profile.get("model"):
        return ""

    payload = {
        "model": profile["model"],
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }
    # DeepSeek 的读图模型默认开启思考模式，会把 token 预算耗在推理上、
    # 导致 content 为空；写说明/转写只需要最终结果，明确关掉思考。
    provider = str(profile.get("provider") or "").lower()
    model = str(profile.get("model") or "").lower()
    if "deepseek" in provider or model.startswith("deepseek"):
        payload["thinking"] = {"type": "disabled"}
    try:
        response = httpx.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
            json=payload,
            timeout=min(120, max(20, settings.llm_timeout)),
        )
        response.raise_for_status()
        message = response.json()["choices"][0]["message"]["content"]
    except Exception as exc:  # noqa: BLE001 - 单图失败不影响入库
        logger.warning("读图失败（%s）：%s", file_path.name, exc)
        return ""

    if isinstance(message, list):
        # 少数兼容实现返回分段内容
        message = "".join(
            str(part.get("text", "")) for part in message if isinstance(part, dict)
        )
    return str(message or "").strip()[:max_chars]


def describe_image(path: str | Path, *, context: str = "") -> str:
    """返回图片的中文说明；不可用 / 装饰图 / 失败时返回空串。"""
    prompt = _PROMPT
    if context.strip():
        prompt += f"\n\n这一页的文字内容供参考：\n{context.strip()[:400]}"
    caption = _vision_chat(
        path, prompt, max_tokens=320, max_chars=MAX_CAPTION_CHARS
    )
    if caption.startswith("装饰图"):
        return ""
    return caption


def transcribe_image(path: str | Path) -> str:
    """把一页扫描件转写成 Markdown 文本；不可用或失败时返回空串。"""
    return _vision_chat(
        path, _TRANSCRIBE_PROMPT, max_tokens=2500, max_chars=MAX_TRANSCRIBE_CHARS
    )
