"""本机 Claude Code、Codex：查找、读可选模型、用命令行出文字 / 出图。

- 只调用它们的命令行，用本机已登录的账号；不读取、不回显登录凭据。
- 提示词一律从标准输入传，不放进命令行参数：找不到 claude.exe 时退回 claude.cmd，
  .cmd 经 cmd.exe 转一道，参数里的引号、换行容易被转坏（2026-12-08 用户定：有 exe 用 exe，没有用 cmd）。
- Codex 出图：exec --json 让 Codex 用内置出图工具，只从本次会话的出图目录取图，取完删掉会话原图。
- Claude Code 只要文字：关掉全部工具和插件服务、不存会话。
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

logger = logging.getLogger(__name__)

TEXT_TIMEOUT = 300
IMAGE_TIMEOUT = 900
# 同一个工具同时最多跑几个（多台手机同时创作时排队），太多容易被限流
MAX_PARALLEL = 2
CODEX_EFFORT = "high"  # 全局设成最高档时太慢、容易超时
CLAUDE_ALIASES = ("fable", "opus", "sonnet", "haiku")
# 替掉 Claude Code 默认的写代码用系统提示词；固定英文，不含调用方内容，经 .cmd 也不会被转坏
CLAUDE_SYSTEM = "You are a writing assistant. Follow the user's instructions and reply with the requested content only."
THREAD_PATTERN = re.compile(r"^[a-f0-9-]{36}$")
IMAGE_SCHEMA = {
    "type": "object",
    "properties": {"image_path": {"type": "string"}, "error": {"type": "string"}},
    "required": ["image_path", "error"],
    "additionalProperties": False,
}
IMAGE_PROMPT = (
    "请使用内置 image_gen/imagegen 工具完成下面的图片任务，只生成一张最终图片。\n"
    "禁止调用外部 API、运行脚本绘图或安装依赖。不要使用 shell 或复制图片。\n"
    "图片由内置工具自动保存；最终 JSON 的 image_path 填该工具生成图片的绝对路径。\n"
    "如果工具不可用，image_path 留空，在 error 中说明；不要伪造路径。\n\n"
)

_slots = {"claude": threading.Semaphore(MAX_PARALLEL), "codex": threading.Semaphore(MAX_PARALLEL)}
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


class LocalError(Exception):
    """给用户看的失败原因（写怎么处理）"""


def _env() -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run(args: list[str], timeout: float, stdin: str | None = None, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(args, check=False, input=stdin, capture_output=True, encoding="utf-8", errors="replace",
                          timeout=timeout, cwd=cwd, env=_env(), creationflags=_NO_WINDOW)


# ---------------- 查找 ----------------

def _first_file(paths) -> Path | None:
    for p in paths:
        if p and Path(p).is_file():
            return Path(p)
    return None


def find_claude() -> Path | None:
    """先找 claude.exe（原生安装），没有再用 npm 装的 claude.cmd"""
    home = Path.home()
    exe = _first_file([home / ".local/bin/claude.exe", shutil.which("claude.exe")])
    if exe:
        return exe
    appdata = os.environ.get("APPDATA")
    return _first_file([shutil.which("claude.cmd"), Path(appdata) / "npm/claude.cmd" if appdata else None])


def find_codex() -> Path | None:
    """PATH → 桌面版 → 独立安装 → npm（不扫整块磁盘）"""
    candidates = [shutil.which("codex.exe")]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates += [Path(local) / rel for rel in ("Programs/OpenAI/Codex/bin/codex.exe",
                                                     "Programs/OpenAI/Codex/resources/codex.exe",
                                                     "Programs/Codex/bin/codex.exe")]
    candidates.append(Path.home() / ".codex/packages/standalone/current/bin/codex.exe")
    roaming = os.environ.get("APPDATA")
    if roaming:
        root = Path(roaming) / "npm/node_modules/@openai"
        for arch, triple in (("x64", "x86_64"), ("arm64", "aarch64")):
            candidates.append(root / f"codex-win32-{arch}/vendor/{triple}-pc-windows-msvc/codex/codex.exe")
            candidates.append(root / f"codex/node_modules/@openai/codex-win32-{arch}/vendor/{triple}-pc-windows-msvc/codex/codex.exe")
    return _first_file(candidates)


def _version(path: Path, pattern: str) -> str:
    try:
        out = _run([str(path), "--version"], timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    m = re.search(pattern, out.stdout or "")
    return m.group(1) if out.returncode == 0 and m else ""


# ---------------- 可选模型（读本机配置） ----------------

def _codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def codex_models() -> tuple[list[str], str]:
    """Codex 的可选模型（models_cache.json 里 visibility=list，按 priority）和当前模型（config.toml）"""
    models: list[str] = []
    try:
        data = json.loads((_codex_home() / "models_cache.json").read_text(encoding="utf-8"))
        items = [m for m in data.get("models", []) if isinstance(m, dict) and m.get("visibility") == "list"
                 and isinstance(m.get("slug"), str)]
        models = [m["slug"] for m in sorted(items, key=lambda m: m.get("priority") or 999)]
    except (OSError, ValueError, AttributeError):
        pass
    current = ""
    try:
        for line in (_codex_home() / "config.toml").read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith("["):
                break  # 只看文件开头的全局项
            m = re.match(r'\s*model\s*=\s*"([^"]+)"', line)
            if m:
                current = m.group(1)
    except OSError:
        pass
    if current and current not in models:
        models.insert(0, current)
    return models, current


def claude_models() -> tuple[list[str], str]:
    """Claude Code 的模型：别名清单 + 当前设置（~/.claude/settings.json 的 model）"""
    current = ""
    try:
        data = json.loads((Path.home() / ".claude/settings.json").read_text(encoding="utf-8"))
        if isinstance(data.get("model"), str):
            current = data["model"]
    except (OSError, ValueError, AttributeError):
        pass
    return list(CLAUDE_ALIASES), current


def detect() -> dict:
    """两个工具的检测结果：{local-claude: {...}, local-codex: {...}}，界面显示用"""
    result = {}
    for pid, find, pattern, models in (
            ("local-claude", find_claude, r"(\d+\.\d+[\w.]*)", claude_models),
            ("local-codex", find_codex, r"codex-cli\s+([\w.+-]+)", codex_models)):
        path = find()
        version = _version(path, pattern) if path else ""
        names, current = models() if version else ([], "")
        result[pid] = {"found": bool(version), "path": str(path or ""), "version": version,
                       "models": names, "current": current}
    return result


# ---------------- 调用 ----------------

def _fail_text(out: subprocess.CompletedProcess, name: str) -> str:
    text = ((out.stderr or "") + (out.stdout or "")).lower()
    if any(w in text for w in ("login", "log in", "logged", "auth", "unauthorized", "登录")):
        return f"{name} 没有登录，请先在命令行里登录 {name}"
    if any(w in text for w in ("rate limit", "usage limit", "quota", "429")):
        return f"{name} 额度用完或请求太频繁，请稍后再试"
    return f"{name} 运行失败，请在命令行里确认 {name} 能正常使用"


def claude_text(exe: Path, prompt: str, model: str = "", timeout: float = TEXT_TIMEOUT) -> str:
    args = [str(exe), "-p", "--output-format", "json", "--tools", "", "--no-session-persistence",
            "--strict-mcp-config", "--setting-sources", "user", "--permission-mode", "dontAsk", "--no-chrome",
            "--system-prompt", CLAUDE_SYSTEM]
    if model:
        args += ["--model", model]
    with _slots["claude"], tempfile.TemporaryDirectory(prefix="xhs_ai_") as work:
        try:
            out = _run(args, timeout=timeout, stdin=prompt, cwd=Path(work))
        except subprocess.TimeoutExpired:
            raise LocalError("Claude Code 超时没有回复，请稍后再试") from None
        except OSError:
            raise LocalError("Claude Code 启动失败，请在设置 → AI 里点重新检测") from None
    try:
        data = json.loads(out.stdout)
    except ValueError:
        data = None
    if out.returncode != 0 or not isinstance(data, dict) or data.get("is_error"):
        logger.warning("Claude Code 失败 code=%s stdout=%s stderr=%s", out.returncode, (out.stdout or "")[-800:],
                       (out.stderr or "")[-800:])
        raise LocalError(_fail_text(out, "Claude Code"))
    text = data.get("result")
    if not isinstance(text, str) or not text.strip():
        raise LocalError("Claude Code 没有返回内容，请重试")
    return text.strip()


def _codex_args(exe: Path, work: Path, model: str) -> list[str]:
    args = [str(exe), "exec", "--json", "--ephemeral", "--skip-git-repo-check", "--sandbox", "read-only",
            "--color", "never", "-C", str(work), "-c", 'approval_policy="never"',
            "-c", f'model_reasoning_effort="{CODEX_EFFORT}"']
    if model:
        args += ["--model", model]
    return args


def codex_text(exe: Path, prompt: str, model: str = "", timeout: float = TEXT_TIMEOUT) -> str:
    with _slots["codex"], tempfile.TemporaryDirectory(prefix="xhs_ai_") as tmp:
        work = Path(tmp)
        final = work / "final.txt"
        args = _codex_args(exe, work, model) + ["--output-last-message", str(final), "-"]
        try:
            out = _run(args, timeout=timeout, stdin=prompt, cwd=work)
        except subprocess.TimeoutExpired:
            raise LocalError("Codex 超时没有回复，请稍后再试") from None
        except OSError:
            raise LocalError("Codex 启动失败，请在设置 → AI 里点重新检测") from None
        text = final.read_text(encoding="utf-8").strip() if final.is_file() else ""
    if out.returncode != 0 or not text:
        logger.warning("Codex 失败 code=%s stdout=%s stderr=%s", out.returncode, (out.stdout or "")[-800:],
                       (out.stderr or "")[-800:])
        raise LocalError(_turn_failure(out.stdout) or _fail_text(out, "Codex"))
    return text


def _events(stdout: str):
    for line in (stdout or "").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            yield event


def _turn_failure(stdout: str) -> str:
    for event in _events(stdout):
        if event.get("type") == "turn.failed":
            error = event.get("error")
            message = error.get("message") if isinstance(error, dict) else None
            if isinstance(message, str) and message.strip():
                return "Codex 报错：" + message.strip()[:200]
    return ""


def _thread_id(stdout: str) -> str:
    for event in _events(stdout):
        if event.get("type") == "thread.started":
            tid = event.get("thread_id")
            return tid if isinstance(tid, str) and THREAD_PATTERN.fullmatch(tid) else ""
    return ""


def codex_image(exe: Path, prompt: str, out_path: Path, model: str = "", timeout: float = IMAGE_TIMEOUT) -> Path:
    """让 Codex 用内置出图工具出一张图，复制到 out_path；只认本次会话出图目录里的文件"""
    started = time.time()
    with _slots["codex"], tempfile.TemporaryDirectory(prefix="xhs_ai_") as tmp:
        work = Path(tmp)
        (work / "schema.json").write_text(json.dumps(IMAGE_SCHEMA), encoding="utf-8")
        final = work / "final.json"
        args = _codex_args(exe, work, model) + ["--output-schema", str(work / "schema.json"),
                                                "--output-last-message", str(final), "-"]
        try:
            out = _run(args, timeout=timeout, stdin=IMAGE_PROMPT + prompt, cwd=work)
        except subprocess.TimeoutExpired:
            raise LocalError("Codex 出图超时，请稍后再试") from None
        except OSError:
            raise LocalError("Codex 启动失败，请在设置 → AI 里点重新检测") from None
        try:
            message = json.loads(final.read_text(encoding="utf-8")) if final.is_file() else {}
        except ValueError:
            message = {}
    thread = _thread_id(out.stdout)
    image = message.get("image_path") if isinstance(message, dict) else None
    if out.returncode != 0 or not image or not thread:
        logger.warning("Codex 出图失败 code=%s final=%s stderr=%s", out.returncode, message, (out.stderr or "")[-800:])
        reason = (message.get("error") if isinstance(message, dict) else "") or _turn_failure(out.stdout)
        raise LocalError("Codex 没有出图：" + reason[:200] if reason else _fail_text(out, "Codex"))
    allowed = (_codex_home() / "generated_images" / thread).resolve()
    source = Path(image)
    if (not source.is_absolute() or source.is_symlink() or not source.resolve().is_relative_to(allowed)
            or not source.is_file() or source.stat().st_mtime < started - 2):
        raise LocalError("Codex 返回的图片不是本次生成的，请重试")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, out_path)
    _discard_session(thread)
    return out_path


def _discard_session(thread: str) -> None:
    """成品已复制出来，删掉 Codex 另存的本次会话原图；删不掉只记日志"""
    root = _codex_home() / "generated_images"
    target = root / thread
    try:
        if target.is_dir() and not target.is_symlink() and target.resolve().parent == root.resolve():
            shutil.rmtree(target)
    except OSError:
        logger.warning("删除 Codex 会话原图失败：%s", target, exc_info=True)


def codex_image_ready(exe: Path) -> tuple[bool, str]:
    """只读检查：ChatGPT 账号登录 + 出图功能打开（不出图、不扣额度）"""
    try:
        login = _run([str(exe), "login", "status"], timeout=15)
        features = _run([str(exe), "features", "list"], timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return False, "Codex 检查失败，请在命令行里确认 Codex 能正常使用"
    if login.returncode != 0 or "chatgpt" not in ((login.stdout or "") + (login.stderr or "")).lower():
        return False, "Codex 要用 ChatGPT 账号登录才能出图"
    if features.returncode != 0 or not re.search(r"^image_generation\s+.*\btrue\s*$", features.stdout or "", re.MULTILINE):
        return False, "Codex 的出图功能没打开，请在命令行运行 codex features enable image_generation"
    return True, "Codex 已登录，出图功能已打开"
