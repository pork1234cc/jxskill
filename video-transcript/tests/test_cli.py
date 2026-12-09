"""逐字稿命令行入口测试。"""

from __future__ import annotations

import json
import re
from pathlib import Path

import spoken_transcript.records as records_module
from extract_transcript import build_parser, main
from spoken_transcript.errors import InvalidInputError, MissingTimestampsError
from spoken_transcript.models import MediaDescriptor, Platform, TranscriptionResult
from spoken_transcript.workflow import TranscriptJobResult


def job_result(text: str = "CLI 逐字稿", *, platform_id: str = "test-id") -> TranscriptJobResult:
    """构造不含敏感字段的命令行测试结果。"""

    media = MediaDescriptor(
        provider="fake",
        platform=Platform.DOUYIN,
        source_url="https://v.douyin.com/test/",
        platform_id=platform_id,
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
        ["--input", "https://v.douyin.com/test/"],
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

    assert main([], workflow_runner=fake_runner) == 0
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


def test_main_saves_local_record_without_any_feishu_config(
    tmp_path: Path,
    monkeypatch: object,
    capsys: object,
) -> None:
    """未配置任何飞书变量时应只写本地，并追加一条结构化记录。"""

    for name in (
        "FEISHU_APP_ID",
        "FEISHU_APP_SECRET",
        "FEISHU_BITABLE_APP_TOKEN",
        "FEISHU_BITABLE_TABLE_ID",
    ):
        monkeypatch.delenv(name, raising=False)  # type: ignore[attr-defined]
    output_dir = tmp_path / "output"

    exit_code = main(
        ["--input", "https://v.douyin.com/test/", "--output", str(output_dir)],
        workflow_runner=lambda _text, **_kwargs: job_result("本地文案"),
    )

    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert exit_code == 0
    assert "飞书" not in captured.err
    assert len(list(output_dir.glob("*.md"))) == 1
    lines = (output_dir / "_records" / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[0])
    assert record["key"] == "douyin:test-id"
    assert record["fields"]["口播文案"] == "本地文案"
    assert (output_dir / "_records" / "transcript.schema.json").is_file()


def test_main_writes_record_next_to_explicit_output_file(tmp_path: Path) -> None:
    """显式输出文件时，记录写在文件所在目录的 _records。"""

    output_path = tmp_path / "逐字稿.md"

    assert (
        main(
            ["--input", "https://v.douyin.com/test/", "--output", str(output_path)],
            workflow_runner=lambda _text, **_kwargs: job_result(),
        )
        == 0
    )
    assert (tmp_path / "_records" / "transcript.jsonl").is_file()


def test_main_does_not_write_record_when_printing_to_stdout(
    tmp_path: Path,
    monkeypatch: object,
) -> None:
    """只输出到屏幕时不落任何本地文件。"""

    monkeypatch.chdir(tmp_path)  # type: ignore[attr-defined]

    assert main(
        ["--input", "https://v.douyin.com/test/"],
        workflow_runner=lambda _text, **_kwargs: job_result(),
    ) == 0
    assert list(tmp_path.iterdir()) == []


def test_main_still_accepts_legacy_no_feishu_flag() -> None:
    """旧命令里的 --no-feishu 继续可用，不再有任何作用。"""

    assert (
        main(
            ["--input", "https://v.douyin.com/test/", "--no-feishu"],
            workflow_runner=lambda _text, **_kwargs: job_result(),
        )
        == 0
    )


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
    def fake_runner(input_text: str, *, output_format: str) -> TranscriptJobResult:
        workflow_calls.append(input_text)
        return job_result(f"第{len(workflow_calls)}条批量文案")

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
    )

    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert exit_code == 0
    assert workflow_calls == [
        "https://v.douyin.com/first/",
        "https://xhslink.com/o/second",
    ]
    records_path = output_dir / "_records" / "transcript.jsonl"
    texts = [
        json.loads(line)["fields"]["口播文案"]
        for line in records_path.read_text(encoding="utf-8").splitlines()
    ]
    assert texts == ["第1条批量文案", "第2条批量文案"]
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
        ["--batch-file", str(batch_path)],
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

    exit_code = main(["--batch-file", str(batch_path)])

    assert exit_code == 1
    assert "批量文件仅支持 .md 或 .txt" in capsys.readouterr().err  # type: ignore[attr-defined]


