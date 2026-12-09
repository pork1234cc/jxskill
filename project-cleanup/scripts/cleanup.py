"""项目清理：scan 扫出可能可删的文件供判断，run 按项目的 cleanup.toml 规则删除。只用标准库，Python 3.11+。

  python cleanup.py scan [--root 项目目录] [--json]
  python cleanup.py run [--config cleanup.toml] [--apply] [--quiet]

踩坑：
- 在用的构建目录可能由环境变量指定（如 next start 的 distDir），命令行里看不到，要用 protect_json 从项目的重启记录里读。
- 删了目录，项目里引用它的行（如 tsconfig.json 的 include）要一起清（refs），否则越积越多。
- urllib 在 Windows 会读系统代理（Clash 等），健康检查已关掉代理。
- Windows 只读文件 rmtree 会失败，先去掉只读再删。
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, OSError):
    pass

# 名字里的日期/时间戳：20261027、20261027-124259、20261121-204539-519、2026-10-27
STAMP = re.compile(r"(?<!\d)20\d{2}-?\d{2}-?\d{2}(?:[-_T]?\d{4,6})?(?:-\d{1,3})?(?!\d)")
CACHE_NAMES = {"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", ".turbo", ".parcel-cache"}
BUILD_NAMES = {"dist", "build", "out", "target", ".next", ".nuxt", ".output", ".svelte-kit"}
SKIP_DIRS = {".git", "node_modules"}
DB_FILE = re.compile(r"\.(sqlite3?|db|bak|dump)(-wal|-shm)?$", re.IGNORECASE)
BACKUP_WORD = re.compile(r"backup|before|rehearsal|dry-run|restore|snapshot|备份|(?<![a-z])(bak|pre)(?![a-z])", re.IGNORECASE)
LOG_FILE = re.compile(r"\.log(\.\d+)?$", re.IGNORECASE)
MB = 1024 * 1024
LARGE = 100 * MB
OLD_LOG_DAYS = 30


def human(n: float) -> str:
    for unit in ("B", "K", "M"):
        if n < 1024:
            return f"{n:.0f}{unit}" if unit != "M" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.2f}G"


def day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def norm(text: str) -> str:
    return text.replace("/", "\\").lower() if os.name == "nt" else text


NO_PROCESS = "取不到进程命令行，“在用（进程）”保护无效，正在用的目录也可能被列为可删"


def running_commands() -> list[str] | None:
    """所有进程的命令行，用来判断目录是否正在被使用；取不到时返回 None。"""
    if os.name == "nt":
        cmd = [
            "powershell", "-NoProfile", "-Command",
            (
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                "Get-CimInstance Win32_Process | ForEach-Object { $_.CommandLine }"
            ),
        ]
    else:
        cmd = ["ps", "-eo", "args"]
    try:
        result = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=60, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    lines = [norm(line) for line in (result.stdout or "").splitlines() if line.strip()]
    # 至少有本进程自己，一行都没有说明没取到
    if result.returncode != 0 or not lines:
        return None
    return lines


def in_use(path: Path, commands: list[str]) -> bool:
    key = norm(str(path))
    return any(key in c for c in commands)


def tracked_paths(root: Path) -> set[str]:
    """git 跟踪的文件及其所有上级目录（相对 root，/ 分隔）；不是 git 仓库时为空。"""
    try:
        result = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=120, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    if result.returncode != 0:
        return set()
    paths: set[str] = set()
    for name in result.stdout.split("\0"):
        parts = name.split("/") if name else []
        for i in range(1, len(parts) + 1):
            paths.add("/".join(parts[:i]))
    return paths


def size_of(path: Path) -> int:
    if path.is_symlink():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for base, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(base, name)).st_size
            except OSError:
                pass
    return total


def mtime_of(path: Path) -> float:
    try:
        return path.lstat().st_mtime
    except OSError:
        return 0.0


# ---------------------------------------------------------------- scan


@dataclass
class Entry:
    path: str
    size: int
    modified: str
    in_use: bool = False
    tracked: bool = False
    mtime: float = 0.0


@dataclass
class Finding:
    kind: str  # cache / series / build / backup / log / large
    title: str
    size: int
    entries: list[Entry] = field(default_factory=list)
    note: str = ""


def _join(base: str, name: str) -> str:
    return f"{base}/{name}" if base else name


def _parent(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else ""


def _name(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def scan(root: Path, commands: list[str] | None = None, tracked: set[str] | None = None) -> dict:
    root = root.absolute()
    warnings: list[str] = []
    if commands is None:
        commands = running_commands()
        if commands is None:
            warnings.append("取不到进程命令行，正在用的目录不会标 ★在用")
            commands = []
    tracked = tracked_paths(root) if tracked is None else tracked

    dirs: list[str] = []
    files: dict[str, tuple[int, float]] = {}
    own: dict[str, int] = {}
    children: dict[str, list[str]] = {}
    skipped: list[str] = []
    for base, subdirs, names in os.walk(root):
        rel = Path(base).relative_to(root).as_posix()
        rel = "" if rel == "." else rel
        kept = []
        for d in subdirs:
            full = Path(base, d)
            if d in SKIP_DIRS or full.is_symlink() or (full / "pyvenv.cfg").is_file():
                skipped.append(_join(rel, d))
            else:
                kept.append(d)
        subdirs[:] = kept
        dirs.append(rel)
        children[rel] = [_join(rel, d) for d in kept]
        total = 0
        for name in names:
            try:
                st = os.lstat(os.path.join(base, name))
            except OSError:
                continue
            files[_join(rel, name)] = (st.st_size, st.st_mtime)
            children[rel].append(_join(rel, name))
            total += st.st_size
        own[rel] = total

    sizes = dict(own)
    for d in sorted(dirs, key=lambda x: x.count("/") if x else -1, reverse=True):
        if d:
            sizes[_parent(d)] += sizes[d]
    is_dir = set(dirs)

    def size(p: str) -> int:
        return sizes[p] if p in is_dir else files[p][0]

    def entry(p: str) -> Entry:
        modified = files[p][1] if p in files else mtime_of(root / p)
        return Entry(p, size(p), day(modified), in_use(root / p, commands), p in tracked, modified)

    claimed: set[str] = set()

    def is_claimed(p: str) -> bool:
        while p:
            if p in claimed:
                return True
            p = _parent(p)
        return False

    def free(p: str) -> bool:
        return p not in tracked and not is_claimed(p)

    findings: list[Finding] = []
    by_depth = sorted(dirs, key=lambda x: (x.count("/") if x else -1, x))

    caches = [d for d in by_depth if d and _name(d) in CACHE_NAMES and free(d)]
    claimed.update(caches)
    if caches:
        findings.append(Finding("cache", f"缓存（{len(caches)} 处）", sum(sizes[d] for d in caches),
                                [entry(d) for d in caches]))

    logs: dict[str, list[str]] = {}
    for p in files:
        if LOG_FILE.search(_name(p)) and free(p):
            logs.setdefault(_parent(p), []).append(p)
    # 任务目录里零散的一两个日志算任务数据，不单独列
    logs = {d: m for d, m in logs.items() if len(m) >= 3 or sum(files[p][0] for p in m) >= MB}
    for members in logs.values():
        claimed.update(members)
    cutoff = time.time() - OLD_LOG_DAYS * 86400
    for parent, members in sorted(logs.items()):
        old = [p for p in members if files[p][1] < cutoff]
        findings.append(Finding(
            "log", f"日志 {parent or '.'}（{len(members)} 个）", sum(files[p][0] for p in members), [],
            f"{OLD_LOG_DAYS} 天前的 {len(old)} 个，共 {human(sum(files[p][0] for p in old))}"))

    for parent in by_depth:
        if is_claimed(parent):
            continue
        stamped = [c for c in children[parent] if STAMP.search(_name(c)) and free(c)]
        groups: dict[str, list[str]] = {}
        for c in stamped:
            groups.setdefault(STAMP.sub("<时间>", _name(c)), []).append(c)
        loose: dict[str, list[str]] = {}
        for stem, members in groups.items():
            if len(members) >= 2:
                findings.append(_series(parent, stem, members, entry, ""))
                claimed.update(members)
            else:
                family = re.match(r"\.?[^-_.]+", _name(members[0])).group(0)
                loose.setdefault(family, []).extend(members)
        for family, members in loose.items():
            if len(members) >= 3:
                findings.append(_series(parent, f"{family}*<时间>", members, entry, "名字不完全相同，看是不是同一类"))
                claimed.update(members)

    builds = [d for d in by_depth if d and free(d) and (
        _name(d) in BUILD_NAMES or _name(d).startswith(".next") or _name(d).endswith(".egg-info"))]
    for d in builds:
        if not is_claimed(d):
            claimed.add(d)
            findings.append(Finding("build", f"构建输出 {d}", sizes[d], [entry(d)]))

    backups = []
    for p in by_depth[1:] + sorted(files):
        if not free(p) or size(p) < MB:
            continue
        name = _name(p)
        if (p in files and DB_FILE.search(name)) or BACKUP_WORD.search(name):
            backups.append(p)
            claimed.add(p)
    if backups:
        backups.sort(key=size, reverse=True)
        findings.append(Finding("backup", f"数据库与备份（{len(backups)} 个）", sum(size(p) for p in backups),
                                [entry(p) for p in backups],
                                "名字不带备份字样的数据库可能是正式库，要看代码确认"))

    # 扣掉已归类部分后仍然很大的目录：最多往下看 3 层，子项很多的目录（订单、任务集合）整体算一项
    loose_size: dict[str, int] = {}
    for d in sorted(dirs, key=lambda x: x.count("/") if x else -1, reverse=True):
        if is_claimed(d):
            loose_size[d] = 0
            continue
        loose_size[d] = sum(files[c][0] for c in children[d] if c in files and not is_claimed(c)) + sum(
            loose_size[c] for c in children[d] if c in is_dir)

    def loose_of(p: str) -> int:
        return loose_size[p] if p in is_dir else 0 if is_claimed(p) else files[p][0]

    def top(d: str) -> list[Entry]:
        kids = sorted((c for c in children[d] if loose_of(c)), key=loose_of, reverse=True)
        return [entry(c) for c in kids[:8]]

    def large(d: str, depth: int) -> None:
        big = [c for c in children[d] if c in is_dir and loose_size[c] >= LARGE]
        many = len(children[d]) >= 10 and max(map(loose_of, children[d])) < loose_size[d] * 0.3
        if depth >= 3 or many or not big:
            note = f"共 {len(children[d])} 项，下面是最大的几项；看代码判断是不是业务数据"
            findings.append(Finding("large", f"未归类大目录 {d}", loose_size[d], top(d), note))
            return
        for c in big:
            large(c, depth + 1)
        rest = loose_size[d] - sum(loose_size[c] for c in big)
        if rest >= LARGE:
            findings.append(Finding("large", f"未归类大目录 {d}（除上面列出的子目录）", rest, top(d),
                                    "看代码判断是不是业务数据"))

    for c in children[""]:
        if c in is_dir and loose_size[c] >= LARGE:
            large(c, 1)

    overview = sorted((entry(c) for c in children[""]), key=lambda e: e.size, reverse=True)
    return {
        "root": str(root),
        "total": sizes[""],
        "skipped": sorted(skipped),
        "warnings": warnings,
        "overview": [asdict(e) for e in overview],
        "findings": [asdict(f) for f in findings],
    }


def _series(parent: str, stem: str, members: list[str], entry, note: str) -> Finding:
    items = sorted((entry(m) for m in members), key=lambda e: e.mtime, reverse=True)
    where = f"{parent}/" if parent else ""
    return Finding("series", f"同类多版本 {where}{stem}（{len(items)} 个）", sum(e.size for e in items), items, note)


KIND_ORDER = ["series", "build", "backup", "large", "log", "cache"]


def render_scan(report: dict, limit: int = 30) -> str:
    lines = [f"项目：{report['root']}（已扫 {human(report['total'])}）"]
    lines.extend(f"警告：{w}" for w in report.get("warnings", []))
    if report["skipped"]:
        lines.append("未扫描：" + "、".join(report["skipped"]))
    lines.append("\n== 概览 ==")
    for e in report["overview"][:20]:
        lines.append(f"  {human(e['size']):>8}  {e['path']}{'  [git]' if e['tracked'] else ''}")
    findings = sorted(report["findings"], key=lambda f: (KIND_ORDER.index(f["kind"]), -f["size"]))
    small = [f for f in findings if f["kind"] == "series" and f["size"] < MB]
    for f in findings:
        if f in small:
            continue
        lines.append(f"\n== {f['title']}，共 {human(f['size'])} ==")
        if f["note"]:
            lines.append(f"  {f['note']}")
        for e in f["entries"][:limit]:
            flags = ("  ★在用" if e["in_use"] else "") + ("  [git]" if e["tracked"] else "")
            lines.append(f"  {human(e['size']):>8}  {e['modified']}  {e['path']}{flags}")
        if len(f["entries"]) > limit:
            lines.append(f"  …另 {len(f['entries']) - limit} 个")
    if small:
        lines.append(f"\n== 不到 1M 的同类多版本（{len(small)} 组）==")
        lines.extend(f"  {human(f['size']):>8}  {f['title']}" for f in small)
    return "\n".join(lines)


# ---------------------------------------------------------------- run


@dataclass
class Item:
    rule: str
    path: Path
    rel: str
    size: int
    action: str  # delete / review / keep
    reason: str


class ConfigError(ValueError):
    """cleanup.toml 写错了；遇到时什么都不删。"""


TOP_KEYS = {"root", "health", "protect", "protect_json", "rule"}
RULE_KEYS = {"name", "paths", "exclude", "only", "contains", "group", "keep", "older_than_days", "review", "refs"}
PROTECT_JSON_KEYS = {"glob", "key", "base"}


def load_config(path: Path) -> tuple[Path, dict]:
    try:
        with path.open("rb") as fh:
            cfg = tomllib.load(fh)
    except OSError as exc:
        raise ConfigError(f"读不了配置文件 {path}：{exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"配置文件格式不对：{exc}") from exc
    if not isinstance(cfg.get("root", "."), str):
        raise ConfigError("root 要写成字符串")
    root = (path.parent / cfg.get("root", ".")).resolve()
    if not root.is_dir():
        raise ConfigError(f"root 指向的目录不存在：{root}")
    return root, cfg


def _check_pattern(pattern: str) -> None:
    if Path(pattern).is_absolute() or ".." in Path(pattern).parts:
        raise ConfigError(f"路径规则只能写项目内的相对路径：{pattern}")


def _check_keys(table, allowed: set[str], where: str) -> None:
    if not isinstance(table, dict):
        raise ConfigError(f"{where} 要写成 [[...]] 表")
    # 拼错的字段会被当成没写（例如 keep 拼错就变成一份不留），所以直接报错
    if unknown := sorted(set(table) - allowed):
        raise ConfigError(f"{where} 有不认识的字段：{'、'.join(unknown)}")


def _tables(value, where: str) -> list:
    if not isinstance(value, list):
        raise ConfigError(f"{where} 要写成 [[{where}]] 表")
    return value


def _str_list(value, where: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise ConfigError(f'{where} 要写成字符串列表，例如 ["dist/*"]')
    return value


def check_config(cfg: dict) -> None:
    """检查规则写法，写错时抛 ConfigError。"""
    _check_keys(cfg, TOP_KEYS, "配置文件")
    _str_list(cfg.get("health", []), "health")
    for g in _str_list(cfg.get("protect", []), "protect"):
        _check_pattern(g)
    for spec in _tables(cfg.get("protect_json", []), "protect_json"):
        _check_keys(spec, PROTECT_JSON_KEYS, "protect_json")
        for key in ("glob", "key"):
            if not isinstance(spec.get(key), str) or not spec[key]:
                raise ConfigError(f"protect_json 缺少 {key}")
        if not isinstance(spec.get("base", ""), str):
            raise ConfigError("protect_json 的 base 要写成字符串")
        _check_pattern(spec["glob"])
    names: set[str] = set()
    for rule in _tables(cfg.get("rule", []), "rule"):
        _check_keys(rule, RULE_KEYS, "[[rule]]")
        name = rule.get("name")
        if not isinstance(name, str) or not name:
            raise ConfigError("每条 [[rule]] 都要有 name")
        if name in names:
            raise ConfigError(f"规则名重复：{name}")
        names.add(name)
        if not rule.get("paths"):
            raise ConfigError(f"规则「{name}」缺少 paths")
        for key in ("paths", "exclude", "refs"):
            for p in _str_list(rule.get(key, []), f"规则「{name}」的 {key}"):
                _check_pattern(p)
        keep, days = rule.get("keep", 0), rule.get("older_than_days", 0)
        if type(keep) is not int or keep < 0:
            raise ConfigError(f"规则「{name}」的 keep 要写成不小于 0 的整数")
        if type(days) not in (int, float) or days < 0:
            raise ConfigError(f"规则「{name}」的 older_than_days 要写成不小于 0 的数")
        if rule.get("only") not in (None, "dir", "file"):
            raise ConfigError(f'规则「{name}」的 only 只能是 "dir" 或 "file"')
        if not isinstance(rule.get("contains", ""), str) or not isinstance(rule.get("review", False), bool):
            raise ConfigError(f"规则「{name}」的 contains 要写成字符串，review 要写成 true/false")
        if "group" in rule:
            try:
                re.compile(rule["group"])
            except (re.error, TypeError) as exc:
                raise ConfigError(f"规则「{name}」的 group 不是有效的正则：{exc}") from exc


def _json_value(data, key: str):
    for part in key.split("."):
        data = data.get(part) if isinstance(data, dict) else None
    return data


def protected_paths(root: Path, cfg: dict) -> list[Path]:
    """protect_json：取最新一个匹配文件里 key 的值，拼上 base 得到在用路径。"""
    paths = []
    for spec in cfg.get("protect_json", []):
        _check_pattern(spec["glob"])
        found = sorted(root.glob(spec["glob"]), key=mtime_of)
        if not found:
            continue
        try:
            value = _json_value(json.loads(found[-1].read_text(encoding="utf-8")), spec["key"])
        except (OSError, ValueError):
            continue
        if isinstance(value, str) and value:
            paths.append(Path(os.path.normpath(root / spec.get("base", "") / value)))
    return paths


def _protect_reason(path: Path, rel: str, globs: list[str], held: list[Path], commands: list[str],
                    tracked: set[str]) -> str:
    if (rel.lower() if os.name == "nt" else rel) in tracked:
        return "git 跟踪"
    parts = rel.split("/")
    for g in globs:
        # 自己或任一上级目录被保护：受保护目录里的东西一起保护
        if any(fnmatch.fnmatch("/".join(parts[:i]), g) for i in range(1, len(parts) + 1)):
            return f"受保护（{g}）"
        base = re.split(r"[*?\[]", g, maxsplit=1)[0].rstrip("/")
        if base and (base == rel or base.startswith(rel + "/")):
            return f"含受保护路径（{g}）"
    for p in held:
        if p == path or path in p.parents or p in path.parents:
            return "在用（记录）"
    if in_use(path, commands):
        return "在用（进程）"
    return _inner_reason(path, rel, globs)


def _inner_reason(path: Path, rel: str, globs: list[str]) -> str:
    """目录里有 .git、node_modules、虚拟环境或受保护的路径时不整删，返回原因。"""
    if not path.is_dir() or path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        return ""
    for base, dirs, files in os.walk(path):
        here = Path(base).relative_to(path).as_posix()
        prefix = rel if here == "." else f"{rel}/{here}"
        for name in dirs + files:
            sub = f"{prefix}/{name}"
            # worktree 和子模块里的 .git 是文件
            if name in SKIP_DIRS or (name in dirs and Path(base, name, "pyvenv.cfg").is_file()):
                return f"内含 {sub}"
            for g in globs:
                if fnmatch.fnmatch(sub, g):
                    return f"含受保护路径（{g}）"
    return ""


def _never(root: Path, path: Path) -> bool:
    """.git、node_modules、虚拟环境及其里面的东西，任何规则都不碰；含有它们的目录由 _inner_reason 保留。"""
    rel = path.relative_to(root)
    if any(part in SKIP_DIRS for part in rel.parts):
        return True
    current = root
    for part in rel.parts:
        current = current / part
        if (current / "pyvenv.cfg").is_file():
            return True
    return False


def plan(root: Path, cfg: dict, commands: list[str] | None = None, tracked: set[str] | None = None) -> list[Item]:
    """commands 不传时现取，取不到按空处理（run 会先取并拦住 --apply）；tracked 不传时读 git。"""
    check_config(cfg)
    commands = (running_commands() or []) if commands is None else commands
    tracked = tracked_paths(root) if tracked is None else tracked
    if os.name == "nt":
        tracked = {t.lower() for t in tracked}
    globs = list(cfg.get("protect", []))
    held = protected_paths(root, cfg)
    seen: set[str] = set()
    items: list[Item] = []
    now = time.time()
    for rule in cfg.get("rule", []):
        name = rule["name"]
        found: dict[str, Path] = {}
        for pattern in rule["paths"]:
            _check_pattern(pattern)
            for p in root.glob(pattern):
                p = Path(os.path.normpath(p))
                if p != root and os.path.normcase(str(p)) not in seen:
                    found[os.path.normcase(str(p))] = p
        candidates = []
        for key, p in found.items():
            rel = p.relative_to(root).as_posix()
            if _never(root, p) or any(fnmatch.fnmatch(rel, e) for e in rule.get("exclude", [])):
                continue
            if (rule.get("only") == "dir" and not p.is_dir()) or (rule.get("only") == "file" and not p.is_file()):
                continue
            if rule.get("contains") and not (p.is_dir() and next(p.rglob(rule["contains"]), None)):
                continue
            seen.add(key)
            candidates.append((p, rel))

        pattern = re.compile(rule["group"]) if rule.get("group") else None
        groups: dict[str, list[tuple[Path, str]]] = {}
        for p, rel in candidates:
            m = pattern.search(p.name) if pattern else None
            groups.setdefault(m.group(0) if m else p.name, []).append((p, rel))
        ordered = sorted(groups.values(), key=lambda g: max(mtime_of(p) for p, _ in g), reverse=True)

        keep = int(rule.get("keep", 0))
        days = float(rule.get("older_than_days", 0))
        for i, group in enumerate(ordered):
            for p, rel in group:
                if i < keep:
                    action, reason = "keep", f"最新 {keep} 份内"
                elif days and now - mtime_of(p) < days * 86400:
                    action, reason = "keep", f"未满 {days:g} 天"
                elif why := _protect_reason(p, rel, globs, held, commands, tracked):
                    action, reason = "keep", why
                elif rule.get("review"):
                    action, reason = "review", "需人工确认"
                else:
                    action, reason = "delete", _delete_reason(keep, days)
                items.append(Item(name, p, rel, size_of(p) if action != "keep" else 0, action, reason))
    return items


def _delete_reason(keep: int, days: float) -> str:
    parts = ([f"超出保留的最新 {keep} 份"] if keep else []) + ([f"超过 {days:g} 天"] if days else [])
    return "，".join(parts) or "匹配规则"


def _force(func, path, _exc) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def remove(path: Path) -> None:
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
        try:
            os.unlink(path)
        except OSError:
            os.rmdir(path)
    elif path.is_dir():
        if sys.version_info >= (3, 12):
            shutil.rmtree(path, onexc=_force)
        else:
            shutil.rmtree(path, onerror=_force)
    elif path.exists():
        try:
            path.unlink()
        except PermissionError:
            os.chmod(path, stat.S_IWRITE)
            path.unlink()


def _ref_marks(names: list[str]) -> list[re.Pattern]:
    return [re.compile(r"(?<![\w.-])" + re.escape(n) + r"(?![\w.-])") for n in names]


def ref_hits(file: Path, names: list[str]) -> list[str]:
    """文件里引用这些名字的行，也就是 clean_refs 会删掉的行，供 dry-run 预览。"""
    if not file.is_file() or not names:
        return []
    marks = _ref_marks(names)
    return [line for line in file.read_bytes().decode("utf-8").splitlines() if any(m.search(line) for m in marks)]


def preview_refs(root: Path, cfg: dict, items: list[Item]) -> list[str]:
    lines = []
    for rule in cfg.get("rule", []):
        names = [i.path.name for i in items if i.rule == rule["name"] and i.action == "delete"]
        for ref in rule.get("refs", []):
            lines.extend(f"  {ref}：{line.strip()}" for line in ref_hits(root / ref, names))
    return lines


def clean_refs(file: Path, names: list[str]) -> int:
    """删掉文件里引用这些名字的行；JSON 顺手去掉因此多出来的结尾逗号。返回删掉的行数。"""
    if not file.is_file() or not names:
        return 0
    raw = file.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in raw else "\n"
    marks = _ref_marks(names)
    lines = raw.split(newline)
    kept = [line for line in lines if not any(m.search(line) for m in marks)]
    if len(kept) == len(lines):
        return 0
    text = newline.join(kept)
    if file.suffix.lower() == ".json":
        text = re.sub(r",(\s*[\]}])", r"\1", text)
    file.write_bytes(text.encode("utf-8"))
    return len(lines) - len(kept)


def check_health(urls: list[str]) -> list[tuple[str, int | None]]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    results = []
    for url in urls:
        try:
            with opener.open(url, timeout=15) as response:
                results.append((url, response.status))
        except urllib.error.HTTPError as exc:
            results.append((url, exc.code))
        except (urllib.error.URLError, OSError):
            results.append((url, None))
    return results


def apply(root: Path, cfg: dict, items: list[Item]) -> tuple[int, list[str], int]:
    """删除计划里的 delete 项，清引用。返回（腾出字节，失败列表，清掉的引用行数）。"""
    freed, failed, deleted = 0, [], {}
    for item in items:
        if item.action != "delete":
            continue
        if item.path == root or root not in item.path.parents:
            failed.append(f"{item.rel}：不在项目目录内，跳过")
            continue
        try:
            remove(item.path)
        except OSError as exc:
            failed.append(f"{item.rel}：{exc}")
            continue
        freed += item.size
        deleted.setdefault(item.rule, []).append(item.path.name)
    refs = 0
    for rule in cfg.get("rule", []):
        for ref in rule.get("refs", []):
            refs += clean_refs(root / ref, deleted.get(rule["name"], []))
    return freed, failed, refs


def render_plan(items: list[Item]) -> str:
    lines = []
    for rule in dict.fromkeys(i.rule for i in items):
        group = [i for i in items if i.rule == rule]
        lines.append(f"\n== {rule} ==")
        lines.extend(f"  删除  {human(i.size):>8}  {i.rel}  {i.reason}" for i in group if i.action == "delete")
        lines.extend(f"  待确认  {human(i.size):>8}  {i.rel}" for i in group if i.action == "review")
        routine: dict[str, int] = {}
        for i in group:
            if i.action != "keep":
                continue
            if i.reason.startswith(("最新", "未满")):
                routine[i.reason] = routine.get(i.reason, 0) + 1
            else:
                lines.append(f"  保留  {i.rel}  {i.reason}")
        lines.extend(f"  保留  {n} 项（{reason}）" for reason, n in routine.items())
    return "\n".join(lines)


# 退出码：0 正常；1 有删除失败；2 删完服务检查不通过；3 配置或参数错误；4 取不到进程列表，拒绝 --apply。3、4 时什么都没删。
EXIT_OK, EXIT_FAILED, EXIT_UNHEALTHY, EXIT_CONFIG, EXIT_NO_PROCESS = 0, 1, 2, 3, 4


def run(config: Path, do_apply: bool, quiet: bool) -> int:
    try:
        root, cfg = load_config(config)
        check_config(cfg)
        commands = running_commands()
        items = plan(root, cfg, commands or [])
    except ConfigError as exc:
        print(f"配置错误，没有删除任何东西：{exc}")
        return EXIT_CONFIG
    todo = [i for i in items if i.action == "delete"]
    review = [i for i in items if i.action == "review"]
    total = sum(i.size for i in todo)
    if not quiet:
        print(f"项目：{root}{render_plan(items)}")
        if ref_lines := preview_refs(root, cfg, todo):
            print("\n== 引用文件里会一起删掉的行 ==\n" + "\n".join(ref_lines))
    if commands is None:
        if do_apply:
            print(f"清理：未执行，{NO_PROCESS}。")
            return EXIT_NO_PROCESS
        print(f"\n警告：{NO_PROCESS}；不能 --apply。")
    if not do_apply:
        print(f"\n将删除 {len(todo)} 项，可腾出 {human(total)}；待人工确认 {len(review)} 项。加 --apply 执行。")
        return EXIT_OK
    freed, failed, refs = apply(root, cfg, items)
    health = check_health(cfg.get("health", [])) if todo else []
    bad = [f"{u} → {code or '连不上'}" for u, code in health if not code or code >= 400]
    summary = f"清理：删除 {len(todo) - len(failed)} 项，腾出 {human(freed)}"
    if refs:
        summary += f"，清掉引用 {refs} 行"
    if review:
        summary += f"；待人工确认 {len(review)} 项（{human(sum(i.size for i in review))}）"
    print(summary if quiet else "\n" + summary)
    for line in failed:
        print(f"  删除失败 {line}")
    for line in bad:
        print(f"  服务异常 {line}")
    return EXIT_UNHEALTHY if bad else EXIT_FAILED if failed else EXIT_OK


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="项目清理")
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="扫描并列出可能可删的文件，不删任何东西")
    s.add_argument("--root", default=".")
    s.add_argument("--json", action="store_true", help="输出 JSON")
    r = sub.add_parser("run", help="按 cleanup.toml 清理；不加 --apply 只列清单")
    r.add_argument("--config", default="cleanup.toml")
    r.add_argument("--apply", action="store_true")
    r.add_argument("--quiet", action="store_true", help="只输出一行结果，供重启、打包脚本调用")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        # 参数写错时 argparse 默认退出码 2，会和“服务检查不通过”混淆
        return EXIT_CONFIG if exc.code else EXIT_OK
    if args.cmd == "scan":
        report = scan(Path(args.root))
        print(json.dumps(report, ensure_ascii=False, indent=1) if args.json else render_scan(report))
        return 0
    return run(Path(args.config), args.apply, args.quiet)


if __name__ == "__main__":
    sys.exit(main())
