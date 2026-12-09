"""视频号本地 ISAAC64 解密测试。"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from spoken_transcript.errors import AudioExtractError, MediaDecryptError
from spoken_transcript.media.wechat_decryptor import (
    KEYSTREAM_SIZE,
    decrypt_wechat_media,
    generate_keystream,
)
from spoken_transcript.models import MediaDescriptor, Platform


def encrypted_descriptor(*, scheme: str = "isaac64-xor-first-128k") -> MediaDescriptor:
    """创建不包含真实平台凭据的加密媒体描述。"""

    return MediaDescriptor(
        provider="tikhub",
        platform=Platform.WECHAT_CHANNELS,
        source_url="https://channels.weixin.qq.com/feed/1",
        platform_id="test-id",
        download_url="https://cdn.example/encrypted.mp4",
        is_encrypted=True,
        decrypt_scheme=scheme,
        decrypt_key="12345678901234567890",
    )


def test_generate_keystream_passes_key_only_through_stdin(tmp_path: Path) -> None:
    """decode_key 不得进入命令行参数，Node 输出应解码为固定长度字节。"""

    bridge_path = tmp_path / "bridge.mjs"
    bridge_path.write_text("// test", encoding="utf-8")
    expected = b"\x5a" * KEYSTREAM_SIZE
    calls: list[tuple[list[str], dict[str, Any]]] = []

    def fake_runner(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append((args, kwargs))
        stdout = json.dumps(
            {"keystream": base64.b64encode(expected).decode("ascii"), "size": KEYSTREAM_SIZE}
        )
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")

    result = generate_keystream(
        "12345678901234567890",
        bridge_path=bridge_path,
        node_path="C:/node/node.exe",
        runner=fake_runner,
    )

    assert result == expected
    assert calls[0][0] == ["C:/node/node.exe", str(bridge_path)]
    assert json.loads(calls[0][1]["input"])["decode_key"] == "12345678901234567890"
    assert calls[0][1]["encoding"] == "utf-8"
    assert "text" not in calls[0][1]


def test_generate_keystream_redacts_key_from_failure(tmp_path: Path) -> None:
    """即使下游错误包含密钥，抛出的异常也必须脱敏。"""

    bridge_path = tmp_path / "bridge.mjs"
    bridge_path.write_text("// test", encoding="utf-8")
    decode_key = "12345678901234567890"

    def fake_runner(args: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args, 1, stdout="", stderr=f"bad key {decode_key}")

    with pytest.raises(MediaDecryptError) as captured:
        generate_keystream(
            decode_key,
            bridge_path=bridge_path,
            node_path="node",
            runner=fake_runner,
        )

    assert decode_key not in str(captured.value)


def test_decrypt_wechat_media_xors_only_first_128k(tmp_path: Path) -> None:
    """超过 128 KiB 的媒体仅解密前缀，尾部应逐字节保持不变。"""

    keystream = bytes(range(256)) * (KEYSTREAM_SIZE // 256)
    payload = bytes(index % 251 for index in range(KEYSTREAM_SIZE + 50))
    clear = b"\x00\x00\x00\x18ftypisom" + payload
    encrypted = bytearray(clear)
    for index in range(KEYSTREAM_SIZE):
        encrypted[index] ^= keystream[index]
    encrypted_path = tmp_path / "encrypted.mp4"
    output_path = tmp_path / "decrypted.mp4"
    encrypted_path.write_bytes(encrypted)
    received_keys: list[str] = []

    def fake_generator(decode_key: str) -> bytes:
        received_keys.append(decode_key)
        return keystream

    result = decrypt_wechat_media(
        encrypted_descriptor(),
        encrypted_path,
        output_path,
        keystream_generator=fake_generator,
        media_probe=lambda _path: {"streams": [{"codec_type": "video"}]},
    )

    assert result == output_path
    assert output_path.read_bytes() == clear
    assert output_path.read_bytes()[KEYSTREAM_SIZE:] == encrypted[KEYSTREAM_SIZE:]
    assert received_keys == ["12345678901234567890"]


def test_decrypt_wechat_media_supports_files_smaller_than_128k(tmp_path: Path) -> None:
    """小文件只使用完整反转密钥流的同长度前缀。"""

    keystream = b"\xaa" * KEYSTREAM_SIZE
    clear = b"\x00\x00\x00\x18ftypisom" + b"small-file"
    encrypted = bytes(value ^ keystream[index] for index, value in enumerate(clear))
    encrypted_path = tmp_path / "encrypted.mp4"
    output_path = tmp_path / "decrypted.mp4"
    encrypted_path.write_bytes(encrypted)

    decrypt_wechat_media(
        encrypted_descriptor(),
        encrypted_path,
        output_path,
        keystream_generator=lambda _key: keystream,
        media_probe=lambda _path: {"streams": [{}]},
    )

    assert output_path.read_bytes() == clear


def test_decrypt_wechat_media_preserves_output_when_ftyp_is_invalid(tmp_path: Path) -> None:
    """错误密钥导致 ftyp 缺失时，不覆盖既有目标并清理临时文件。"""

    encrypted_path = tmp_path / "encrypted.mp4"
    output_path = tmp_path / "decrypted.mp4"
    encrypted_path.write_bytes(b"not-an-mp4")
    output_path.write_bytes(b"existing")

    with pytest.raises(MediaDecryptError, match="ftyp"):
        decrypt_wechat_media(
            encrypted_descriptor(),
            encrypted_path,
            output_path,
            keystream_generator=lambda _key: b"\x00" * KEYSTREAM_SIZE,
            media_probe=lambda _path: {"streams": [{}]},
        )

    assert output_path.read_bytes() == b"existing"
    assert not (tmp_path / "decrypted.part.mp4").exists()


def test_decrypt_wechat_media_maps_ffprobe_failure(tmp_path: Path) -> None:
    """通过 ftyp 但未通过 ffprobe 的文件必须归类为解密失败。"""

    encrypted_path = tmp_path / "encrypted.mp4"
    encrypted_path.write_bytes(b"\x00\x00\x00\x18ftypisom")

    def failing_probe(_path: Path) -> dict[str, Any]:
        raise AudioExtractError("invalid media")

    with pytest.raises(MediaDecryptError, match="ffprobe"):
        decrypt_wechat_media(
            encrypted_descriptor(),
            encrypted_path,
            tmp_path / "decrypted.mp4",
            keystream_generator=lambda _key: b"\x00" * KEYSTREAM_SIZE,
            media_probe=failing_probe,
        )


def test_decrypt_wechat_media_rejects_unknown_scheme(tmp_path: Path) -> None:
    """供应商返回未知方案时不得猜测兼容。"""

    encrypted_path = tmp_path / "encrypted.mp4"
    encrypted_path.write_bytes(b"encrypted")

    with pytest.raises(MediaDecryptError, match="不支持的视频号解密方案"):
        decrypt_wechat_media(
            encrypted_descriptor(scheme="future-scheme"),
            encrypted_path,
            tmp_path / "decrypted.mp4",
        )


def test_decrypt_wechat_media_rejects_invalid_keystream_length(tmp_path: Path) -> None:
    """桥接层返回非 128 KiB 数据时不应创建解密产物。"""

    encrypted_path = tmp_path / "encrypted.mp4"
    output_path = tmp_path / "decrypted.mp4"
    encrypted_path.write_bytes(b"encrypted")

    with pytest.raises(MediaDecryptError, match="密钥流长度无效"):
        decrypt_wechat_media(
            encrypted_descriptor(),
            encrypted_path,
            output_path,
            keystream_generator=lambda _key: b"too-short",
        )

    assert not output_path.exists()
    assert not (tmp_path / "decrypted.part.mp4").exists()


@pytest.mark.skipif(
    os.environ.get("RUN_WECHAT_WASM_TEST") != "1",
    reason="仅在显式启用时启动本地 Chromium/WASM",
)
def test_wasm_keystream_known_vector() -> None:
    """用非敏感测试键锁定 ISAAC64 初始化、字节序和整体反转行为。"""

    keystream = generate_keystream("1")

    assert hashlib.sha256(keystream).hexdigest() == (
        "39d98f5b25cc52f0996f7ef9e1022156cb029901be6a11ebbdd7469c6ffd5839"
    )
