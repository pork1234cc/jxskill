"""独立的 ADB 设备接口。导入时不启动服务、不连接设备、不读写配置。"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path


class AdbError(RuntimeError):
    """命令失败、超时或输出异常。"""


@dataclass(frozen=True)
class Device:
    serial: str
    status: str
    model: str = ""
    brand: str = ""
    android: str = ""
    nickname: str = ""
    alias: str = ""
    warning: str = ""

    @property
    def name(self) -> str:
        return self.alias or self.nickname or self.model or self.serial


def parse_devices(output: str) -> list[Device]:
    devices = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 2 or line.startswith(("List of devices", "*", "adb:")):
            continue
        serial, state, *fields = parts
        if state == "no" and fields[:1] == ["permissions"]:
            state = "no permissions"
        if state == "device":
            state = "online"
        model = next(
            (v[6:].replace("_", " ") for v in fields if v.startswith("model:")), ""
        )
        devices.append(Device(serial, state, model))
    return devices


def nickname_from_hostname(hostname: str, model: str) -> str:
    """有些系统只在主机名里提供“型号-设备名称”。"""
    if model:
        for separator in (" ", "-", "_", ""):
            prefix = model.replace(" ", separator) + "-"
            if hostname.lower().startswith(prefix.lower()):
                return hostname[len(prefix) :].strip()
    return ""


def _serial(value: str) -> str:
    if not value or value.startswith("-") or any(c.isspace() for c in value):
        raise ValueError("请明确指定设备序列号")
    return value


def _remote(path: str) -> str:
    if not path.startswith("/") or any(c in path for c in "\r\n\0"):
        raise ValueError("请使用手机上的绝对路径")
    return path


@dataclass(frozen=True)
class Node:
    text: str
    description: str
    resource_id: str
    class_name: str
    clickable: bool
    bounds: tuple[int, int, int, int] | None

    @property
    def center(self) -> tuple[int, int] | None:
        if not self.bounds:
            return None
        x, y, right, bottom = self.bounds
        if right <= x or bottom <= y:
            return None
        return (x + right) // 2, (y + bottom) // 2


def parse_nodes(xml: str) -> list[Node]:
    result = []
    for element in ET.fromstring(xml).iter("node"):
        attr = element.attrib
        match = re.fullmatch(
            r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", attr.get("bounds", "")
        )
        result.append(
            Node(
                attr.get("text", ""),
                attr.get("content-desc", ""),
                attr.get("resource-id", ""),
                attr.get("class", ""),
                attr.get("clickable") == "true",
                tuple(map(int, match.groups())) if match else None,
            )
        )
    return result


class Android:
    def __init__(
        self,
        adb: str | Path | None = None,
        *,
        timeout: float = 10,
        alias: Callable[[str], str | None] | None = None,
    ):
        self.adb = str(adb or os.getenv("ADBUTILS_ADB_PATH") or "adb")
        self.timeout = timeout
        self.alias = alias

    def _run(self, *args: str, timeout: float | None = None) -> str:
        limit = self.timeout if timeout is None else timeout
        if limit <= 0:
            raise ValueError("超时必须大于零")
        try:
            result = subprocess.run(
                [self.adb, *args],
                check=False,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=limit,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as exc:
            raise AdbError(f"ADB 超时（{limit} 秒）") from exc
        except OSError as exc:
            raise AdbError(f"无法运行 ADB，请检查程序路径和权限：{self.adb}") from exc
        # 某些版本的 ADB 即使远端命令出错也会返回零。忽略正常的守护进程通知。
        failure = re.search(
            r"(?im)^\s*(?:adb(?:\.exe)?:\s*)?(?:error:|failure\b|security exception:|exception occurred)",
            result.stderr,
        )
        if result.returncode or failure:
            raise AdbError(
                (result.stderr or result.stdout).strip()
                or f"ADB 退出码 {result.returncode}"
            )
        return result.stdout

    def version(self) -> str:
        return self._run("version").strip()

    def by_name(self, name: str, *, devices: list[Device] | None = None) -> Device:
        """按手机端名称精确选择唯一在线设备。批量匹配可共用一次完整扫描。"""
        if not isinstance(name, str) or not name.strip():
            raise ValueError("请提供手机设备名称")
        name = name.strip()
        current = self.scan() if devices is None else devices
        matches = [d for d in current if d.status == "online" and d.nickname == name]
        if not matches:
            raise AdbError(f"未找到名为「{name}」的在线手机，请核对设备名称并重新扫描")
        if len(matches) != 1:
            raise AdbError(
                f"有 {len(matches)} 台在线手机重名「{name}」，请在手机上分别命名后重新扫描"
            )
        return matches[0]

    def _phone_name(
        self, serial: str, props: dict[str, str], model: str
    ) -> tuple[str, str]:
        # 部分系统改名后只有“型号-设备名”会更新，其他位置仍保留出厂值。
        nickname = nickname_from_hostname(props.get("net.hostname", ""), model)
        if nickname:
            return nickname, ""
        warning = ""
        try:
            system = self.shell(serial, "settings", "get", "global", "device_name")
        except AdbError as exc:
            warning = str(exc)
            system = ""
        for value in (system, props.get("persist.sys.device_name", "")):
            value = value.strip()
            if not value or value.casefold() in {"null", "unknown", model.casefold()}:
                continue
            if len(value.splitlines()) == 1 and not value.startswith(
                ("Error:", "Exception")
            ):
                return value, warning
        return "", warning

    def scan(
        self, *, details: bool = True, only_serial: str | None = None
    ) -> list[Device]:
        """默认扫描全部设备。重识别时可限定连接，只读取目标手机的属性。"""
        if only_serial is not None:
            _serial(only_serial)
        result = []
        for item in parse_devices(self._run("devices", "-l")):
            if only_serial is not None and item.serial != only_serial:
                continue
            if self.alias:
                item = replace(item, alias=self.alias(item.serial) or "")
            if details and item.status == "online":
                try:
                    raw = self.shell(item.serial, "getprop")
                    props = dict(
                        re.findall(r"^\[([^]]+)\]: \[(.*)\]\r?$", raw, re.MULTILINE)
                    )
                    model = props.get("ro.product.model") or item.model
                    nickname, warning = self._phone_name(item.serial, props, model)
                    item = replace(
                        item,
                        model=model,
                        brand=props.get("ro.product.brand", ""),
                        android=props.get("ro.build.version.release", ""),
                        nickname=nickname,
                        warning=warning,
                    )
                except AdbError as exc:
                    item = replace(item, warning=str(exc))
            result.append(item)
        return result

    def shell(
        self, serial: str, command: str, *args: str, timeout: float | None = None
    ) -> str:
        """按参数转义远端命令，避免文件名中的空格、引号被手机端 shell 解释。"""
        if not command:
            raise ValueError("命令不能为空")
        return self._run(
            "-s",
            _serial(serial),
            "shell",
            shlex.join([command, *args]),
            timeout=timeout,
        )

    def push(
        self, serial: str, local: str | Path, remote: str, *, timeout: float = 120
    ) -> None:
        path = Path(local).resolve()
        if not path.is_file():
            raise FileNotFoundError(path)
        self._run(
            "-s", _serial(serial), "push", str(path), _remote(remote), timeout=timeout
        )

    def pull(
        self, serial: str, remote: str, local: str | Path, *, timeout: float = 120
    ) -> None:
        self._run(
            "-s",
            _serial(serial),
            "pull",
            _remote(remote),
            str(Path(local).resolve()),
            timeout=timeout,
        )

    def installed(self, serial: str, package: str) -> bool:
        if not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", package, re.ASCII):
            raise ValueError("无效的包名")
        output = self.shell(serial, "pm", "list", "packages", package)
        if output.strip() and not output.lstrip().startswith("package:"):
            raise AdbError(output.strip())
        return f"package:{package}" in output.splitlines()

    def install(self, serial: str, apk: str | Path, *, timeout: float = 120) -> None:
        path = Path(apk).resolve()
        if not path.is_file() or path.suffix.lower() != ".apk":
            raise ValueError("请选择本地 APK 文件")
        output = self._run("-s", _serial(serial), "install", str(path), timeout=timeout)
        if "Success" not in output.splitlines():
            raise AdbError(output.strip() or "安装结果未知")

    def connect(
        self, serial: str, *, attempts: int = 1, connector: Callable | None = None
    ):
        """仅在使用 UI 自动化时才需要 uiautomator2，也可传入其他连接函数。"""
        _serial(serial)
        if attempts < 1:
            raise ValueError("连接次数至少为 1")
        if connector is None:
            import uiautomator2

            connector = uiautomator2.connect
        for i in range(attempts):
            try:
                return connector(serial)
            except Exception as exc:
                if i + 1 == attempts:
                    raise AdbError(f"连接设备 {serial} 失败") from exc
                time.sleep(0.5)

    def refresh_media(self, serial: str, path: str) -> None:
        """请求系统重新扫描单个文件，不保证索引已完成。"""
        path = (
            _remote(path).replace("/sdcard/", "/storage/emulated/0/", 1)
            if path.startswith("/sdcard/")
            else _remote(path)
        )
        output = self.shell(serial, "cmd", "media", "rescan", "--file", path)
        if re.search(
            r"error|exception|unknown command|not found|can't find|failed",
            output,
            re.IGNORECASE,
        ):
            raise AdbError(output.strip())

    def media_names(self, serial: str, directory: str) -> list[str]:
        """按修改时间倒序列出当前目录已有索引的图片和视频。"""
        folder = _remote(directory).rstrip("/") + "/"
        if folder.startswith("/sdcard/"):
            folder = "/storage/emulated/0/" + folder[len("/sdcard/") :]
        quoted = folder.replace("'", "''")
        where = f"instr(_data, '{quoted}')=1 AND instr(substr(_data,length('{quoted}')+1), '/')=0"
        rows = []
        for kind in ("images", "video"):
            output = self.shell(
                serial,
                "content",
                "query",
                "--uri",
                f"content://media/external/{kind}/media",
                "--projection",
                "date_modified:_display_name",
                "--where",
                where,
            )
            for line in output.splitlines():
                if not line.strip() or line.startswith("No result found"):
                    continue
                match = re.fullmatch(
                    r"Row:\s*\d+\s+date_modified=(\d+),\s*_display_name=(.+)", line
                )
                if not match:
                    raise AdbError(f"无法解析媒体库结果：{line[:100]}")
                rows.append((int(match[1]), match[2]))
        rows.sort(key=lambda row: row[0], reverse=True)
        return [name for _, name in rows]


class DeviceList:
    """保留设备顺序和离线记录。宿主可接入别名清理和占用检查。"""

    def __init__(
        self,
        adb: Android,
        *,
        forget: Callable[[str], object] | None = None,
        busy: Callable[[str], bool] | None = None,
        installing: Callable[[str], bool] | None = None,
    ):
        self._adb = adb
        self._forget = forget
        self._busy = busy
        self._installing = installing
        self._lock = threading.RLock()
        self._rows: dict[str, Device] = {}
        self._removed: set[str] = set()

    @property
    def devices(self) -> list[Device]:
        with self._lock:
            return list(self._rows.values())

    def scan(self) -> list[Device]:
        """刷新列表，断开的设备保留上次的名称，已删除的设备上线后再加入。"""
        with self._lock:
            found = {d.serial: d for d in self._adb.scan()}
            for serial, old in self._rows.items():
                if serial not in found:
                    self._rows[serial] = replace(old, status="offline")
            for serial, item in found.items():
                if item.status == "online":
                    self._removed.discard(serial)
                elif serial in self._removed:
                    continue
                elif serial in self._rows:
                    item = replace(
                        self._rows[serial], status=item.status, alias=item.alias
                    )
                self._rows[serial] = item
            return list(self._rows.values())

    def remove(self, device: Device) -> Device | None:
        """移除已确认的列表项，立即重新识别同一连接。未在线时返回 None。"""
        with self._lock:
            serial = device.serial
            if self._rows.get(serial) is not device:
                raise AdbError("设备记录已变化，请重新选择")
            if self._installing and self._installing(serial):
                raise AdbError("设备正在安装组件，暂不能删除")
            if self._busy and self._busy(serial):
                raise AdbError("设备正在执行任务，暂不能删除")
            if self._forget is not None:
                self._forget(serial)
            elif device.alias:
                raise AdbError("请先配置清除本地别名的回调")

            del self._rows[serial]
            self._removed.add(serial)
            try:
                current = self._adb.scan(only_serial=serial)
            except AdbError as exc:
                raise AdbError("设备记录已移除，重新扫描失败，请重试扫描") from exc
            if not current or current[0].status != "online":
                return None
            fresh = current[0]
            self._removed.discard(serial)
            self._rows[serial] = fresh
            return fresh
