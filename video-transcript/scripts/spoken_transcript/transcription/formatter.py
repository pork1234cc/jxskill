"""纯文本、Markdown 和时间戳逐字稿格式化模块。"""

from __future__ import annotations

from datetime import datetime

from ..models import MediaDescriptor, TranscriptionResult


def format_transcript(
    result: TranscriptionResult,
    output_format: str = "text",
    *,
    media: MediaDescriptor | None = None,
    collected_at: datetime | None = None,
) -> str:
    """将统一逐字稿结果输出为 text、Markdown、timestamps 或 srt。"""

    normalized = output_format.strip().lower()
    if normalized == "text":
        return result.text.strip()
    if normalized in {"markdown", "md"}:
        if media is None:
            raise ValueError("生成 Markdown 逐字稿必须提供媒体元数据")
        return _format_markdown(result, media, collected_at=collected_at)
    if normalized not in {"timestamps", "srt"}:
        raise ValueError(f"不支持的逐字稿格式: {output_format}")
    if not result.segments:
        raise ValueError("ASR 响应没有真实时间戳，无法生成时间戳逐字稿")
    if normalized == "timestamps":
        return "\n".join(
            (
                f"[{_format_time(segment.start_seconds, srt=False)} --> "
                f"{_format_time(segment.end_seconds, srt=False)}] {segment.text}"
            )
            for segment in result.segments
        )
    blocks = [
        "\n".join(
            [
                str(index),
                (
                    f"{_format_time(segment.start_seconds, srt=True)} --> "
                    f"{_format_time(segment.end_seconds, srt=True)}"
                ),
                segment.text,
            ]
        )
        for index, segment in enumerate(result.segments, 1)
    ]
    return "\n\n".join(blocks) + "\n"


def _format_markdown(
    result: TranscriptionResult,
    media: MediaDescriptor,
    *,
    collected_at: datetime | None,
) -> str:
    """生成包含稳定媒体元数据和清洗逐字稿的 Markdown。"""

    title = _single_line(media.title) or f"{media.platform.value} 逐字稿"
    captured_at = collected_at or datetime.now().astimezone()
    duration = media.duration_seconds
    if duration is None:
        duration = result.duration_seconds
    rows = [
        ("采集时间", captured_at.strftime("%Y-%m-%d %H:%M:%S")),
        ("原始链接", media.source_url),
        ("平台", media.platform.value),
        ("作品 ID", media.platform_id),
        ("作者", media.author or "未提供"),
        ("标题/描述", media.title or "未提供"),
        ("时长", _format_duration(duration)),
    ]
    table = ["| 字段 | 内容 |", "|---|---|"]
    table.extend(f"| {_escape_table(key)} | {_escape_table(value)} |" for key, value in rows)
    sections = [
        f"# {title}",
        "## 基础信息\n\n" + "\n".join(table),
        "## 清洗逐字稿\n\n" + result.text.strip(),
    ]
    return "\n\n".join(sections) + "\n"


def _escape_table(value: object) -> str:
    """将任意元数据转换成安全的单行 Markdown 表格内容。"""

    text = _single_line(str(value)).replace("\\", "\\\\")
    return text.replace("|", "\\|")


def _single_line(value: str) -> str:
    """折叠空白，避免标题或表格内容破坏 Markdown 结构。"""

    return " ".join(value.split())


def _format_duration(seconds: float | None) -> str:
    """将时长格式化为 MM:SS，超过一小时则使用 HH:MM:SS。"""

    if seconds is None:
        return "未提供"
    total_seconds = max(0, int(seconds + 0.5))
    hours, remainder = divmod(total_seconds, 3600)
    minutes, whole_seconds = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d}"
    return f"{minutes:02d}:{whole_seconds:02d}"


def _format_time(seconds: float, *, srt: bool) -> str:
    """格式化毫秒精度时间，SRT 使用逗号分隔毫秒。"""

    total_ms = max(0, round(seconds * 1000))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, milliseconds = divmod(remainder, 1000)
    separator = "," if srt else "."
    return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d}{separator}{milliseconds:03d}"
