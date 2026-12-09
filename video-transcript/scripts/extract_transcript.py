"""三平台口播逐字稿提取命令行入口。"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from spoken_transcript.errors import MissingTimestampsError, TranscriptError
from spoken_transcript.input_parser import extract_first_url
from spoken_transcript.records import TRANSCRIPT_SCHEMA, LocalRecordStore, transcript_fields
from spoken_transcript.workflow import TranscriptJobResult, run_transcript_job

WorkflowRunner = Callable[..., TranscriptJobResult]


@dataclass(frozen=True, slots=True)
class BatchItem:
    """批量文件中等待处理的一条非重复输入。"""

    line_number: int
    input_text: str


@dataclass(frozen=True, slots=True)
class BatchInputs:
    """批量文件解析结果及汇总数据。"""

    items: tuple[BatchItem, ...]
    total_lines: int
    valid_link_count: int
    duplicate_count: int


def _configure_console_encoding() -> None:
    """在 Windows 命令行中优先使用 UTF-8 输出。"""

    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except (AttributeError, OSError):
        pass


def _load_local_environment() -> None:
    """从当前目录或 Skill 根目录读取首个 `.env`，且不覆盖进程变量。"""

    candidates = [
        Path.cwd() / ".env",
        Path(__file__).resolve().parents[1] / ".env",
    ]
    visited: set[Path] = set()
    for candidate in candidates:
        resolved = candidate.resolve()
        if resolved in visited:
            continue
        visited.add(resolved)
        if not resolved.is_file():
            continue
        for line in resolved.read_text(encoding="utf-8-sig").splitlines():
            normalized = line.strip()
            if normalized.startswith("export "):
                normalized = normalized[7:].strip()
            if not normalized or normalized.startswith("#") or "=" not in normalized:
                continue
            key, value = normalized.split("=", 1)
            key = key.strip()
            if key and key not in os.environ:
                os.environ[key] = value.strip().strip('"').strip("'")
        return


def build_parser() -> argparse.ArgumentParser:
    """创建命令行参数解析器。"""

    parser = argparse.ArgumentParser(description="提取抖音、视频号或小红书视频逐字稿")
    input_group = parser.add_mutually_exclusive_group()
    input_group.add_argument("--input", help="分享文案或视频链接；省略时从 stdin 读取")
    input_group.add_argument(
        "--batch-file",
        type=Path,
        help="UTF-8 Markdown 或纯文本批量文件，每个非空行包含一个链接",
    )
    parser.add_argument("--output", type=Path, help="UTF-8 逐字稿输出路径")
    parser.add_argument(
        "--format",
        choices=("text", "markdown", "timestamps", "srt"),
        default=os.environ.get("TRANSCRIPT_OUTPUT_FORMAT", "markdown").strip().lower()
        or "markdown",
        help="输出格式，默认使用 markdown",
    )
    # 兼容旧命令，已不再写飞书
    parser.add_argument("--no-feishu", action="store_true", help=argparse.SUPPRESS)
    return parser


def _input_text(args: argparse.Namespace, parser: argparse.ArgumentParser) -> str:
    """优先使用参数，否则从非交互 stdin 读取。"""

    if args.input is not None:
        return str(args.input)
    if not sys.stdin.isatty():
        return sys.stdin.read()
    parser.error("必须提供 --input，或通过 stdin 传入分享文案")
    raise AssertionError("argparse.error 应终止执行")


def _write_output(path: Path, text: str) -> None:
    """以 UTF-8 临时文件原子替换目标逐字稿。"""

    path.parent.mkdir(parents=True, exist_ok=True)
    partial_path = path.with_name(f"{path.name}.part")
    try:
        partial_path.write_text(text, encoding="utf-8")
        partial_path.replace(path)
    except OSError:
        try:
            partial_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _read_batch_inputs(path: Path) -> BatchInputs:
    """按行读取批量文件，并按首次出现的规范化 URL 去重。"""

    if path.suffix.lower() not in {".md", ".txt"}:
        raise ValueError("批量文件仅支持 .md 或 .txt")

    lines = path.read_text(encoding="utf-8-sig").splitlines()
    items: list[BatchItem] = []
    seen_urls: set[str] = set()
    valid_link_count = 0
    duplicate_count = 0
    for line_number, line in enumerate(lines, start=1):
        input_text = line.strip()
        if not input_text:
            continue
        try:
            normalized_url = extract_first_url(input_text)
        except TranscriptError:
            items.append(BatchItem(line_number=line_number, input_text=input_text))
            continue
        if normalized_url in seen_urls:
            duplicate_count += 1
            continue
        seen_urls.add(normalized_url)
        valid_link_count += 1
        items.append(BatchItem(line_number=line_number, input_text=input_text))

    if not items:
        raise ValueError("批量文件中没有可处理的非空行")
    return BatchInputs(
        items=tuple(items),
        total_lines=len(lines),
        valid_link_count=valid_link_count,
        duplicate_count=duplicate_count,
    )


def _batch_output_directory(requested_path: Path | None) -> Path:
    """解析批量输出目录，并拒绝显式文件路径。"""

    output_dir = requested_path or Path("output")
    if output_dir.exists() and not output_dir.is_dir():
        raise ValueError("批量模式的 --output 必须是目录")
    if not output_dir.exists() and output_dir.suffix:
        raise ValueError("批量模式的 --output 必须是目录")
    return output_dir


def _avoid_output_collision(path: Path) -> Path:
    """为批量任务选择尚未存在的文件名，避免同秒同前缀覆盖。"""

    if not path.exists():
        return path
    index = 2
    while True:
        candidate = path.with_name(f"{path.stem}_{index}{path.suffix}")
        if not candidate.exists():
            return candidate
        index += 1


def _resolve_output_path(
    requested_path: Path,
    result: TranscriptJobResult,
    *,
    output_format: str,
    collected_at: datetime,
) -> Path:
    """将输出目录转换为“前 8 个有效文字_采集时间”文件路径。"""

    if requested_path.exists() and not requested_path.is_dir():
        return requested_path
    if not requested_path.exists() and requested_path.suffix:
        return requested_path

    prefix = "".join(
        character
        for character in result.transcription.text
        if character.isalnum()
    )[:8]
    if not prefix:
        prefix = "逐字稿"
    suffix_by_format = {
        "markdown": ".md",
        "srt": ".srt",
        "text": ".txt",
        "timestamps": ".txt",
    }
    timestamp = collected_at.strftime("%Y%m%d_%H%M%S")
    return requested_path / f"{prefix}_{timestamp}{suffix_by_format[output_format]}"


def _print_metadata(result: TranscriptJobResult) -> None:
    """只向 stderr 输出不含 URL、Token 或密钥的任务摘要。"""

    fields = [
        f"平台: {result.media.platform.value}",
        f"作品 ID: {result.media.platform_id}",
    ]
    if result.media.title:
        fields.append(f"标题: {result.media.title}")
    if result.media.author:
        fields.append(f"作者: {result.media.author}")
    print(" | ".join(fields), file=sys.stderr)


def _run_single_input(
    input_text: str,
    *,
    output_format: str,
    output_path: Path | None,
    workflow_runner: WorkflowRunner,
    avoid_output_collision: bool = False,
) -> None:
    """执行一条输入，保存逐字稿并在同目录追加本地记录。"""

    collected_at = datetime.now().astimezone()
    try:
        result = workflow_runner(input_text, output_format=output_format)
    except MissingTimestampsError as error:
        # 付费步骤已完成：先保留纯文本逐字稿，再把错误交给上层报告
        _keep_plain_text(
            error,
            output_path=output_path,
            collected_at=collected_at,
            avoid_output_collision=avoid_output_collision,
        )
        raise
    _print_metadata(result)
    if output_path is None:
        print(result.rendered_text)
        return
    resolved_output_path = _resolve_output_path(
        output_path,
        result,
        output_format=output_format,
        collected_at=collected_at,
    )
    if avoid_output_collision:
        resolved_output_path = _avoid_output_collision(resolved_output_path)
    _save_transcript(resolved_output_path, result, collected_at)


def _keep_plain_text(
    error: MissingTimestampsError,
    *,
    output_path: Path | None,
    collected_at: datetime,
    avoid_output_collision: bool,
) -> None:
    """缺时间戳时把纯文本逐字稿保存为同目录的“原名_纯文本.txt”，或打印到 stdout。"""

    result = error.result
    if not isinstance(result, TranscriptJobResult):
        return
    _print_metadata(result)
    if output_path is None:
        print(result.rendered_text)
        return
    base_path = _resolve_output_path(
        output_path,
        result,
        output_format="text",
        collected_at=collected_at,
    )
    plain_path = base_path.with_name(f"{base_path.stem}_纯文本.txt")
    if avoid_output_collision:
        plain_path = _avoid_output_collision(plain_path)
    _save_transcript(plain_path, result, collected_at)


def _save_transcript(path: Path, result: TranscriptJobResult, collected_at: datetime) -> None:
    """保存逐字稿后追加本地记录；记录写入失败只警告，不让已保存的付费结果变成失败。"""

    _write_output(path, result.rendered_text)
    print(f"逐字稿已保存: {path}", file=sys.stderr)
    try:
        LocalRecordStore(path.parent, TRANSCRIPT_SCHEMA).append(
            transcript_fields(result, collected_at),
            updated_at=collected_at,
        )
    except (ValueError, OSError) as error:
        print(f"警告: 逐字稿已保存，结构化记录未写入：{error}", file=sys.stderr)


def _run_batch(
    batch_path: Path,
    *,
    output_format: str,
    output_path: Path | None,
    workflow_runner: WorkflowRunner,
) -> int:
    """按文件顺序执行批量任务，单条失败后继续处理。"""

    batch_inputs = _read_batch_inputs(batch_path)
    output_dir = _batch_output_directory(output_path)
    success_count = 0
    failure_count = 0
    item_count = len(batch_inputs.items)
    for position, item in enumerate(batch_inputs.items, start=1):
        print(f"[{position}/{item_count}] 开始处理第 {item.line_number} 行", file=sys.stderr)
        try:
            _run_single_input(
                item.input_text,
                output_format=output_format,
                output_path=output_dir,
                workflow_runner=workflow_runner,
                avoid_output_collision=True,
            )
        except (TranscriptError, ValueError, OSError) as error:
            failure_count += 1
            print(f"第 {item.line_number} 行失败: {error}", file=sys.stderr)
            continue
        success_count += 1

    print(
        "批量任务完成 | "
        f"总行数: {batch_inputs.total_lines} | "
        f"有效链接: {batch_inputs.valid_link_count} | "
        f"重复跳过: {batch_inputs.duplicate_count} | "
        f"成功: {success_count} | "
        f"失败: {failure_count}",
        file=sys.stderr,
    )
    return 1 if failure_count else 0


def main(
    argv: Sequence[str] | None = None,
    *,
    workflow_runner: WorkflowRunner = run_transcript_job,
) -> int:
    """运行三平台逐字稿提取命令。"""

    _configure_console_encoding()
    _load_local_environment()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.batch_file is not None:
            return _run_batch(
                args.batch_file,
                output_format=args.format,
                output_path=args.output,
                workflow_runner=workflow_runner,
            )
        _run_single_input(
            _input_text(args, parser),
            output_format=args.format,
            output_path=args.output,
            workflow_runner=workflow_runner,
        )
    except (TranscriptError, ValueError, OSError) as error:
        print(f"错误: {error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("错误: 用户已取消任务", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
