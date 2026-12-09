"""云端服务商接口：OpenAI 兼容（文字 /chat/completions、图片 /images/generations）和 Anthropic 兼容（/v1/messages）。

失败一律抛 ApiError，消息给用户看（写怎么处理）；服务商原始报错只写日志。
"""

from __future__ import annotations

import base64
import logging
from pathlib import Path

import requests

logger = logging.getLogger(__name__)

TEXT_TIMEOUT = 180
IMAGE_TIMEOUT = 300
ANTHROPIC_VERSION = "2023-06-01"


class ApiError(Exception):
    """给用户看的失败原因"""


def _join(base: str, path: str) -> str:
    return base.rstrip("/") + "/" + path.lstrip("/")


def _anthropic_url(base: str) -> str:
    # Anthropic 兼容的地址常写成不带 /v1 的根地址（同 ANTHROPIC_BASE_URL 习惯），两种写法都认
    base = base.rstrip("/")
    return base + ("/messages" if base.endswith("/v1") else "/v1/messages")


def _post(url: str, headers: dict, body: dict, timeout: float) -> dict:
    try:
        resp = requests.post(url, json=body, headers=headers, timeout=timeout)
    except requests.Timeout:
        raise ApiError("服务商超时没有回复，请稍后再试") from None
    except requests.RequestException:
        raise ApiError("连不上服务商，请检查网络和接口地址") from None
    return _check(resp)


def _check(resp: requests.Response) -> dict:
    if resp.status_code >= 400:
        logger.warning("AI 接口报错 %s %s：%s", resp.status_code, resp.url, resp.text[:800])
        raise ApiError(_status_text(resp.status_code, resp.text))
    try:
        data = resp.json()
    except ValueError:
        logger.warning("AI 接口返回的不是 JSON：%s %s", resp.url, resp.text[:300])
        raise ApiError("接口地址不对，返回的不是 AI 接口的内容") from None
    if not isinstance(data, dict):
        raise ApiError("服务商返回的格式不对，请检查接口地址")
    return data


def _status_text(code: int, text: str) -> str:
    low = (text or "").lower()
    if code in (401, 403):
        return "API Key 不对或没有权限，请到服务商后台复制完整的密钥"
    if code == 404 or ("model" in low and ("not found" in low or "not exist" in low)):
        return "模型名或接口地址不对，请检查后重试"
    if code == 402 or "insufficient" in low or "balance" in low or "余额" in text:
        return "账户余额不足，请到服务商后台充值"
    if code == 429:
        return "请求太频繁或额度用完，请稍后再试"
    if code >= 500:
        return "服务商暂时出错，请稍后再试"
    return "服务商拒绝了请求，请检查模型名和参数"


def openai_text(base: str, key: str, model: str, prompt: str, system: str = "",
                extra: dict | None = None, timeout: float = TEXT_TIMEOUT) -> str:
    # 不传 max_tokens：OpenAI 新模型已改用 max_completion_tokens，推理类模型限得太小会把额度全用在思考上、回复为空
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    body: dict = {"model": model, "messages": messages}
    body.update(extra or {})
    data = _post(_join(base, "chat/completions"), {"Authorization": f"Bearer {key}"}, body, timeout)
    try:
        text = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        logger.warning("AI 文字接口返回格式不对：%s", str(data)[:500])
        raise ApiError("服务商返回的格式不对，请检查接口地址和模型名") from None
    if isinstance(text, list):  # 少数服务商把内容拆成多段
        text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
    if not isinstance(text, str) or not text.strip():
        raise ApiError("模型没有返回内容，请重试")
    return text.strip()


def anthropic_text(base: str, key: str, model: str, prompt: str, system: str = "",
                   extra: dict | None = None, timeout: float = TEXT_TIMEOUT) -> str:
    body: dict = {"model": model, "max_tokens": 8192,
                  "messages": [{"role": "user", "content": prompt}]}
    if system:
        body["system"] = system
    body.update(extra or {})
    headers = {"x-api-key": key, "Authorization": f"Bearer {key}", "anthropic-version": ANTHROPIC_VERSION}
    data = _post(_anthropic_url(base), headers, body, timeout)
    parts = data.get("content")
    text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text") \
        if isinstance(parts, list) else ""
    if not text.strip():
        raise ApiError("模型没有返回内容，请重试")
    return text.strip()


def openai_image(base: str, key: str, model: str, prompt: str, out_path: Path, size: str = "",
                 extra: dict | None = None, size_param: str = "size", timeout: float = IMAGE_TIMEOUT) -> Path:
    """出一张图存到 out_path；返回 url 的去下载，返回 b64_json 的直接解码。
    硅基流动尺寸参数叫 image_size、结果在 images[] 里（其余同 OpenAI）"""
    body: dict = {"model": model, "prompt": prompt, "n": 1}
    if size:
        body[size_param or "size"] = size
    body.update(extra or {})
    data = _post(_join(base, "images/generations"), {"Authorization": f"Bearer {key}"}, body, timeout)
    items = data.get("data") or data.get("images")
    item = items[0] if isinstance(items, list) and items and isinstance(items[0], dict) else {}
    if item.get("b64_json"):
        content = base64.b64decode(item["b64_json"])
    elif item.get("url"):
        try:
            resp = requests.get(item["url"], timeout=120)
            resp.raise_for_status()
        except requests.RequestException:
            raise ApiError("图片已生成但下载失败，请重试") from None
        content = resp.content
    else:
        logger.warning("AI 图片接口返回格式不对：%s", str(data)[:500])
        raise ApiError("服务商没有返回图片，请检查模型名")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(content)
    return out_path


def list_models(base: str, key: str, timeout: float = 20) -> list[str] | None:
    """查模型列表，用来验证密钥（不出图、不扣费）。这家没有该接口（404 / 405）时返回 None"""
    try:
        resp = requests.get(_join(base, "models"), headers={"Authorization": f"Bearer {key}"}, timeout=timeout)
    except requests.Timeout:
        raise ApiError("服务商超时没有回复，请稍后再试") from None
    except requests.RequestException:
        raise ApiError("连不上服务商，请检查网络和接口地址") from None
    if resp.status_code in (404, 405):
        return None
    data = _check(resp)
    items = data.get("data")
    return [m["id"] for m in items if isinstance(m, dict) and isinstance(m.get("id"), str)] \
        if isinstance(items, list) else []
