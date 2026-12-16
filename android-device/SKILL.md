---
name: android-device
description: 给 Python 软件接入 Android 设备检测、ADB 多机管理、别名、文件传输、APK 检查安装、媒体索引和可选的 uiautomator2 连接。用于开发安卓设备工具或移植设备层，不包含特定应用的操作流程。
---

# 安卓设备控制

把 [android_device.py](scripts/android_device.py) 复制到目标项目，按宿主的导入方式调整。先核对已有接口和路径约定，保留宿主的配置、日志、窗口及设备排序。不要依赖 Skill 安装路径。

## 接入

Python 3.10+。基础功能只用标准库，需要用户机器已有可执行的 ADB。路径优先级为构造参数、环境变量 `ADBUTILS_ADB_PATH`、系统 PATH。可在宿主指定随包分发的路径。可选的 UI 自动化依赖见 [requirements.txt](requirements.txt)，若启用，在宿主首次导入 adbutils 或 uiautomator2 前设置同一个 ADB 路径。

```python
from android_device import Android

aliases = {}
adb = Android(alias=aliases.get)
devices = adb.scan()
online = {d.serial: d for d in devices if d.status == "online"}
```

- 以序列号标识设备。别名由宿主保存，显示名按别名、系统昵称、型号、序列号回退。不要按列表位置选手机。快速轮询用 `scan(details=False)`，需要属性再查详情。
- `version()` 检查本地工具。无设备返回空列表，离线和未授权设备保留在列表中。单机读取属性失败会带 `warning`。命令失败或超时抛 `AdbError`，不能把失败当成无设备或未安装。
- `shell(serial, "getprop", "ro.build.version.release")` 按参数传入。连接阻塞放到宿主工作线程。用 `connect(serial, attempts=2)` 获取自动化对象，也可以通过 `connector=` 传入接收序列号的函数。用 `parse_nodes(device.dump_hierarchy())` 解析控件，坐标无效时中心点为 None。控件选择和业务动作由宿主决定。
- `installed(serial, package)` 检查包名。仅在明确需要时用 `install(serial, apk)`。连接自动化工具可能在设备上启动服务。首次验证只做授权范围内的检查。
- `push(serial, local, remote)` 和 `pull(serial, remote, local)` 要求手机端绝对路径，目标文件可能被覆盖。写入前核对设备和目标。图片或视频传完可用 `refresh_media(serial, remote)` 请求扫描，再用 `media_names(serial, directory)` 读索引。系统支持情况因机型而异，索引有延迟，按修改时间倒序，不能代替应用内的相册顺序。

在项目环境用 `python -m pytest -q tests` 跑 [离线测试](tests/test_android_device.py)。无真机时明确区分模拟结果和真机结果。
