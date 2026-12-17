---
name: android-device
description: 给 Python 软件接入 Android 设备检测、按手机设备名称选机、删除设备记录后立即重新识别、ADB 多机管理、别名、文件传输、APK 检查安装、媒体索引和可选的 uiautomator2 连接。用于开发安卓设备工具或移植设备层，不包含特定应用的操作流程。
---

# 安卓设备控制

把 [android_device.py](scripts/android_device.py) 复制到目标项目，按宿主的导入方式调整。先核对已有接口和路径约定，保留宿主的配置、日志、窗口及设备排序。不要依赖 Skill 安装路径。

## 接入

Python 3.10+。基础功能只用标准库，需要用户机器已有可执行的 ADB。路径优先级为构造参数、环境变量 `ADBUTILS_ADB_PATH`、系统 PATH。可在宿主指定随包分发的路径。可选的 UI 自动化依赖见 [requirements.txt](requirements.txt)，若启用，在宿主首次导入 adbutils 或 uiautomator2 前设置同一个 ADB 路径。

```python
from android_device import Android

adb = Android()
devices = adb.scan()
phone = adb.by_name("XM02", devices=devices)
version = adb.shell(phone.serial, "getprop", "ro.build.version.release")
```

## 按手机名称选机

- 同型号手机先在各自的系统设置里命名，如 `XM01`、`XM02`。让用户按手机名称选择，任务配置保存名称。执行前用 `adb.by_name("XM02")` 扫描并精确匹配唯一在线设备，区分大小写，保留前导零。批量匹配时可传同一份完整扫描结果，避免逐台重复扫描。空列表不会触发重扫。
- `Device.nickname` 是读取到的手机名。优先取 `net.hostname` 中去掉型号前缀的名称，再尝试 `settings get global device_name` 和 `persist.sys.device_name`。部分机型会把中文转成拼音，建议统一用字母和数字。系统不一定公开可用的手机名。
- `Device.name` 仍是兼容原接口的显示名，依次取宿主别名、手机名、型号、序列号。按手机名选机时只匹配 nickname。离线、未授权、缺少名称的设备不会被选中；未匹配或重名抛出 AdbError。不要按列表顺序补编号、取第一台或用型号代替手机名。
- 选中后才用 `phone.serial` 作为本次 ADB 连接和资源互斥的标识。执行中的任务不要因改名切换到其他手机。改名或重新连接后重新完整扫描，旧名称不会自动迁移。快速轮询 `scan(details=False)` 不读手机名。

## 删除设备并立即重新识别

需要保留离线设备、删除记录或重排列表时，在宿主中复用同一个 `DeviceList`。在设备菜单提供“删除设备”，确认时显示手机名称及清理范围。只清除选中设备的本地别名和列表位置，保留手机名称、应用、文件以及宿主的任务数据。

```python
from android_device import Android, DeviceList

aliases = {}
adb = Android(alias=aliases.get)
phones = DeviceList(adb, forget=lambda serial: aliases.pop(serial, None))
rows = phones.scan()
selected = adb.by_name("XM02", devices=rows)

# 仅在用户确认删除所选记录后执行
fresh = phones.remove(selected)
rows = phones.devices
```

- 在线设备立即重读同一 ADB 连接的手机名，作为新记录排到末尾。直接用 `phones.devices` 重绘列表。名称冲突时仍由 `by_name` 拒绝选机。属性读取失败时检查 `fresh.warning`。
- 离线记录可直接从列表选中。移除时若设备已断开、离线或未授权，返回 `None`，之后在 `phones.scan()` 发现它上线时再加入。列表已经刷新时须重新选择，避免误删。若提示记录已移除但扫描失败，重试 `phones.scan()` 即可。
- 列表仅保存在内存中。宿主有持久化记录时，用 `forget(serial)` 清除该设备的别名和排序，清理失败需抛出异常，原列表项会保留。已有别名却没有清理回调时会拒绝删除。
- 宿主有任务或安装流程时，在构造器传入 `busy=` 和 `installing=` 回调，按连接标识返回是否占用。任一返回真时会拦截删除。宿主应将删除和启动任务放进同一个互斥流程。

## 设备操作
- `version()` 检查本地工具。无设备返回空列表，离线和未授权设备保留在列表中。单机读取属性失败会带 `warning`。命令失败或超时抛 `AdbError`，不能把失败当成无设备或未安装。
- `shell(serial, "getprop", "ro.build.version.release")` 按参数传入。连接阻塞放到宿主工作线程。用 `connect(serial, attempts=2)` 获取自动化对象，也可以通过 `connector=` 传入接收序列号的函数。用 `parse_nodes(device.dump_hierarchy())` 解析控件，坐标无效时中心点为 None。控件选择和业务动作由宿主决定。
- `installed(serial, package)` 检查包名。仅在明确需要时用 `install(serial, apk)`。连接自动化工具可能在设备上启动服务。首次验证只做授权范围内的检查。
- `push(serial, local, remote)` 和 `pull(serial, remote, local)` 要求手机端绝对路径，目标文件可能被覆盖。写入前核对设备和目标。图片或视频传完可用 `refresh_media(serial, remote)` 请求扫描，再用 `media_names(serial, directory)` 读索引。系统支持情况因机型而异，索引有延迟，按修改时间倒序，不能代替应用内的相册顺序。

在项目环境用 `python -m pytest -q tests` 跑 [离线测试](tests/test_android_device.py)。无真机时明确区分模拟结果和真机结果。
