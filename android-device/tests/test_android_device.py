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
    Device,
    DeviceList,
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


def test_select_by_phone_name(run):
    listing = ok("List of devices attached\nA device model:Same\nB device model:Same")
    run.side_effect = [
        listing,
        ok("[net.hostname]: [Same-XM01]"),
        ok("[net.hostname]: [Same-XM02]"),
        ok("14"),
    ]
    adb = Android(alias={"A": "XM02"}.get)
    phone = adb.by_name(" XM02 ")
    assert phone.serial == "B"
    assert adb.shell(phone.serial, "getprop", "ro.build.version.release") == "14"
    assert run.call_args.args[0][1:3] == ["-s", "B"]


def test_rescan_tracks_rename_and_changed_transport(run):
    run.side_effect = [
        ok("A device model:M"),
        ok("[net.hostname]: [M-01]"),
        ok("wifi:5555 device model:M"),
        ok("[net.hostname]: [M-02]"),
    ]
    adb = Android()
    assert adb.by_name("01").serial == "A"
    current = adb.scan()
    assert adb.by_name("02", devices=current).serial == "wifi:5555"
    for name in ("01", "2", "M", "wifi:5555"):
        with pytest.raises(AdbError, match="未找到"):
            adb.by_name(name, devices=current)
    assert run.call_count == 4


def test_repeated_names_do_not_pick_first(run):
    run.side_effect = [
        ok("A device model:M\nB device model:M"),
        ok("[net.hostname]: [M-01]"),
        ok("[net.hostname]: [M-01]"),
    ]
    with pytest.raises(AdbError, match="重名"):
        Android().by_name("01")
    assert run.call_count == 3


def test_system_name_and_fallback(run):
    run.side_effect = [
        ok(
            "A device model:M\nB device model:M\nC device model:M\nD offline\nE unauthorized"
        ),
        ok("[net.hostname]: [android-123]"),
        ok("工作手机 03\n"),
        ok("[persist.sys.device_name]: [手机四]"),
        ok("null"),
        ok("[ro.product.model]: [M]"),
        ok("M"),
    ]
    adb = Android()
    devices = adb.scan()
    assert [d.nickname for d in devices] == ["工作手机 03", "手机四", "", "", ""]
    assert adb.by_name("工作手机 03", devices=devices).serial == "A"
    with pytest.raises(AdbError, match="未找到"):
        adb.by_name("M", devices=devices)
    assert run.call_count == 7


def test_only_online_phone_names_are_targets(run):
    devices = [
        Device("A", "offline", nickname="XM01"),
        Device("B", "unauthorized", nickname="XM01"),
        Device("C", "online", model="XM01", alias="XM01"),
    ]
    adb = Android()
    with pytest.raises(AdbError, match="未找到"):
        adb.by_name("XM01", devices=devices)
    devices.append(Device("D", "online", nickname="XM01"))
    assert adb.by_name("XM01", devices=devices).serial == "D"
    run.assert_not_called()


def test_settings_failure_preserves_property_name(run):
    run.side_effect = [
        ok("A device model:M"),
        ok("[persist.sys.device_name]: [XM03]"),
        subprocess.CompletedProcess([], 1, "", "无权限"),
    ]
    phone = Android().by_name("XM03")
    assert phone.nickname == "XM03" and phone.warning == "无权限"


def test_no_name_no_command(run):
    with pytest.raises(ValueError):
        Android().by_name(" ")
    with pytest.raises(AdbError, match="未找到"):
        Android().by_name("01", devices=[])
    run.assert_not_called()


