import io
import json
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest
import requests
import websocket

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from ai_tts import Plan, Speech, SpeechError, Voice, split_text
from tts_providers import CompatibleSpeech, CosyVoice, WindowsSpeech

VOICE = Voice("cosyvoice-v3-flash", "longanyang")
PCM = b"\x01\x00\x02\x00"


def fake():
    engine = Mock(cache_id="test")
    engine.speak.return_value = PCM
    return engine


def samples(data):
    with wave.open(io.BytesIO(data), "rb") as audio:
        assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (
            1,
            2,
            24000,
        )
        return audio.readframes(audio.getnframes())


def test_split():
    assert split_text("你好。再见！abcd", 5) == ["你好。", "再见！", "abcd"]
    assert split_text("abcdef", 2) == ["ab", "cd", "ef"]
    assert split_text("a\nb", 2) == ["a", "b"]
    assert split_text("   内容  ", 1) == ["内", "容"]


@pytest.mark.parametrize("text", ["", "   ", None])
def test_empty(text):
    with pytest.raises(ValueError):
        split_text(text)


@pytest.mark.parametrize(
    "args",
    [
        {"rate": 0},
        {"volume": 101},
        {"rate": True},
        {"volume": 1.5},
        {"rate": float("nan")},
    ],
)
def test_invalid(args):
    with pytest.raises(ValueError):
        Voice("m", "v", **args)


def test_budget_cache(tmp_path):
    engine = fake()
    out = tmp_path / "中文.wav"
    svc = Speech(engine, cache_dir=tmp_path / "cache", limit=2)
    text = "早。好。早。"
    assert svc.plan(text, VOICE) == Plan(3, 2, 4)
    with pytest.raises(SpeechError):
        svc.synthesize(text, VOICE, max_requests=1)
    with pytest.raises(ValueError):
        svc.preview(text, VOICE)
    engine.speak.assert_not_called()
    assert svc.save(text, VOICE, out, max_requests=2) == out
    assert samples(out.read_bytes()) == PCM * 3
    assert engine.speak.call_count == 2
    assert svc.plan(text, VOICE).requests == 0
    assert svc.plan(text, Voice("m", "v", volume=0)).requests == 2
    with pytest.raises(FileExistsError):
        svc.save("新", VOICE, out)
    assert (
        samples(
            Speech(engine, cache_dir=tmp_path / "cache", limit=2).synthesize(
                text, VOICE, max_requests=0
            )
        )
        == PCM * 3
    )
    assert engine.speak.call_count == 2


def test_same_speed(tmp_path):
    svc = Speech(fake(), cache_dir=tmp_path)
    svc.preview("一样", Voice("m", "v", 1.0))
    assert svc.plan("一样", Voice("m", "v", 1)).requests == 0


@pytest.mark.skipif(sys.platform != "win32", reason="仅 Windows 提供 COM")
def test_existing_mta():
    pythoncom = pytest.importorskip("pythoncom")

    def worker():
        pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
        try:
            return WindowsSpeech().list_voices()
        finally:
            pythoncom.CoUninitialize()

    with ThreadPoolExecutor(1) as pool:
        assert isinstance(pool.submit(worker).result(10), list)


def test_partial(tmp_path):
    engine = fake()
    engine.speak.side_effect = [PCM, SpeechError("失败"), PCM]
    svc = Speech(engine, cache_dir=tmp_path, limit=2)
    with pytest.raises(SpeechError):
        svc.save("甲。乙。", VOICE, tmp_path / "new.wav")
    assert not (tmp_path / "new.wav").exists()
    assert svc.plan("甲。乙。", VOICE).requests == 1
    log = []
    assert (
        samples(
            svc.synthesize("甲。乙。", VOICE, progress=lambda i, n: log.append((i, n)))
        )
        == PCM * 2
    )
    assert log == [(1, 2), (2, 2)]
    assert engine.speak.call_count == 3


def test_cache_integrity(tmp_path):
    engine = fake()
    svc = Speech(engine, cache_dir=tmp_path)
    svc.preview("你好", VOICE)
    next(tmp_path.glob("*.pcm")).write_bytes(b"corrupt")
    with pytest.raises(SpeechError, match="损坏"):
        svc.preview("你好", VOICE)
    assert engine.speak.call_count == 1


@pytest.mark.parametrize("bad", [b"", b"1", b"RIFF1234", None])
def test_invalid_pcm(bad):
    engine = fake()
    engine.speak.return_value = bad
    with pytest.raises(SpeechError):
        Speech(engine).preview("测试", VOICE)