def test_main_uses_source_url_as_record_key_when_platform_id_is_empty(tmp_path: Path) -> None:
    """作品 ID 为空时记录主键用原链接兜底，逐字稿和记录都正常保存。"""

    output_dir = tmp_path / "output"

    exit_code = main(
        ["--input", "https://v.douyin.com/test/", "--output", str(output_dir)],
        workflow_runner=lambda _text, **_kwargs: job_result("无 ID 文案", platform_id=""),
    )

    assert exit_code == 0
    assert len(list(output_dir.glob("*.md"))) == 1
    lines = (output_dir / "_records" / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[0])
    assert record["key"] == "douyin:https://v.douyin.com/test/"
    assert record["fields"]["作品ID"] == "https://v.douyin.com/test/"


def test_main_keeps_success_when_record_write_fails_after_transcript_saved(
    tmp_path: Path,
    monkeypatch: object,
    capsys: object,
) -> None:
    """逐字稿已保存后，结构化记录写入失败只警告，不返回失败，避免 Agent 重跑重复计费。"""

    def failing_append(*_args: object, **_kwargs: object) -> Path:
        raise OSError("磁盘已满")

    monkeypatch.setattr(  # type: ignore[attr-defined]
        records_module.LocalRecordStore,
        "append",
        failing_append,
    )
    output_dir = tmp_path / "output"

    exit_code = main(
        ["--input", "https://v.douyin.com/test/", "--output", str(output_dir)],
        workflow_runner=lambda _text, **_kwargs: job_result("已付费文案"),
    )

    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert exit_code == 0
    assert len(list(output_dir.glob("*.md"))) == 1
    assert "逐字稿已保存，结构化记录未写入：磁盘已满" in captured.err


def missing_timestamps(_text: str, *, output_format: str) -> TranscriptJobResult:
    """模拟 ASR 已完成但没有时间戳的结果。"""

    plain = job_result("只有纯文本的逐字稿")
    raise MissingTimestampsError(f"ASR 响应没有真实时间戳，无法生成 {output_format}", plain)


def test_main_saves_plain_text_before_reporting_missing_timestamps(
    tmp_path: Path,
    capsys: object,
) -> None:
    """srt/timestamps 缺时间戳时先保存纯文本逐字稿，再返回失败。"""

    output_dir = tmp_path / "output"

    exit_code = main(
        ["--input", "https://v.douyin.com/test/", "--format", "srt", "--output", str(output_dir)],
        workflow_runner=missing_timestamps,
    )

    captured = capsys.readouterr()  # type: ignore[attr-defined]
    files = list(output_dir.glob("*.txt"))
    assert exit_code == 1
    assert len(files) == 1
    assert re.fullmatch(r"只有纯文本的逐字_\d{8}_\d{6}_纯文本\.txt", files[0].name)
    assert files[0].read_text(encoding="utf-8") == "只有纯文本的逐字稿"
    assert not list(output_dir.glob("*.srt"))
    assert "真实时间戳" in captured.err
    assert str(files[0]) in captured.err
    assert (output_dir / "_records" / "transcript.jsonl").is_file()


def test_main_saves_plain_text_next_to_explicit_srt_path(tmp_path: Path) -> None:
    """显式 .srt 路径缺时间戳时，纯文本保存到同目录的“原名_纯文本.txt”。"""

    output_path = tmp_path / "字幕.srt"

    exit_code = main(
        ["--input", "https://v.douyin.com/test/", "--format", "srt", "--output", str(output_path)],
        workflow_runner=missing_timestamps,
    )

    assert exit_code == 1
    assert not output_path.exists()
    assert (tmp_path / "字幕_纯文本.txt").read_text(encoding="utf-8") == "只有纯文本的逐字稿"


def test_main_prints_plain_text_when_timestamps_missing_without_output(capsys: object) -> None:
    """只输出到屏幕时，缺时间戳也先把纯文本打印出来再报错。"""

    exit_code = main(
        ["--input", "https://v.douyin.com/test/", "--format", "timestamps"],
        workflow_runner=missing_timestamps,
    )

    captured = capsys.readouterr()  # type: ignore[attr-defined]
    assert exit_code == 1
    assert captured.out == "只有纯文本的逐字稿\n"
    assert "真实时间戳" in captured.err
