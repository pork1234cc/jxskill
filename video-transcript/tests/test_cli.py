"""逐字稿命令行入口测试。"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from extract_transcript import build_parser, main
from spoken_transcript.errors import FeishuWriteError, InvalidInputError
from spoken_transcript.models import MediaDescriptor, Platform, TranscriptionResult
from spoken_transcript.workflow import TranscriptJobResult


def job_result(text: str = "CLI 逐字稿") -> TranscriptJobResult:
    """构造不含敏感字段的命令行测试结果。"""

    media = MediaDescriptor(
        provider="fake",
        platform=Platform.DOUYIN,
        source_url="https://v.douyin.com/test/",
        platform_id="test-id",
        download_url="https://cdn.example/video.mp4",
        title="测试标题",
        author="测试作者",
    )
    transcription = TranscriptionResult(
        provider="fake-asr",
        model="test-model",
        language="zh",
        text=text,
    )
    return TranscriptJobResult(media, transcription, text)


def test_parser_uses_markdown_format_by_default(monkeypatch: object) -> None:
    """未配置输出格式时应默认生成适合归档的 Markdown。"""

    monkeypatch.delenv("TRANSCRIPT_OUTPUT_FORMAT", raising=False)  # type: ignore[attr-defined]

    args = build_parser().parse_args(["--input", "https://v.douyin.com/test/"])

    assert args.format == "markdown"


def test_main_writes_utf8_output_and_passes_format(tmp_path: Path, capsys: object) -> None:
    """指定输出时应写入 UTF-8 文件并把格式传给工作流。"""

    output_path = tmp_path / "逐字稿.txt"
    calls: list[tuple[str, str]] = []

    def fake_runner(input_text: str, *, output_format: str) -> TranscriptJobResult:
        calls.append((input_text, output_format))
        return job_result("中文逐字稿")

    exit_code = main(
        [
            "--input",
            "分享 https://v.douyin.com/test/",
            "--format",
            "text",
            "--output",
            str(output_path),
            "--no-feishu",
        ],
        workflow_runner=fake_runner,
    )

    assert exit_code == 0
    assert calls == [("分享 https://v.douyin.com/test/", "text")]
    assert output_path.read_text(encoding="utf-8") == "中文逐字稿"
    assert not output_path.with_name("逐字稿.txt.part").exists()
    assert "test-id" in capsys.readouterr().err  # type: ignore[attr-defined]


def test_main_prints_transcript_when_output_is_omitted(capsys: object) -> None:
    """未指定文件时将逐字稿写到 stdout。"""

    exit_code = main(
        ["--input", "https://v.douyin.com/test/", "--no-feishu"],
        workflow_runner=lambda _text, **_kwargs: job_result(),
    )

    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert exit_code == 0
    assert captured.out == "CLI 逐字稿\n"
    assert "douyin" in captured.err


def test_main_accepts_markdown_output(tmp_path: Path) -> None:
    """CLI 应接受 markdown 格式并将 UTF-8 内容写入 .md 文件。"""

    output_path = tmp_path / "逐字稿.md"
    calls: list[str] = []

    def fake_runner(_input_text: str, *, output_format: str) -> TranscriptJobResult:
        calls.append(output_format)
        return job_result("# 测试标题\n\n## 清洗逐字稿\n\n中文逐字稿\n")

    exit_code = main(
        [
            "--input",
            "https://v.douyin.com/test/",
            "--format",
            "markdown",
            "--output",
            str(output_path),
            "--no-feishu",
        ],
        workflow_runner=fake_runner,
    )

    assert exit_code == 0
    assert calls == ["markdown"]
    assert output_path.read_text(encoding="utf-8").startswith("# 测试标题")


def test_main_generates_clear_markdown_filename_for_output_directory(
    tmp_path: Path,
    capsys: object,
) -> None:
    """输出目录应使用逐字稿前 8 个有效文字和采集时间生成 Markdown 文件名。"""

    output_dir = tmp_path / "output"

    def fake_runner(_input_text: str, *, output_format: str) -> TranscriptJobResult:
        result = job_result(" 很多人吃苹果，都错了！")
        return TranscriptJobResult(
            result.media,
            result.transcription,
            "# 测试标题\n\n## 清洗逐字稿\n\n很多人吃苹果，都错了！\n",
        )

    exit_code = main(
        [
            "--input",
            "https://v.douyin.com/test/",
            "--format",
            "markdown",
            "--output",
            str(output_dir),
            "--no-feishu",
        ],
        workflow_runner=fake_runner,
    )

    files = list(output_dir.glob("*.md"))
    assert exit_code == 0
    assert len(files) == 1
    assert re.fullmatch(r"很多人吃苹果都错_\d{8}_\d{6}\.md", files[0].name)
    assert files[0].read_text(encoding="utf-8").startswith("# 测试标题")
    assert str(files[0]) in capsys.readouterr().err  # type: ignore[attr-defined]


def test_main_reads_input_from_stdin(monkeypatch: object) -> None:
    """省略 --input 时允许 Skill 通过 stdin 传递完整分享文案。"""

    class FakeStdin:
        def isatty(self) -> bool:
            return False

        def read(self) -> str:
            return "stdin https://v.douyin.com/test/"

    monkeypatch.setattr("sys.stdin", FakeStdin())  # type: ignore[attr-defined]
    received: list[str] = []

    def fake_runner(input_text: str, **_kwargs: object) -> TranscriptJobResult:
        received.append(input_text)
        return job_result()

    assert main(["--no-feishu"], workflow_runner=fake_runner) == 0
    assert received == ["stdin https://v.douyin.com/test/"]


def test_main_returns_one_for_domain_error(capsys: object) -> None:
    """领域错误应简洁输出，不暴露 traceback。"""

    def failing_runner(_input: str, **_kwargs: object) -> TranscriptJobResult:
        raise InvalidInputError("链接无效")

    exit_code = main(
        ["--input", "invalid"],
        workflow_runner=failing_runner,
    )

    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert exit_code == 1
    assert captured.out == ""
    assert captured.err == "错误: 链接无效\n"
    assert "Traceback" not in captured.err


def test_main_writes_to_feishu_by_default(capsys: object) -> None:
    """未指定开关时应默认调用飞书写入器。"""

    calls: list[tuple[TranscriptJobResult, datetime]] = []

    def fake_feishu_writer(
        result: TranscriptJobResult,
        *,
        collected_at: datetime,
    ) -> str:
        calls.append((result, collected_at))
        return "rec-test"

    exit_code = main(
        ["--input", "https://v.douyin.com/test/"],
        workflow_runner=lambda _text, **_kwargs: job_result(),
        feishu_writer=fake_feishu_writer,
    )

    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert exit_code == 0
    assert len(calls) == 1
    assert calls[0][0].transcription.text == "CLI 逐字稿"
    assert calls[0][1].tzinfo is not None
    assert "飞书多维表格写入成功" in captured.err


def test_main_keeps_explicit_feishu_flag_compatible() -> None:
    """保留 --feishu 参数以兼容已有命令。"""

    calls: list[TranscriptJobResult] = []

    def fake_writer(result: TranscriptJobResult, **_kwargs: object) -> str:
        calls.append(result)
        return "rec-compatible"

    assert (
        main(
            ["--input", "https://v.douyin.com/test/", "--feishu"],
            workflow_runner=lambda _text, **_kwargs: job_result(),
            feishu_writer=fake_writer,
        )
        == 0
    )
    assert len(calls) == 1


def test_main_does_not_write_to_feishu_with_no_feishu_flag() -> None:
    """显式传入 --no-feishu 时不得产生外部写入。"""

    def unexpected_writer(_result: TranscriptJobResult, **_kwargs: object) -> str:
        raise AssertionError("不应调用飞书写入器")

    assert (
        main(
            ["--input", "https://v.douyin.com/test/", "--no-feishu"],
            workflow_runner=lambda _text, **_kwargs: job_result(),
            feishu_writer=unexpected_writer,
        )
        == 0
    )


def test_main_keeps_local_output_when_feishu_write_fails(
    tmp_path: Path,
    capsys: object,
) -> None:
    """飞书写入失败时应保留已经成功保存的本地逐字稿。"""

    output_path = tmp_path / "逐字稿.txt"

    def failing_writer(_result: TranscriptJobResult, **_kwargs: object) -> str:
        raise FeishuWriteError("飞书字段类型不兼容")

    exit_code = main(
        [
            "--input",
            "https://v.douyin.com/test/",
            "--output",
            str(output_path),
        ],
        workflow_runner=lambda _text, **_kwargs: job_result("已保存文案"),
        feishu_writer=failing_writer,
    )

    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert exit_code == 1
    assert output_path.read_text(encoding="utf-8") == "已保存文案"
    assert "逐字稿已保存" in captured.err
    assert "错误: 飞书字段类型不兼容" in captured.err


def test_main_runs_batch_file_in_order_and_deduplicates_urls(
    tmp_path: Path,
    capsys: object,
) -> None:
    """批量文件应按首次出现顺序串行处理，并跳过规范化后的重复链接。"""

    batch_path = tmp_path / "链接.md"
    batch_path.write_text(
        "\n".join(
            [
                "https://v.douyin.com/first/",
                "",
                "重复链接：https://v.douyin.com/first/，",
                "https://xhslink.com/o/second",
            ]
        ),
        encoding="utf-8",
    )
    output_dir = tmp_path / "output"
    workflow_calls: list[str] = []
    feishu_calls: list[str] = []

    def fake_runner(input_text: str, *, output_format: str) -> TranscriptJobResult:
        workflow_calls.append(input_text)
        return job_result(f"第{len(workflow_calls)}条批量文案")

    def fake_writer(result: TranscriptJobResult, **_kwargs: object) -> str:
        feishu_calls.append(result.transcription.text)
        return f"record-{len(feishu_calls)}"

    exit_code = main(
        [
            "--batch-file",
            str(batch_path),
            "--format",
            "markdown",
            "--output",
            str(output_dir),
        ],
        workflow_runner=fake_runner,
        feishu_writer=fake_writer,
    )

    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert exit_code == 0
    assert workflow_calls == [
        "https://v.douyin.com/first/",
        "https://xhslink.com/o/second",
    ]
    assert feishu_calls == ["第1条批量文案", "第2条批量文案"]
    assert len(list(output_dir.glob("*.md"))) == 2
    assert "总行数: 4" in captured.err
    assert "有效链接: 2" in captured.err
    assert "重复跳过: 1" in captured.err
    assert "成功: 2" in captured.err
    assert "失败: 0" in captured.err


def test_main_continues_batch_after_one_item_fails(
    tmp_path: Path,
    capsys: object,
    monkeypatch: object,
) -> None:
    """批量任务中的单条失败不应阻止后续链接继续处理。"""

    monkeypatch.delenv("TRANSCRIPT_OUTPUT_FORMAT", raising=False)  # type: ignore[attr-defined]
    monkeypatch.setattr(  # type: ignore[attr-defined]
        "extract_transcript._load_local_environment",
        lambda: None,
    )
    batch_path = tmp_path / "链接.txt"
    batch_path.write_text(
        "\n".join(
            [
                "https://v.douyin.com/first/",
                "https://v.douyin.com/failing/",
                "https://v.douyin.com/third/",
            ]
        ),
        encoding="utf-8",
    )
    workflow_calls: list[str] = []

    def fake_runner(input_text: str, *, output_format: str) -> TranscriptJobResult:
        workflow_calls.append(input_text)
        if "failing" in input_text:
            raise InvalidInputError("模拟单条失败")
        return job_result(f"成功文案{len(workflow_calls)}")

    exit_code = main(
        [
            "--batch-file",
            str(batch_path),
            "--output",
            str(tmp_path / "output"),
            "--no-feishu",
        ],
        workflow_runner=fake_runner,
    )

    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert exit_code == 1
    assert workflow_calls == [
        "https://v.douyin.com/first/",
        "https://v.douyin.com/failing/",
        "https://v.douyin.com/third/",
    ]
    assert len(list((tmp_path / "output").glob("*.md"))) == 2
    assert "第 2 行失败: 模拟单条失败" in captured.err
    assert "成功: 2" in captured.err
    assert "失败: 1" in captured.err


def test_main_uses_default_output_directory_for_batch(
    tmp_path: Path,
    monkeypatch: object,
) -> None:
    """批量模式省略输出参数时应将每条结果保存到当前目录的 output。"""

    monkeypatch.delenv("TRANSCRIPT_OUTPUT_FORMAT", raising=False)  # type: ignore[attr-defined]
    monkeypatch.setattr(  # type: ignore[attr-defined]
        "extract_transcript._load_local_environment",
        lambda: None,
    )
    monkeypatch.chdir(tmp_path)  # type: ignore[attr-defined]
    batch_path = tmp_path / "链接.txt"
    batch_path.write_text("https://v.douyin.com/test/\n", encoding="utf-8")

    exit_code = main(
        ["--batch-file", str(batch_path), "--no-feishu"],
        workflow_runner=lambda _text, **_kwargs: job_result("默认目录文案"),
    )

    assert exit_code == 0
    assert len(list((tmp_path / "output").glob("*.md"))) == 1


def test_main_rejects_unsupported_batch_file_extension(
    tmp_path: Path,
    capsys: object,
) -> None:
    """批量输入仅接受 Markdown 或纯文本文件。"""

    batch_path = tmp_path / "链接.csv"
    batch_path.write_text("https://v.douyin.com/test/\n", encoding="utf-8")

    exit_code = main(["--batch-file", str(batch_path), "--no-feishu"])

    assert exit_code == 1
    assert "批量文件仅支持 .md 或 .txt" in capsys.readouterr().err  # type: ignore[attr-defined]
