"""独立的语音服务适配器。凭据由宿主注入，禁止将响应正文直接传给界面。"""

from __future__ import annotations

import base64
import json
import re
import time
import uuid
from urllib.parse import urlsplit

if __package__:
    from .ai_tts import SAMPLE_RATE, SpeechError, Voice
else:
    from ai_tts import SAMPLE_RATE, SpeechError, Voice


def _headers(key: str) -> dict:
    if not key or any(c.isspace() for c in key):
        raise ValueError("请提供有效的 API Key")
    return {"Authorization": f"Bearer {key}"}


def _failure(status) -> SpeechError:
    hint = {401: "鉴权失败", 403: "没有访问权限", 429: "服务限流或额度不足"}.get(
        status, "服务未返回成功结果"
    )
    return SpeechError(f"{hint}，请核实调用记录后再决定是否重试")


def _post(url, headers, body, timeout):
    import requests

    try:
        response = requests.post(
            url, headers=headers, json=body, timeout=timeout, allow_redirects=False
        )
    except requests.RequestException:
        raise SpeechError("语音请求超时或连接失败，请先核实调用结果") from None
    if not 200 <= response.status_code < 300:
        raise _failure(response.status_code)
    return response


class WindowsSpeech:
    """使用已安装的 SAPI 音色，运行时不必联网。可在工作线程调用。"""

    cache_id = "windows-sapi"

    def list_voices(self) -> list[str]:
        return self._call(None, None, 0)

    def speak(self, text: str, voice: Voice, timeout: float) -> bytes:
        if voice.model != "sapi":
            raise ValueError("系统语音请选择 sapi 模型")
        return self._call(text, voice, timeout)

    @staticmethod
    def _call(text, voice, timeout):
        import pythoncom
        import win32com.client

        def render():
            create = win32com.client.Dispatch
            speaker = create("SAPI.SpVoice")
            tokens = speaker.GetVoices()
            if voice is None:
                return [tokens.Item(i).GetDescription() for i in range(tokens.Count)]
            choice = next(
                (
                    tokens.Item(i)
                    for i in range(tokens.Count)
                    if tokens.Item(i).GetDescription() == voice.voice
                ),
                None,
            )
            if choice is None:
                raise ValueError("未安装所选系统音色")
            speaker.Voice = choice
            speaker.Volume = voice.volume
            speaker.Rate = round((voice.rate - 1) * (10 if voice.rate >= 1 else 20))
            stream = create("SAPI.SpMemoryStream")
            fmt = create("SAPI.SpAudioFormat")
            fmt.Type = 26  # SAFT24kHz16BitMono
            stream.Format = fmt
            speaker.AllowAudioOutputFormatChangesOnNextSet = False
            speaker.AudioOutputStream = stream
            speaker.Speak(text, 17)  # 异步合成，始终按纯文本解释
            if not speaker.WaitUntilDone(max(1, round(timeout * 1000))):
                speaker.Speak("", 3)
                raise SpeechError("系统语音合成超时")
            return bytes(stream.GetData())

        # 释放局部 COM 对象后再离开当前线程的 COM 环境。
        initialized = False
        try:
            try:
                pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
                initialized = True
            except pythoncom.com_error as exc:
                if exc.hresult != -2147417850:  # 宿主已选择其他 COM 线程模型时直接沿用
                    raise
            return render()
        except pythoncom.com_error:
            raise SpeechError("无法使用系统语音，请检查 SAPI 和音色安装") from None
        finally:
            if initialized:
                pythoncom.CoUninitialize()


class CompatibleSpeech:
    """兼容 /audio/speech 的服务，须支持返回 24 kHz 单声道 PCM。"""

    def __init__(self, base_url: str, key: str):
        parts = urlsplit(base_url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.query
            or parts.fragment
        ):
            raise ValueError("请提供可信的 HTTPS 接口根地址，不携带凭据或查询参数")
        self._url = base_url.rstrip("/") + "/audio/speech"
        self._headers = _headers(key)
        self.cache_id = self._url

    def speak(self, text: str, voice: Voice, timeout: float) -> bytes:
        if voice.volume != 50:
            raise ValueError("此协议不支持指定音量，请保留默认值 50")
        response = _post(
            self._url,
            self._headers,
            {
                "model": voice.model,
                "voice": voice.voice,
                "speed": voice.rate,
                "input": text,
                "response_format": "pcm",
            },
            timeout,
        )
        mime = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
        if mime not in {"audio/pcm", "audio/x-pcm", "application/octet-stream"}:
            raise SpeechError("语音接口没有返回原始 PCM，请核对兼容接口")
        return response.content