def test_concurrent(tmp_path):
    engine = fake()
    svc = Speech(engine, cache_dir=tmp_path)
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: svc.preview("同一句", VOICE), range(6)))
    assert len(set(results)) == 1 and engine.speak.call_count == 1


def test_compatible(monkeypatch):
    post = Mock(
        return_value=Mock(
            status_code=200, headers={"Content-Type": "audio/pcm"}, content=PCM
        )
    )
    monkeypatch.setattr(requests, "post", post)
    engine = CompatibleSpeech("https://example.invalid/v1", "fixture")
    assert samples(Speech(engine).preview("你好", Voice("m", "v", rate=1.2))) == PCM
    assert post.call_args.kwargs["json"]["speed"] == 1.2
    assert post.call_args.kwargs["allow_redirects"] is False
    post.return_value.headers = {"Content-Type": "application/json"}
    with pytest.raises(SpeechError):
        engine.speak("a", VOICE, 1)
    post.return_value.status_code = 401
    with pytest.raises(SpeechError, match="鉴权"):
        engine.speak("a", VOICE, 1)


def test_compatible_failure(monkeypatch):
    post = Mock(side_effect=requests.Timeout("private"))
    monkeypatch.setattr(requests, "post", post)
    engine = CompatibleSpeech("https://example.invalid/v1", "fixture")
    with pytest.raises(SpeechError) as exc:
        engine.speak("x", VOICE, 5)
    assert "private" not in str(exc.value) and post.call_count == 1


@pytest.mark.parametrize(
    "events",
    [
        ["task-started", PCM, "task-finished"],
        ["task-failed"],
        ["task-started", PCM, ""],
        ["task-started", "other"],
        ["task-finished"],
    ],
)
def test_stream(monkeypatch, events):
    socket = Mock()
    connect = Mock(return_value=socket)
    monkeypatch.setattr(websocket, "create_connection", connect)
    sent = []
    socket.send.side_effect = lambda raw: sent.append(json.loads(raw))
    seq = iter(events)

    def recv():
        value = next(seq)
        if not value or isinstance(value, bytes):
            return value
        return json.dumps(
            {
                "header": {
                    "task_id": "other"
                    if value == "other"
                    else sent[0]["header"]["task_id"],
                    "event": value,
                }
            }
        )

    socket.recv.side_effect = recv
    svc = Speech(CosyVoice("workspace", "fixture"))
    if len(events) == 3 and events[-1] == "task-finished":
        assert samples(svc.preview("您好", VOICE)) == PCM
        assert [d["header"]["action"] for d in sent] == [
            "run-task",
            "continue-task",
            "finish-task",
        ]
        assert len({d["header"]["task_id"] for d in sent}) == 1
        assert sent[1]["payload"]["input"] == {"text": "您好"}
    else:
        with pytest.raises(SpeechError):
            svc.preview("您好", VOICE)
    socket.shutdown.assert_called_once()
    assert connect.call_count == 1


def test_custom_voice(monkeypatch):
    post = Mock()
    post.return_value.status_code = 200
    post.return_value.json.side_effect = [
        {"output": {"voice_id": "v"}},
        {"output": {"status": "OK"}},
        {
            "output": {
                "voice_list": [
                    {
                        "voice_id": "v",
                        "status": "OK",
                        "target_model": "m",
                        "other": "private",
                    }
                ]
            }
        },
    ]
    monkeypatch.setattr(requests, "post", post)
    engine = CosyVoice("workspace", "fixture")
    data = Speech(fake()).preview("测试", VOICE)
    with pytest.raises(PermissionError):
        engine.create_voice(data, VOICE.model, "test")
    post.assert_not_called()
    assert engine.create_voice(data, VOICE.model, "test", authorized=True) == "v"
    assert post.call_args.kwargs["json"]["input"]["audio"].startswith(
        "data:audio/wav;base64,"
    )
    assert engine.voice_status("v") == "OK"
    assert engine.list_voices() == [
        {"voice_id": "v", "status": "OK", "target_model": "m"}
    ]
    assert post.call_count == 3


@pytest.mark.skipif(sys.platform != "win32", reason="仅 Windows 提供 SAPI")
def test_system():
    pytest.importorskip("win32com.client")
    engine = WindowsSpeech()
    voices = engine.list_voices()
    if not voices:
        pytest.skip("机器未安装系统音色")
    with ThreadPoolExecutor(1) as pool:
        data = pool.submit(
            Speech(engine).preview, "中文测试。Hello.", Voice("sapi", voices[0])
        ).result(10)
    assert len(set(samples(data))) > 2
