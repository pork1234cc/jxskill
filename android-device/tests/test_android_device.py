import shlex
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from android_device import (
    AdbError,
    Android,
    nickname_from_hostname,
    parse_devices,
    parse_nodes,
)


@pytest.fixture
def run(monkeypatch):
    mock = Mock()
    monkeypatch.setattr(subprocess, "run", mock)
    return mock


def ok(text=""):
    return subprocess.CompletedProcess([], 0, text, "")


def test_zero_exit_error(run):
    run.return_value = subprocess.CompletedProcess(
        [], 0, "", "Error: user not available"
    )
    with pytest.raises(AdbError, match="user not available"):
        Android().installed("A", "org.example")


def test_daemon_notice(run):
    run.return_value = subprocess.CompletedProcess(
        [], 0, "", "* daemon started successfully *"
    )
    assert Android().installed("A", "org.example") is False


def test_scan(run):
    run.side_effect = [
        ok(
            "* daemon started successfully *\nList of devices attached\nA device model:Test_Pad\nB unauthorized\nC offline\nD no permissions\nE device"
        ),
        ok(
            "[ro.product.brand]: [厂商]\n[ro.build.version.release]: [14]\n[net.hostname]: [Test-Pad-客厅]"
        ),
        subprocess.CompletedProcess([], 1, "", "断开"),
    ]
    devices = Android(alias={"A": "平板"}.get).scan()
    assert [d.status for d in devices] == [
        "online",
        "unauthorized",
        "offline",
        "no permissions",
        "online",
    ]
    assert (
        devices[0].name,
        devices[0].nickname,
        devices[0].brand,
        devices[0].android,
    ) == ("平板", "客厅", "厂商", "14")
    assert devices[-1].warning == "断开"
    assert run.call_count == 3
    assert run.call_args_list[1].args[0][1:3] == ["-s", "A"]


def test_list_only(run):
    run.return_value = ok("List of devices attached\nlocalhost:5555 device model:A_1")
    assert Android().scan(details=False)[0].name == "A 1"
    assert run.call_count == 1
    assert not parse_devices("List of devices attached\n")
    assert not nickname_from_hostname("android-1", "ABC")


@pytest.mark.parametrize("serial", ["", " ", "-d", "x y"])
def test_require_target(serial, run):
    with pytest.raises(ValueError):
        Android().shell(serial, "pwd")
    run.assert_not_called()


@pytest.mark.parametrize(
    "error", [FileNotFoundError(), subprocess.TimeoutExpired("adb", 1)]
)
def test_command_errors(run, error):
    run.side_effect = error
    with pytest.raises(AdbError):
        Android().scan()


def test_install(run, tmp_path):
    target = tmp_path / "测试 工具.apk"
    target.write_bytes(b"")
    run.side_effect = [
        ok("package:org.example.other"),
        ok("Success\n"),
        ok("package:org.example\n"),
        ok("Failure"),
    ]
    adb = Android()
    assert not adb.installed("A", "org.example")
    adb.install("A", target)
    assert adb.installed("A", "org.example")
    with pytest.raises(AdbError):
        adb.install("A", target)


def test_paths(run, tmp_path):
    src = tmp_path / "图 片.jpg"
    src.write_bytes(b"")
    path = "/sdcard/a b/图'片;2.jpg"
    run.return_value = ok()
    adb = Android(adb="custom")
    adb.push("A", src, path)
    assert run.call_args.args[0] == ["custom", "-s", "A", "push", str(src), path]
    adb.pull("B", path, src)
    assert run.call_args.args[0][1:] == ["-s", "B", "pull", path, str(src)]
    adb.refresh_media("A", path)
    assert (
        shlex.split(run.call_args.args[0][-1])[-1]
        == "/storage/emulated/0/a b/图'片;2.jpg"
    )
    with pytest.raises(ValueError):
        adb.push("A", src, "relative")


def test_media(run):
    run.side_effect = [
        ok("Row: 0 date_modified=9, _display_name=一,二.jpg"),
        ok("Row: 0 date_modified=10, _display_name=三.mp4"),
        ok("Error while accessing provider"),
    ]
    assert Android().media_names("A", "/sdcard/图 库") == ["三.mp4", "一,二.jpg"]
    with pytest.raises(AdbError):
        Android().media_names("A", "/sdcard/")


def test_ui():
    nodes = parse_nodes(
        '<hierarchy><node text="你好" bounds="[-2,0][4,6]" clickable="true"/><node bounds="[0,0][0,1]"/></hierarchy>'
    )
    assert nodes[0].center == (1, 3) and nodes[0].clickable
    assert nodes[1].center is None
    with pytest.raises(ET.ParseError):
        parse_nodes("bad")


def test_connect(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    connect = Mock(side_effect=[OSError(), "已连接"])
    assert Android().connect("X", attempts=2, connector=connect) == "已连接"
    assert connect.call_count == 2