class CosyVoice:
    """每次合成使用独立连接。仅在显式调用 create_voice 时发送参考音频。"""

    def __init__(self, workspace: str, key: str, region: str = "cn-beijing"):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,62}", workspace):
            raise ValueError("业务空间 ID 无效")
        if region not in {"cn-beijing", "ap-southeast-1"}:
            raise ValueError("不支持该地域")
        self._host = f"{workspace}.{region}.maas.aliyuncs.com"
        self._headers = _headers(key)
        self.cache_id = "cosyvoice:" + self._host

    def speak(self, text: str, voice: Voice, timeout: float) -> bytes:
        import websocket

        custom = voice.voice.startswith(voice.model + "-")
        if not voice.model.startswith("cosyvoice-") or (
            (
                voice.voice.startswith("cosyvoice-")
                or voice.model.startswith("cosyvoice-v3.5-")
            )
            and not custom
        ):
            raise ValueError("请核对目标模型和音色，复刻音色必须匹配模型")
        task_id = uuid.uuid4().hex
        deadline = time.monotonic() + timeout
        ws = None

        def send(action, payload):
            header = {"task_id": task_id, "action": action, "streaming": "duplex"}
            ws.send(
                json.dumps({"header": header, "payload": payload}, ensure_ascii=False)
            )

        try:
            ws = websocket.create_connection(
                f"wss://{self._host}/api-ws/v1/inference",
                header=self._headers,
                timeout=timeout,
                redirect_limit=0,
            )
            send(
                "run-task",
                {
                    "task_group": "audio",
                    "task": "tts",
                    "function": "SpeechSynthesizer",
                    "model": voice.model,
                    "parameters": {
                        "text_type": "PlainText",
                        "voice": voice.voice,
                        "format": "pcm",
                        "sample_rate": SAMPLE_RATE,
                        "volume": voice.volume,
                        "rate": voice.rate,
                        "pitch": 1,
                        "enable_ssml": False,
                    },
                    "input": {},
                },
            )
            frames = []
            started = False
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise SpeechError("语音合成超时，请先核实调用结果")
                ws.settimeout(remaining)
                data = ws.recv()
                if isinstance(data, bytes):
                    if not started:
                        raise SpeechError("音频到达顺序异常")
                    frames.append(data)
                    continue
                if not data:
                    raise SpeechError("连接提前结束，音频不完整")
                header = json.loads(data)["header"]
                if header.get("task_id") != task_id:
                    raise SpeechError("收到其他任务的响应")
                event = header["event"]
                if event == "task-failed":
                    raise SpeechError("合成失败，请检查模型、音色、权限和额度")
                if event == "task-started" and not started:
                    started = True
                    send("continue-task", {"input": {"text": text}})
                    send("finish-task", {"input": {}})
                elif event == "task-finished" and started:
                    return b"".join(frames)
                elif event != "result-generated" or not started:
                    raise SpeechError("收到意外的语音事件")
        except (OSError, websocket.WebSocketException) as exc:
            raise _failure(getattr(exc, "status_code", None)) from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise SpeechError("语音服务响应格式异常") from None
        finally:
            if ws is not None:
                ws.shutdown()

    def _voice_request(self, action, **fields):
        response = _post(
            f"https://{self._host}/api/v1/services/audio/tts/customization",
            self._headers,
            {"model": "voice-enrollment", "input": {"action": action, **fields}},
            120,
        )
        try:
            output = response.json()["output"]
        except (KeyError, TypeError, ValueError):
            raise SpeechError("音色接口未返回有效结果") from None
        if not isinstance(output, dict):
            raise SpeechError("音色响应格式异常")
        return output

    def create_voice(
        self, sample: bytes, model: str, prefix: str, *, authorized: bool = False
    ) -> str:
        """仅接收本人或明确获授权的 WAV 录音，不自动轮询或重试。"""
        if authorized is not True:
            raise PermissionError("需先确认音色使用权及上传授权")
        if not re.fullmatch(r"[A-Za-z0-9]{1,10}", prefix) or not model.startswith(
            "cosyvoice-"
        ):
            raise ValueError("请核对模型与音色前缀")
        if len(sample) <= 44 or sample[:4] != b"RIFF" or sample[8:12] != b"WAVE":
            raise ValueError("请提供有效的 WAV 音频")
        audio = "data:audio/wav;base64," + base64.b64encode(sample).decode("ascii")
        result = self._voice_request(
            "create_voice", target_model=model, prefix=prefix, audio=audio
        )
        voice_id = result.get("voice_id")
        if not isinstance(voice_id, str) or not voice_id.strip():
            raise SpeechError("未获得音色标识，请先核对服务端记录")
        return voice_id

    def voice_status(self, voice_id: str) -> str:
        if not voice_id.strip():
            raise ValueError("请指定音色标识")
        status = self._voice_request("query_voice", voice_id=voice_id).get("status")
        if not isinstance(status, str) or not status:
            raise SpeechError("未取得音色状态")
        return status

    def list_voices(self, page: int = 0, size: int = 10) -> list[dict]:
        if (
            type(page) is not int
            or page < 0
            or type(size) is not int
            or not 1 <= size <= 100
        ):
            raise ValueError("请检查音色分页参数")
        entries = self._voice_request(
            "list_voice", page_index=page, page_size=size
        ).get("voice_list")
        if not isinstance(entries, list) or any(
            not isinstance(row, dict) for row in entries
        ):
            raise SpeechError("未取得音色列表")
        return [
            {k: row.get(k) for k in ("voice_id", "target_model", "status")}
            for row in entries
        ]
