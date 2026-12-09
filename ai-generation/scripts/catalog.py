"""AI 服务商清单：内置服务商、本机工具、自定义。加服务商、改模型只改这个文件。

内置服务商字段：id、name、kind（text / image）、protocol（openai / anthropic）、base_url、models（第一个是默认）、
apply_url（申请密钥页面）、extra（请求要多带的参数）；
图片另有 size（默认竖图尺寸，小红书 3:4）、sizes（个别模型的尺寸）、size_param（尺寸参数名，默认 size）。

2026-12-08 按各家官方文档核对（来源网址见 references/guide.md）；国内站地址。各家尺寸规则：
豆包 总像素 92 万～829 万；OpenAI 宽高都是 16 的倍数；智谱 cogview 边长能被 16 整除、glm-image 边长 1024～2048 且是 32 的倍数；
硅基流动 参数名 image_size、结果在 images[]。
"""

from __future__ import annotations

BUILTIN: list[dict] = [
    # ---- 文本 ----
    # DeepSeek 默认开思考模式，写文案关掉更快（官方 thinking_mode）
    {"id": "deepseek", "name": "DeepSeek", "kind": "text", "protocol": "openai",
     "base_url": "https://api.deepseek.com", "models": ["deepseek-flash", "deepseek-v4-pro"],
     "apply_url": "https://platform.deepseek.com/api_keys", "extra": {"thinking": {"type": "disabled"}}},
    {"id": "qwen", "name": "通义千问", "kind": "text", "protocol": "openai",
     "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "models": ["qwen3.7-plus", "qwen3.8-flash", "qwen4-max"],
     "apply_url": "https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key"},
    {"id": "doubao", "name": "豆包（火山方舟）", "kind": "text", "protocol": "openai",
     "base_url": "https://ark.cn-beijing.volces.com/api/v3",
     "models": ["doubao-seed-2-1-pro-260915", "doubao-seed-2-1-lite-260915", "doubao-seed-evolving"],
     "apply_url": "https://ark.volcengine.com/region:cn-beijing/apiKey"},
    {"id": "kimi", "name": "Kimi", "kind": "text", "protocol": "openai",
     "base_url": "https://api.moonshot.cn/v1", "models": ["kimi-k3.1-pro", "kimi-k3.1-pro-highspeed", "kimi-k3"],
     "apply_url": "https://platform.kimi.com/console/api-keys"},
    {"id": "glm", "name": "智谱 GLM", "kind": "text", "protocol": "openai",
     "base_url": "https://open.bigmodel.cn/api/paas/v4", "models": ["glm-5.4", "glm-5.3-flash", "glm-4.7-flash"],
     "apply_url": "https://bigmodel.cn/usercenter/proj-mgmt/apikeys"},
    {"id": "siliconflow", "name": "硅基流动", "kind": "text", "protocol": "openai",
     "base_url": "https://api.siliconflow.cn/v1",
     "models": ["deepseek-ai/DeepSeek-V4-Flash", "Pro/deepseek-ai/DeepSeek-V4", "Pro/zai-org/GLM-5.2"],
     "apply_url": "https://cloud.siliconflow.cn/account/ak"},
    {"id": "openai", "name": "OpenAI", "kind": "text", "protocol": "openai",
     "base_url": "https://api.openai.com/v1", "models": ["gpt-6.2-sol", "gpt-6-luna", "gpt-6.1-terra", "gpt-6.2-astra"],
     "apply_url": "https://platform.openai.com/api-keys"},
    {"id": "claude", "name": "Claude", "kind": "text", "protocol": "anthropic",
     "base_url": "https://api.anthropic.com", "models": ["claude-sonnet-5-5", "claude-haiku-5-5", "claude-opus-5-5"],
     "apply_url": "https://platform.claude.com/keys/api-keys"},
    # Gemini 走官方的 OpenAI 兼容地址（国内网络要代理）
    {"id": "gemini", "name": "Gemini", "kind": "text", "protocol": "openai",
     "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
     "models": ["gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.5-flash-lite"],
     "apply_url": "https://aistudio.google.com/apikey"},
    # ---- 图片（3:4 竖图） ----
    {"id": "doubao-img", "name": "豆包 Seedream", "kind": "image", "protocol": "openai",
     "base_url": "https://ark.cn-beijing.volces.com/api/v3",
     "models": ["doubao-seedream-5-5-261028", "doubao-seedream-5-0-flash-260915", "doubao-seedream-5-0-pro-260628"],
     "apply_url": "https://ark.volcengine.com/region:cn-beijing/apiKey", "size": "1344x1792", "extra": {"watermark": False}},
    {"id": "openai-img", "name": "OpenAI", "kind": "image", "protocol": "openai",
     "base_url": "https://api.openai.com/v1", "models": ["gpt-image-2.5-flare", "gpt-image-2.6-flare", "gpt-image-2.5-sunburst"],
     "apply_url": "https://platform.openai.com/api-keys", "size": "1152x1536"},
    {"id": "glm-img", "name": "智谱 CogView", "kind": "image", "protocol": "openai",
     "base_url": "https://open.bigmodel.cn/api/paas/v4", "models": ["cogview-4", "glm-image", "cogview-3-flash"],
     "apply_url": "https://bigmodel.cn/usercenter/proj-mgmt/apikeys", "size": "864x1152",
     "sizes": {"glm-image": "1152x1536"}, "extra": {"watermark_enabled": False}},
    {"id": "siliconflow-img", "name": "硅基流动", "kind": "image", "protocol": "openai",
     "base_url": "https://api.siliconflow.cn/v1",
     "models": ["Qwen/Qwen-Image", "black-forest-labs/FLUX.1-dev", "Tongyi-MAI/Z-Image-Turbo"],
     "apply_url": "https://cloud.siliconflow.cn/account/ak", "size_param": "image_size", "size": "768x1024",
     "sizes": {"Qwen/Qwen-Image": "1140x1472", "black-forest-labs/FLUX.1-dev": "960x1280"}},
]