def test_remove_reloads_same_phone_and_moves_to_end(run):
    aliases = {"A": "别名", "B": "保留"}
    listing = ok("A device model:M\nB device model:M")
    run.side_effect = [
        listing,
        ok("[net.hostname]: [M-01]"),
        ok("[net.hostname]: [M-02]"),
        listing,
        ok("[net.hostname]: [M-03]"),
    ]
    adb = Android(alias=aliases.get)
    phones = DeviceList(adb, forget=aliases.pop)
    selected = adb.by_name("01", devices=phones.scan())
    current = phones.remove(selected)
    assert current.serial == "A" and current.name == "03"
    assert [d.name for d in phones.devices] == ["保留", "03"]
    assert aliases == {"B": "保留"}
    assert run.call_count == 5
    assert run.call_args.args[0][1:] == ["-s", "A", "shell", "getprop"]
    with pytest.raises(AdbError, match="重新选择"):
        phones.remove(selected)


@pytest.mark.parametrize("output", ["", "A offline", "A unauthorized"])
def test_remove_when_disconnected(run, output):
    run.side_effect = [
        ok("A device model:M"),
        ok("[net.hostname]: [M-01]"),
        ok(""),
        ok(output),
        ok(output),
        ok("A device model:M"),
        ok("[net.hostname]: [M-02]"),
    ]
    phones = DeviceList(Android())
    phones.scan()
    offline = phones.scan()[0]
    assert offline.nickname == "01" and offline.status == "offline"
    assert phones.remove(offline) is None
    assert phones.devices == []
    assert phones.scan() == []
    assert phones.scan()[0].nickname == "02"


@pytest.mark.parametrize("state", ["busy", "installing"])
def test_remove_blocked(run, state):
    run.return_value = ok("A offline")
    forget = Mock()
    phones = DeviceList(
        Android(), forget=forget, **{state: lambda serial: serial == "A"}
    )
    row = phones.scan()[0]
    with pytest.raises(AdbError, match="任务|安装"):
        phones.remove(row)
    assert phones.devices == [row]
    forget.assert_not_called()
    run.assert_called_once()


def test_remove_does_not_guess_by_name(run):
    run.side_effect = [
        ok("A device model:M"),
        ok("[net.hostname]: [M-01]"),
        ok("B device model:M"),
    ]
    phones = DeviceList(Android())
    assert phones.remove(phones.scan()[0]) is None
    assert phones.devices == []
    assert run.call_count == 3


def test_remove_requires_alias_cleanup(run):
    run.return_value = ok("A offline")
    phones = DeviceList(Android(alias={"A": "旧别名"}.get))
    row = phones.scan()[0]
    with pytest.raises(AdbError, match="别名"):
        phones.remove(row)
    assert phones.devices == [row]
    run.assert_called_once()


def test_remove_keeps_row_when_cleanup_fails(run):
    run.return_value = ok("A offline")
    forget = Mock(side_effect=OSError("无法保存"))
    phones = DeviceList(Android(alias={"A": "保留"}.get), forget=forget)
    row = phones.scan()[0]
    with pytest.raises(OSError, match="无法保存"):
        phones.remove(row)
    assert phones.devices == [row]
    forget.assert_called_once_with("A")
    run.assert_called_once()


def test_remove_rereads_duplicate_name_without_switching_phones(run):
    listing = ok("A device model:M\nB device model:M")
    run.side_effect = [
        listing,
        ok("[net.hostname]: [M-01]"),
        ok("[net.hostname]: [M-02]"),
        listing,
        ok("[net.hostname]: [M-02]"),
    ]
    adb = Android()
    phones = DeviceList(adb)
    row = adb.by_name("01", devices=phones.scan())
    assert phones.remove(row).nickname == "02"
    assert [d.serial for d in phones.devices] == ["B", "A"]
    with pytest.raises(AdbError, match="重名"):
        adb.by_name("02", devices=phones.devices)


def test_remove_scan_failure_is_explicit(run):
    run.side_effect = [ok("A offline"), subprocess.TimeoutExpired("adb", 5)]
    phones = DeviceList(Android())
    row = phones.scan()[0]
    with pytest.raises(AdbError, match="已移除.*扫描"):
        phones.remove(row)
    assert phones.devices == []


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
