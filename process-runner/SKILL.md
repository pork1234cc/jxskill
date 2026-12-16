---
name: process-runner
description: 给 Python 项目接入非交互 CLI、脚本或转码工具的调用，支持工作目录、环境变量、中文输入输出、实时日志、超时和取消时结束子进程树。用于开发或修复本地执行模块，不用于启动常驻服务。
---

# 本地程序执行

把 [process_runner.py](scripts/process_runner.py) 复制到宿主。Python 3.10+，Windows 在宿主环境安装 [requirements.txt](requirements.txt) 中的依赖，其他平台只用标准库。不依赖 Skill 目录。只用于应随本次调用一起结束的进程。

```python
import sys
from threading import Event
from process_runner import run

stop = Event()
logs = []
result = run(
    [sys.executable, "-X", "utf8", "-u", "-c", "print(input())"],
    input_text="中文验证\n",
    timeout=15,
    cancelled=stop.is_set,
    on_line=lambda stream, text: logs.append((stream, text)),
)
assert result.ok and result.stdout.strip() == "中文验证"
```

- 传可执行程序及独立参数，优先用明确路径，不拼 Shell 字符串。Windows 使用可执行程序或解释器运行脚本，不直接调用批处理。打包后 sys.executable 可能是宿主自身，示例仅用于源码环境。
- `cwd` 设工作目录。`env` 默认覆盖继承的环境，`inherit_env=False` 仅传指定变量，注意保留目标需要的系统变量。密钥不放命令行或日志。按目标设置 `encoding`，默认 UTF-8。
- 在工作线程同步执行。on_line 收到 stdout 或 stderr 和去掉换行的文本，回调应快速返回。每个流默认保留末尾 100 万字符，可用 max_chars 调整，截断时 truncated 为 True。只适用于文本，超长单行仍需读到换行或流结束。
- `timeout` 以秒计。其他线程调用 stop.set() 可请求取消，也可传入任意无参布尔函数。reason 为 exited、timeout 或 cancelled，仅正常退出且返回码为零时 ok 为 True。启动前取消时 returncode 为 None。启动、回调或清理异常直接抛出。不会自动重跑。
- Windows 隐藏控制台，使用独立作业对象约束进程树，绑定失败即终止启动。其他系统使用独立会话及进程组。根进程正常退出、超时、取消或回调抛错时收回仍在组内的子进程。不支持需要脱离执行器继续运行的程序、交互终端或自行脱离进程组的服务。

在项目环境用 `python -m pytest -q tests` 跑 [真实子进程测试](tests/test_process_runner.py)。
