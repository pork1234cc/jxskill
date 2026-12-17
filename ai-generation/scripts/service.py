"""AI 统一入口：读设置 → 按所选服务商调云端接口或本机工具。调用方使用 generate_text / generate_image。

设置对象 settings 要有 get(key) 和 update(dict)，存下面四项（接入方法见 references/guide.md）：
- ai_text / ai_image：{"provider": 服务商 id, "models": {服务商 id: 模型}}，换服务商后各自的模型还在
- ai_custom：{"custom-1": {"name", "protocol", "base_url"}, ...}，文本、图片两组共用
  （这三项 get 返回 dict；还没存过返回 None 也可以，按空设置处理）
- ai_keys：{服务商 id: API Key} 的 JSON 字符串。get 要返回解密后的字符串，update 收到的也是明文字符串；
  AiService 自身不加密，由 settings 对象负责加密存储（Windows 可用 DPAPI）。不回传界面，只告诉界面哪些已填

调用须知：
- save、test 的参数不对（服务商、接口地址格式、超长等）抛 ValueError，其余失败抛 AiError，设置页两种都要捕获。
- test("text") 真发一句短话（扣少量额度，本机工具会跑一次命令行）；test("image") 不出图，
  云端请求 /models 验证密钥，本机 Codex 跑 login status、features list 两条命令行。
- state() 首次调用（以及缓存 10 分钟过期后）会跑本机工具的 --version 子进程（两个工具各最多 15 秒），
  要在后台线程或接口请求里调用，不要放在界面线程。
"""

from __future__ import annotations

import json
import math
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import catalog
import http_api
import local_cli

SLOTS = ("text", "image")
DETECT_TTL = 600  # 本机检测结果缓存 10 分钟；设置页“重新检测”强制刷新


class AiError(Exception):
    """给用户看的失败原因"""


def _wait_options(timeout: float | None) -> dict[str, float]:
    if timeout is None:
        return {}
    if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
        raise AiError("超时秒数必须为正有限数")
    return {"timeout": timeout}


@dataclass
class Conf:
    slot: str
    provider: str
    kind: str          # builtin / local / custom
    protocol: str      # openai / anthropic / local
    base_url: str
    key: str
    model: str
    size: str = ""     # 图片尺寸（内置图片服务商该模型的竖图尺寸）
    extra: dict | None = None  # 请求要多带的参数（见 catalog）
    size_param: str = "size"


def _str(value, name: str, max_len: int) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{name}格式不对")  # noqa: TRY004  ValueError 的消息由接口层直接给用户看
    value = value.strip()
    if len(value) > max_len:
        raise ValueError(f"{name}太长")
    return value


