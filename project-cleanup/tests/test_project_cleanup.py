"""project_cleanup/cleanup.py 的单元测试：在临时目录里造项目，进程列表用空列表代替。"""

import json
import os
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import cleanup

DAY = 86400
REAL_RUNNING_COMMANDS = cleanup.running_commands


def make(path: Path, size: int = 10, age_days: float = 0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix or size:
        path.write_bytes(b"x" * size)
    else:
        path.mkdir(exist_ok=True)
    stamp = time.time() - age_days * DAY
    os.utime(path, (stamp, stamp))
    return path


def make_dir(path: Path, age_days: float, size: int = 10) -> Path:
    make(path / "data.bin", size, age_days)
    stamp = time.time() - age_days * DAY
    os.utime(path, (stamp, stamp))
    return path


def write_config(root: Path, text: str) -> Path:
    config = root / "cleanup.toml"
    config.write_text(text, encoding="utf-8")
    return config


@pytest.fixture(autouse=True)
def no_processes(monkeypatch):
    monkeypatch.setattr(cleanup, "running_commands", list)


def actions(items):
    return {i.rel: i.action for i in items}


# ---------------------------------------------------------------- scan


def test_scan_finds_series_cache_logs_and_backups(tmp_path):
    for i, day in enumerate(("20261027-124259", "20261030-224034", "20261103-142434")):
        make_dir(tmp_path / "dist" / f"portable-{day}", age_days=10 - i)
    make(tmp_path / "src" / "__pycache__" / "a.pyc")
    for i in range(3):
        make(tmp_path / "logs" / f"run-{i}.log", age_days=40 if i == 0 else 1)
    make(tmp_path / "data" / "before-0029.sqlite3", 2 * cleanup.MB)

    report = cleanup.scan(tmp_path, commands=[], tracked=set())
    kinds = {f["kind"]: f for f in report["findings"]}

    series = kinds["series"]
    assert series["entries"][0]["path"] == "dist/portable-20261103-142434"
    assert len(series["entries"]) == 3
    assert kinds["cache"]["entries"][0]["path"] == "src/__pycache__"
    assert "30 天前的 1 个" in kinds["log"]["note"]
    assert kinds["backup"]["entries"][0]["path"] == "data/before-0029.sqlite3"
    assert "同类多版本" in cleanup.render_scan(report)


def test_scan_skips_tracked_venv_and_marks_in_use(tmp_path):
    make(tmp_path / "keep-20261001" / "a.txt")
    make(tmp_path / "keep-20261002" / "a.txt")
    make(tmp_path / ".venv" / "pyvenv.cfg")
    make(tmp_path / ".venv" / "Lib" / "__pycache__" / "x.pyc")
    make_dir(tmp_path / "build-20261001", 2)
    make_dir(tmp_path / "build-20261002", 1)

    tracked = {"keep-20261001", "keep-20261001/a.txt", "keep-20261002", "keep-20261002/a.txt"}
    running = [cleanup.norm(str(tmp_path / "build-20261002") + "\\x")]
    report = cleanup.scan(tmp_path, commands=running, tracked=tracked)

    assert ".venv" in report["skipped"]
    paths = [e["path"] for f in report["findings"] for e in f["entries"]]
    assert not any(p.startswith(("keep-", ".venv")) for p in paths)
    series = next(f for f in report["findings"] if f["kind"] == "series")
    assert {e["path"]: e["in_use"] for e in series["entries"]} == {"build-20261002": True, "build-20261001": False}


def test_scan_reports_large_collection_as_one_item(tmp_path, monkeypatch):
    monkeypatch.setattr(cleanup, "LARGE", 50)
    for i in range(12):
        make(tmp_path / "data" / "orders" / f"order-{i:02d}" / "img.png", 10)
    report = cleanup.scan(tmp_path, commands=[], tracked=set())
    large = [f for f in report["findings"] if f["kind"] == "large"]
    assert [f["title"] for f in large] == ["未归类大目录 data/orders"]


# ---------------------------------------------------------------- run


def test_plan_keeps_newest_and_groups_by_stamp(tmp_path):
    for i, day in enumerate(("20261027-124259", "20261030-224034", "20261103-142434")):
        make_dir(tmp_path / "dist" / f"portable-{day}", age_days=10 - i)
        make(tmp_path / "dist" / f"setup-{day}.exe", age_days=10 - i)
    root, cfg = cleanup.load_config(write_config(tmp_path, '''
[[rule]]
name = "安装包"
paths = ["dist/*"]
group = '\\d{8}-\\d{6}'
keep = 1
'''))
    items = cleanup.plan(root, cfg, commands=[])
    result = actions(items)
    assert {i.reason for i in items if i.action == "delete"} == {"超出保留的最新 1 份"}
    assert result["dist/portable-20261103-142434"] == "keep"
    assert result["dist/setup-20261103-142434.exe"] == "keep"
    assert result["dist/portable-20261027-124259"] == "delete"
    assert result["dist/setup-20261030-224034.exe"] == "delete"


def test_plan_protection_age_contains_review(tmp_path):
    make_dir(tmp_path / "front" / ".next-a", 5)
    make_dir(tmp_path / "front" / ".next-b", 4)
    make_dir(tmp_path / "front" / ".next-c", 3)
    record = make(tmp_path / "records" / "r1" / "restart.json")
    record.write_text(json.dumps({"dist_dir": ".next-a"}), encoding="utf-8")
    make(tmp_path / "records" / "r0" / "db.sqlite3", age_days=9)
    make(tmp_path / "logs" / "old.log", age_days=40)
    make(tmp_path / "logs" / "new.log", age_days=2)
    make_dir(tmp_path / "out" / "psd-test", 1)
    make_dir(tmp_path / "data" / "orders", 30)

    root, cfg = cleanup.load_config(write_config(tmp_path, '''
protect = ["data/**"]
[[protect_json]]
glob = "records/*/restart.json"
key = "dist_dir"
base = "front"

[[rule]]
name = "构建"
paths = ["front/.next-*"]
keep = 1

[[rule]]
name = "备份"
paths = ["records/*"]
contains = "*.sqlite3"

[[rule]]
name = "日志"
paths = ["logs/*"]
older_than_days = 30

[[rule]]
name = "样张"
paths = ["out/*"]
review = true

[[rule]]
name = "误写"
paths = ["data/*"]
'''))
    items = cleanup.plan(root, cfg, commands=[])
    result = actions(items)
    assert result["front/.next-c"] == "keep"
    assert result["front/.next-a"] == "keep"  # 重启记录里在用
    assert result["front/.next-b"] == "delete"
    assert result["records/r0"] == "delete"
    assert "records/r1" not in result  # 不含数据库，不算候选
    assert result["logs/old.log"] == "delete"
    assert result["logs/new.log"] == "keep"
    assert result["out/psd-test"] == "review"
    assert result["data/orders"] == "keep"
    reasons = {i.rel: i.reason for i in items}
    assert reasons["front/.next-a"] == "在用（记录）"


def test_plan_never_touches_venv_git_node_modules(tmp_path):
    make(tmp_path / ".venv" / "pyvenv.cfg")
    make(tmp_path / ".venv" / "Lib" / "__pycache__" / "x.pyc")
    make(tmp_path / "web" / "node_modules" / "pkg" / "__pycache__" / "x.pyc")
    make(tmp_path / "src" / "__pycache__" / "x.pyc")
    root, cfg = cleanup.load_config(write_config(tmp_path, '''
[[rule]]
name = "缓存"
paths = ["**/__pycache__"]
'''))
    assert actions(cleanup.plan(root, cfg, commands=[])) == {"src/__pycache__": "delete"}


def test_plan_rejects_paths_outside_project(tmp_path):
    root, cfg = cleanup.load_config(write_config(tmp_path, '''
[[rule]]
name = "越界"
paths = ["../*"]
'''))
    with pytest.raises(ValueError):
        cleanup.plan(root, cfg, commands=[])


def test_plan_protect_covers_descendants_and_ancestors(tmp_path):
    make(tmp_path / "storage" / "orders" / "a.bak")
    make(tmp_path / "data" / "x" / "photos" / "1.png")
    make(tmp_path / "data" / "y" / "tmp.bin")
    root, cfg = cleanup.load_config(write_config(tmp_path, '''
protect = ["storage/orders", "**/photos/**"]

[[rule]]
name = "备份"
paths = ["**/*.bak"]

[[rule]]
name = "数据"
paths = ["data/*"]
'''))
    items = cleanup.plan(root, cfg, commands=[])
    result = actions(items)
    assert result["storage/orders/a.bak"] == "keep"  # 受保护目录里的东西
    assert result["data/x"] == "keep"  # 里面有受保护的东西，不能整删
    assert result["data/y"] == "delete"
    assert (root / "data" / "x").exists()


def test_plan_keeps_dirs_holding_git_venv_node_modules(tmp_path):
    make(tmp_path / "work" / "a" / ".git" / "HEAD")
    make(tmp_path / "work" / "b" / "env" / "pyvenv.cfg")
    make(tmp_path / "work" / "c" / "web" / "node_modules" / "x.js")
    make(tmp_path / "work" / "d" / ".git")  # git worktree 里 .git 是文件
    make(tmp_path / "work" / "e" / "junk.txt")
    root, cfg = cleanup.load_config(write_config(tmp_path, '''
[[rule]]
name = "工作目录"
paths = ["work/*"]
'''))
    assert actions(cleanup.plan(root, cfg, commands=[])) == {
        "work/a": "keep", "work/b": "keep", "work/c": "keep", "work/d": "keep", "work/e": "delete",
    }


def test_plan_skips_git_tracked(tmp_path):
    make(tmp_path / "out" / "a.log")
    make(tmp_path / "out" / "b.log")
    make(tmp_path / "keep" / "c.txt")
    root, cfg = cleanup.load_config(write_config(tmp_path, '''
[[rule]]
name = "输出"
paths = ["out/*", "keep"]
'''))
    items = cleanup.plan(root, cfg, commands=[], tracked={"out", "out/a.log", "keep", "keep/c.txt"})
    assert actions(items) == {"out/a.log": "keep", "out/b.log": "delete", "keep": "keep"}
    assert {i.rel: i.reason for i in items}["out/a.log"] == "git 跟踪"


def test_running_commands_failure_returns_none(monkeypatch):
    def broken(*_args, **_kwargs):
        raise OSError("不能运行")

    monkeypatch.setattr(cleanup.subprocess, "run", broken)
    assert REAL_RUNNING_COMMANDS() is None


def test_run_refuses_apply_without_process_list(tmp_path, monkeypatch, capsys):
    make(tmp_path / "logs" / "old.log", age_days=40)
    config = write_config(tmp_path, '''
[[rule]]
name = "日志"
paths = ["logs/*"]
''')
    monkeypatch.setattr(cleanup, "running_commands", lambda: None)
    assert cleanup.run(config, do_apply=False, quiet=False) == 0
    assert "取不到进程" in capsys.readouterr().out
    assert cleanup.run(config, do_apply=True, quiet=True) == 4
    assert (tmp_path / "logs" / "old.log").exists()
    assert "取不到进程" in capsys.readouterr().out
    report = cleanup.scan(tmp_path, tracked=set())
    assert report["warnings"] and "取不到进程" in cleanup.render_scan(report)


@pytest.mark.parametrize("text", [
    None,  # 配置文件不存在
    "not toml [[",
    '[[rule]]\nname = "x"\npaths = "dist/*"\n',  # 写成字符串会被逐字符当规则
    '[[rule]]\nname = "x"\npaths = ["dist/*"]\nkepp = 2\n',  # 字段拼错，keep 会变成 0
    '[[rule]]\nname = "x"\npaths = ["../*"]\n',
    '[[rule]]\nname = "x"\npaths = ["dist/*"]\ngroup = "("\n',
    'root = "nowhere"\n',
])
def test_run_config_error_exit_code(tmp_path, text, capsys):
    make(tmp_path / "dist" / "a.txt")
    config = tmp_path / "missing.toml" if text is None else write_config(tmp_path, text)
    assert cleanup.run(config, do_apply=True, quiet=True) == 3
    assert (tmp_path / "dist" / "a.txt").exists()
    assert "配置错误" in capsys.readouterr().out


def test_example_config_is_valid():
    example = Path(cleanup.__file__).with_name("cleanup.example.toml")
    cleanup.check_config(cleanup.tomllib.loads(example.read_text(encoding="utf-8")))


def test_main_bad_arguments_exit_code():
    assert cleanup.main(["run", "--bogus"]) == 3


def test_run_dry_run_deletes_nothing_and_apply_cleans_refs(tmp_path, capsys):
    make_dir(tmp_path / "front" / ".next-old", 3)
    make_dir(tmp_path / "front" / ".next-new", 1)
    tsconfig = tmp_path / "front" / "tsconfig.json"
    tsconfig.write_bytes(
        b'{\r\n  "include": [\r\n    ".next/types/**/*.ts",\r\n    ".next-new/types/**/*.ts",\r\n'
        b'    ".next-old/types/**/*.ts"\r\n  ]\r\n}\r\n'
    )
    config = write_config(tmp_path, '''
[[rule]]
name = "构建"
paths = ["front/.next-*"]
keep = 1
refs = ["front/tsconfig.json"]
''')
    assert cleanup.run(config, do_apply=False, quiet=False) == 0
    assert (tmp_path / "front" / ".next-old").exists()
    out = capsys.readouterr().out
    assert "加 --apply 执行" in out
    # dry-run 要预览 refs 里会删掉的行，且只预览要删的那一行
    assert '".next-old/types/**/*.ts"' in out
    assert '".next-new/types/**/*.ts"' not in out

    assert cleanup.run(config, do_apply=True, quiet=True) == 0
    assert not (tmp_path / "front" / ".next-old").exists()
    assert (tmp_path / "front" / ".next-new").exists()
    text = tsconfig.read_bytes().decode("utf-8")
    assert json.loads(text)["include"] == [".next/types/**/*.ts", ".next-new/types/**/*.ts"]
    assert "\r\n" in text
    assert capsys.readouterr().out.startswith("清理：删除 1 项")


def test_run_reports_unhealthy_service(tmp_path, monkeypatch, capsys):
    make(tmp_path / "logs" / "old.log", age_days=40)
    config = write_config(tmp_path, '''
health = ["http://127.0.0.1:1/"]
[[rule]]
name = "日志"
paths = ["logs/*"]
older_than_days = 30
''')
    monkeypatch.setattr(cleanup, "check_health", lambda urls: [(u, None) for u in urls])
    assert cleanup.run(config, do_apply=True, quiet=True) == 2
    assert "服务异常" in capsys.readouterr().out


def test_clean_refs_keeps_similar_names(tmp_path):
    ref = tmp_path / "list.txt"
    ref.write_text("a/.next/x\na/.next-portable/x\na/.next-old/x\n", encoding="utf-8")
    assert cleanup.clean_refs(ref, [".next-old"]) == 1
    assert ref.read_text(encoding="utf-8") == "a/.next/x\na/.next-portable/x\n"


def test_remove_readonly_file(tmp_path):
    target = make(tmp_path / "ro" / "file.txt")
    os.chmod(target, 0o444)
    cleanup.remove(tmp_path / "ro")
    assert not (tmp_path / "ro").exists()