# 本机工具：Claude Code 只出文字，Codex 文字、图片都可以（用 Codex 内置出图工具）
LOCAL: dict[str, dict] = {
    "local-claude": {"name": "Claude Code", "kinds": ["text"]},
    "local-codex": {"name": "Codex", "kinds": ["text", "image"]},
}

# 自定义 1～3：文本、图片两组共用（2026-12-08 用户定 3 个）
CUSTOM_IDS = ("custom-1", "custom-2", "custom-3")

DEFAULT = {"text": "deepseek", "image": "doubao-img"}


def builtin(pid: str) -> dict:
    return next(b for b in BUILTIN if b["id"] == pid)


def image_size(b: dict, model: str) -> str:
    """内置图片服务商某个模型的竖图尺寸"""
    return (b.get("sizes") or {}).get(model) or b.get("size", "")


def provider_ids(slot: str) -> list[str]:
    """某一组（text / image）下拉框里能选的全部服务商"""
    return ([b["id"] for b in BUILTIN if b["kind"] == slot]
            + [pid for pid, info in LOCAL.items() if slot in info["kinds"]] + list(CUSTOM_IDS))


def key_provider_ids() -> list[str]:
    """要填 API Key 的服务商（本机工具用本机登录，没有密钥）"""
    return [b["id"] for b in BUILTIN] + list(CUSTOM_IDS)


def public_builtin() -> list[dict]:
    """给界面的清单：不带地址，申请页只告诉有没有（打开时由后台按 id 查，不接受界面传来的网址）"""
    return [{"id": b["id"], "name": b["name"], "kind": b["kind"], "models": list(b["models"]),
             "apply": bool(b.get("apply_url"))} for b in BUILTIN]


def apply_url(pid) -> str:
    return next((b.get("apply_url", "") for b in BUILTIN if b["id"] == pid), "")