class AiService:
    def __init__(self, settings):
        self.settings = settings
        self._detect: dict | None = None
        self._detect_at = 0.0
        self._detect_lock = threading.Lock()

    # ---------------- 本机检测 ----------------

    def detect(self, force: bool = False) -> dict:
        with self._detect_lock:
            if force or self._detect is None or time.time() - self._detect_at > DETECT_TTL:
                self._detect = local_cli.detect()
                self._detect_at = time.time()
            return self._detect

    # ---------------- 读写设置 ----------------

    def _keys(self) -> dict:
        try:
            data = json.loads(self.settings.get("ai_keys") or "{}")
        except ValueError:
            return {}
        return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str) and v} \
            if isinstance(data, dict) else {}

    def _dict(self, key: str) -> dict:
        """ai_text / ai_image / ai_custom：还没存过（None）或格式不对时按空设置处理"""
        raw = self.settings.get(key)
        return raw if isinstance(raw, dict) else {}

    def _slot(self, slot: str) -> dict:
        raw = self._dict("ai_" + slot)
        provider = raw.get("provider") if isinstance(raw.get("provider"), str) else ""
        if provider not in catalog.provider_ids(slot):
            provider = catalog.DEFAULT[slot]
        models = raw.get("models") if isinstance(raw.get("models"), dict) else {}
        return {"provider": provider, "models": {k: v for k, v in models.items() if isinstance(v, str)}}

    def _custom(self) -> dict:
        raw = self._dict("ai_custom")
        out = {}
        for cid in catalog.CUSTOM_IDS:
            c = raw.get(cid) if isinstance(raw.get(cid), dict) else {}
            out[cid] = {"name": c.get("name") if isinstance(c.get("name"), str) else "",
                        "protocol": c.get("protocol") if c.get("protocol") in ("openai", "anthropic") else "openai",
                        "base_url": c.get("base_url") if isinstance(c.get("base_url"), str) else ""}
        return out

    def state(self) -> dict:
        """设置页要的全部内容：服务商清单、两组的选择、自定义、哪些密钥已填、本机检测。
        检测没缓存时会跑两次 --version 子进程（各最多 15 秒），在后台调用"""
        keys = self._keys()
        local = {pid: {**catalog.LOCAL[pid], **info} for pid, info in self.detect().items()}
        return {"builtin": catalog.public_builtin(), "local": local, "custom": self._custom(),
                "text": self._slot("text"), "image": self._slot("image"),
                "keys_set": {pid: True for pid in keys}}

    def save(self, payload: dict) -> dict:
        """保存设置页的 AI 表单；API Key 留空表示不修改"""
        if not isinstance(payload, dict):
            raise ValueError("设置格式不对")  # noqa: TRY004  同上
        changes: dict = {}
        for slot in SLOTS:
            s = payload.get(slot)
            if not isinstance(s, dict):
                continue
            provider = s.get("provider")
            if provider not in catalog.provider_ids(slot):
                raise ValueError("服务商不对，请重新选择")
            models = self._slot(slot)["models"]
            models[provider] = _str(s.get("model"), "模型名", 200)
            changes["ai_" + slot] = {"provider": provider, "models": models}
        if isinstance(payload.get("custom"), dict):
            custom = self._custom()
            for cid, c in payload["custom"].items():
                if cid not in catalog.CUSTOM_IDS or not isinstance(c, dict):
                    raise ValueError("自定义服务商格式不对")
                base = _str(c.get("base_url"), "接口地址", 500)
                if base and not base.startswith(("http://", "https://")):
                    raise ValueError("接口地址要以 http:// 或 https:// 开头")
                protocol = c.get("protocol") or "openai"
                if protocol not in ("openai", "anthropic"):
                    raise ValueError("协议不对，请重新选择")
                custom[cid] = {"name": _str(c.get("name"), "名称", 30), "protocol": protocol, "base_url": base}
            changes["ai_custom"] = custom
        if isinstance(payload.get("keys"), dict):
            keys = self._keys()
            for pid, key in payload["keys"].items():
                if pid not in catalog.key_provider_ids():
                    raise ValueError("服务商不对，请重新选择")
                key = _str(key, "API Key", 500)
                if key:  # 留空 = 不修改
                    keys[pid] = key
            changes["ai_keys"] = json.dumps(keys, ensure_ascii=False)
        if changes:
            self.settings.update(changes)
        return self.state()

    # ---------------- 解析当前配置 ----------------

    def resolve(self, slot: str, form: dict | None = None) -> Conf:
        """form：设置页还没保存的表单（测试用），没给就用已保存的"""
        saved = self._slot(slot)
        provider = (form or {}).get("provider") or saved["provider"]
        if provider not in catalog.provider_ids(slot):
            raise AiError("服务商不对，请到设置 → AI 重新选择")
        model = _str((form or {}).get("model"), "模型名", 200) if form else saved["models"].get(provider, "")
        key = _str((form or {}).get("key"), "API Key", 500) if form else ""
        key = key or self._keys().get(provider, "")
        if provider in catalog.LOCAL:
            return Conf(slot, provider, "local", "local", "", "", model)
        if provider in catalog.CUSTOM_IDS:
            c = self._custom()[provider]
            if form:
                c = {"protocol": form.get("protocol") or c["protocol"],
                     "base_url": _str(form.get("base_url"), "接口地址", 500) or c["base_url"]}
            if not c["base_url"]:
                raise AiError("请先填写接口地址")
            if not model:
                raise AiError("请先填写模型名")
            protocol = c["protocol"] if slot == "text" else "openai"
            return Conf(slot, provider, "custom", protocol, c["base_url"], key, model)
        b = catalog.builtin(provider)
        model = model or b["models"][0]
        return Conf(slot, provider, "builtin", b["protocol"], b["base_url"], key, model,
                    catalog.image_size(b, model), b.get("extra"), b.get("size_param", "size"))

    def _local_exe(self, provider: str) -> Path:
        info = self.detect().get(provider) or {}
        if not info.get("found"):
            info = self.detect(force=True).get(provider) or {}
        if not info.get("found"):
            raise AiError(f"没检测到 {catalog.LOCAL[provider]['name']}，请安装并登录后到设置 → AI 点重新检测")
        return Path(info["path"])

    @staticmethod
    def _need_key(conf: Conf) -> None:
        if not conf.key:
            raise AiError("请先到设置 → AI 填写 API Key")

    # ---------------- 调用 ----------------

    def generate_text(self, prompt: str, system: str = "", conf: Conf | None = None,
                      timeout: float | None = None) -> str:
        """timeout：秒，长文本可按需放宽；不给用各通道的默认值"""
        conf = conf or self.resolve("text")
        wait = _wait_options(timeout)
        try:
            if conf.kind == "local":
                exe = self._local_exe(conf.provider)
                # 本机工具没有单独的系统提示词参数可安全传入，要求拼在正文前面
                full = (system.strip() + "\n\n" + prompt) if system.strip() else prompt
                if conf.provider == "local-claude":
                    return local_cli.claude_text(exe, full, conf.model, **wait)
                return local_cli.codex_text(exe, full, conf.model, **wait)
            self._need_key(conf)
            fn = http_api.anthropic_text if conf.protocol == "anthropic" else http_api.openai_text
            return fn(conf.base_url, conf.key, conf.model, prompt, system, extra=conf.extra, **wait)
        except (http_api.ApiError, local_cli.LocalError) as e:
            raise AiError(str(e)) from None

    def generate_image(self, prompt: str, out_path: Path, size: str = "", conf: Conf | None = None,
                       timeout: float | None = None) -> Path:
        """可选超时只传给生成请求或本地命令，下载图片保留自己的超时。"""
        wait = _wait_options(timeout)
        conf = conf or self.resolve("image")
        try:
            if conf.kind == "local":
                return local_cli.codex_image(self._local_exe(conf.provider), prompt, out_path, conf.model, **wait)
            self._need_key(conf)
            return http_api.openai_image(conf.base_url, conf.key, conf.model, prompt, out_path,
                                         size=size or conf.size, extra=conf.extra, size_param=conf.size_param, **wait)
        except (http_api.ApiError, local_cli.LocalError) as e:
            raise AiError(str(e)) from None

    def test(self, slot: str, form: dict) -> str:
        """设置页“测试”：文本真发一句短话；图片只验证密钥 / 登录，不出图（出图会扣费）"""
        if slot not in SLOTS:
            raise AiError("参数不对")
        conf = self.resolve(slot, form)
        started = time.time()
        try:
            if slot == "text":
                reply = self.generate_text("只回复两个字：收到", conf=conf)
                return f"连接正常 · {time.time() - started:.1f} 秒 · 回复“{reply[:20]}”"
            if conf.kind == "local":
                ok, message = local_cli.codex_image_ready(self._local_exe(conf.provider))
                if not ok:
                    raise AiError(message)
                return message
            self._need_key(conf)
            if http_api.list_models(conf.base_url, conf.key) is None:
                return "这家没法在不出图的情况下验证密钥，出图时再确认"
            return f"密钥可用 · {time.time() - started:.1f} 秒"
        except http_api.ApiError as e:
            raise AiError(str(e)) from None
