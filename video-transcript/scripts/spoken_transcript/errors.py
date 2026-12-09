"""输入、供应商、媒体处理、语音识别和外部写入错误类型。"""

from __future__ import annotations


class TranscriptError(Exception):
    """逐字稿提取流程的公共异常基类。"""


class InvalidInputError(TranscriptError):
    """输入为空、链接无效或平台不支持。"""


class UnsupportedContentError(TranscriptError):
    """内容类型不在当前 Skill 支持范围内。"""


class ContentUnavailableError(TranscriptError):
    """内容私密、删除、受地区限制或不可访问。"""


class ProviderError(TranscriptError):
    """媒体解析供应商返回错误。"""


class ProviderAuthError(ProviderError):
    """供应商鉴权失败。"""


class ProviderBalanceError(ProviderError):
    """供应商账户余额不足。"""


class ProviderTransientError(ProviderError):
    """可以有限重试的供应商临时错误。"""


class MediaDownloadError(TranscriptError):
    """媒体下载、重定向或大小校验失败。"""


class MediaDecryptError(TranscriptError):
    """视频号媒体解密或格式验证失败。"""


class AudioExtractError(TranscriptError):
    """FFmpeg 音频提取失败。"""


class TranscriptionError(TranscriptError):
    """Qwen ASR 请求或响应解析失败。"""


class MissingTimestampsError(TranscriptionError):
    """ASR 未返回真实时间戳，无法生成 timestamps 或 srt。

    `result` 携带已完成的纯文本任务结果，调用方应先保存它再报告错误，避免付费结果丢失。
    """

    def __init__(self, message: str, result: object) -> None:
        super().__init__(message)
        self.result = result


class CleanupError(TranscriptError):
    """任务临时文件清理失败。"""


def is_retryable_error(error: BaseException) -> bool:
    """返回异常是否允许触发供应商有限重试。"""

    return isinstance(error, ProviderTransientError)
