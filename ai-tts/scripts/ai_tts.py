"""通用纯文本语音合成。引擎返回单声道、24 kHz、16 位小端有符号 PCM。"""

from __future__ import annotations

import hashlib
import io
import json
import math
import tempfile
import threading
import wave
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

SAMPLE_RATE = 24000


class SpeechError(RuntimeError):
    """合成失败或请求预算不足。"""


@dataclass(frozen=True)
class Voice:
    model: str
    voice: str
    rate: float = 1.0
    volume: int = 50

    def __post_init__(self):
        for value in (self.model, self.voice):
            if (
                not isinstance(value, str)
                or not value.strip()
                or value != value.strip()
            ):
                raise ValueError("请提供有效的模型和音色标识")
        if type(self.rate) not in (int, float) or not 0.5 <= self.rate <= 2:
            raise ValueError("语速应在 0.5 到 2 之间")
        object.__setattr__(self, "rate", float(self.rate))
        if type(self.volume) is not int or not 0 <= self.volume <= 100:
            raise ValueError("音量应为 0 到 100 的整数")


class Engine(Protocol):
    cache_id: str

    def speak(self, text: str, voice: Voice, timeout: float) -> bytes: ...


@dataclass(frozen=True)
class Plan:
    segments: int
    requests: int
    characters: int


def split_text(text: str, limit: int = 300) -> list[str]:
    """优先在句末、分句或空白处切分，超长无标点内容按字符切分。"""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("合成文本不能为空")
    if type(limit) is not int or limit < 1:
        raise ValueError("每段字数必须是正整数")
    text = text.strip()
    parts = []
    start = 0
    while start < len(text):
        end = min(len(text), start + limit)
        if end < len(text):
            for marks in ("\n。！？!?；;", "，、, \t"):
                cut = max(text.rfind(c, start, end) for c in marks)
                if cut >= start:
                    end = cut + 1
                    break
        piece = text[start:end].strip()
        if piece:
            parts.append(piece)
        start = end
    return parts


def _wav(pcm: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setparams((1, 2, SAMPLE_RATE, 0, "NONE", "not compressed"))
        f.writeframes(pcm)
    return buf.getvalue()


def _write(path: Path, data: bytes, *, replace: bool):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        ready = Path(tmp) / "audio"
        ready.write_bytes(data)
        if replace:
            ready.replace(path)
        else:
            # 原子创建，多个调用者同时输出到同一路径时也不覆盖已有成果。
            path.hardlink_to(ready)


class Speech:
    def __init__(
        self,
        engine: Engine,
        *,
        cache_dir: str | Path | None = None,
        limit: int = 300,
        timeout: float = 120,
    ):
        if not isinstance(engine.cache_id, str) or not engine.cache_id.strip():
            raise ValueError("请设置不含凭据的引擎缓存标识")
        if (
            type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ValueError("超时必须是正有限数")
        self.engine = engine
        self.cache_dir = Path(cache_dir) if cache_dir is not None else None
        self.limit = limit
        self.timeout = timeout
        self._lock = threading.Lock()

    def _parts(self, text, voice):
        for part in split_text(text, self.limit):
            raw = json.dumps(
                [1, self.engine.cache_id, asdict(voice), part],
                ensure_ascii=False,
                sort_keys=True,
            )
            yield hashlib.sha256(raw.encode()).hexdigest(), part

    def _cached(self, key):
        if self.cache_dir is None:
            return None
        try:
            raw = (self.cache_dir / (key + ".pcm")).read_bytes()
        except FileNotFoundError:
            return None
        pcm = raw[32:]
        if not pcm or len(pcm) % 2 or hashlib.sha256(pcm).digest() != raw[:32]:
            raise SpeechError("缓存损坏，请核查缓存或指定新目录后重新预估")
        return pcm

    def plan(self, text: str, voice: Voice) -> Plan:
        """本地预估，只统计未缓存的不同片段及其字符数。"""
        parts = list(self._parts(text, voice))
        missing = [s for key, s in dict(parts).items() if self._cached(key) is None]
        return Plan(len(parts), len(missing), sum(map(len, missing)))

    def synthesize(
        self,
        text: str,
        voice: Voice,
        *,
        max_requests: int | None = None,
        progress: Callable[[int, int], None] | None = None,
    ) -> bytes:
        if max_requests is not None and (
            type(max_requests) is not int or max_requests < 0
        ):
            raise ValueError("请求预算必须是非负整数")
        parts = list(self._parts(text, voice))
        with self._lock:
            audio = {key: self._cached(key) for key in dict(parts)}
            count = sum(value is None for value in audio.values())
            if max_requests is not None and count > max_requests:
                raise SpeechError(f"需要 {count} 次请求，超过预算，尚未调用")
            for i, (key, part) in enumerate(parts, 1):
                if audio[key] is None:
                    pcm = self.engine.speak(part, voice, self.timeout)
                    if (
                        not isinstance(pcm, bytes)
                        or not pcm
                        or len(pcm) % 2
                        or pcm.startswith((b"RIFF", b"ID3", b"OggS", b"fLaC"))
                    ):
                        raise SpeechError(f"第 {i} 段没有返回有效的原始 PCM")
                    audio[key] = pcm
                    if self.cache_dir is not None:
                        _write(
                            self.cache_dir / (key + ".pcm"),
                            hashlib.sha256(pcm).digest() + pcm,
                            replace=True,
                        )
                if progress:
                    progress(i, len(parts))
            return _wav(b"".join(audio[key] for key, _ in parts))

    def preview(self, text: str, voice: Voice) -> bytes:
        """试听由调用方指定短句，最多一次合成。"""
        if len(split_text(text, self.limit)) != 1:
            raise ValueError("试听请提供一段以内的短句")
        return self.synthesize(text, voice, max_requests=1)

    def save(
        self,
        text: str,
        voice: Voice,
        path: str | Path,
        *,
        max_requests: int | None = None,
    ) -> Path:
        target = Path(path)
        if target.suffix.lower() != ".wav":
            raise ValueError("请指定 WAV 文件路径")
        if target.exists():
            raise FileExistsError(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        data = self.synthesize(text, voice, max_requests=max_requests)
        _write(target, data, replace=False)
        return target
