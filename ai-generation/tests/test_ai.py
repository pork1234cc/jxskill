"""ai 的单元测试：设置读写、服务商分派、接口适配、本机工具命令与取图。不连真实服务商、不跑真实命令行。"""

import base64
import json
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("requests")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import catalog
import http_api
import local_cli
from service import AiError, AiService


class MemoryStore:
    """测试用设置对象：项目里换成带加密的设置存储（ai_keys 要加密）"""

    def __init__(self):
        self.data = {"ai_text": {}, "ai_image": {}, "ai_custom": {}, "ai_keys": ""}

    def get(self, key):
        return json.loads(json.dumps(self.data[key]))

    def update(self, changes):
        unknown = [k for k in changes if k not in self.data]
        if unknown:
            raise ValueError(f"未知设置项：{unknown}")
        self.data.update(json.loads(json.dumps(changes)))

NO_LOCAL = {"local-claude": {"found": False, "path": "", "version": "", "models": [], "current": ""},
            "local-codex": {"found": False, "path": "", "version": "", "models": [], "current": ""}}


@pytest.fixture
def svc(monkeypatch):
    monkeypatch.setattr(local_cli, "detect", lambda: NO_LOCAL)
    return AiService(MemoryStore())


class FakeResp:
    def __init__(self, status=200, data=None, text="", content=b"", url="https://x/v1/a"):
        self.status_code, self._data, self.text, self.content, self.url = status, data, text, content, url

    def json(self):
        if self._data is None:
            raise ValueError("not json")
        return self._data

    def raise_for_status(self):
        pass


# ---------------- 清单 ----------------

def test_catalog_ids_unique_and_complete():
    ids = [b["id"] for b in catalog.BUILTIN]
    assert len(ids) == len(set(ids))
    for b in catalog.BUILTIN:
        assert b["kind"] in ("text", "image") and b["protocol"] in ("openai", "anthropic")
        assert b["base_url"].startswith("https://") and b["models"] and b["apply_url"].startswith("https://")
    assert "local-claude" in catalog.provider_ids("text") and "local-codex" in catalog.provider_ids("text")
    assert "local-codex" in catalog.provider_ids("image") and "local-claude" not in catalog.provider_ids("image")
    assert set(catalog.CUSTOM_IDS) <= set(catalog.provider_ids("text")) & set(catalog.provider_ids("image"))
    assert catalog.DEFAULT["text"] in catalog.provider_ids("text") and catalog.DEFAULT["image"] in catalog.provider_ids("image")


def test_public_builtin_has_no_urls():
    for b in catalog.public_builtin():
        assert "apply_url" not in b and "base_url" not in b


# ---------------- 设置读写 ----------------

def test_save_keys_blank_keeps(svc):
    svc.save({"text": {"provider": "deepseek", "model": "m1"}, "keys": {"deepseek": "sk-secret-123"}})
    state = svc.save({"keys": {"deepseek": ""}})  # 留空 = 不修改
    assert state["keys_set"] == {"deepseek": True}
    assert svc.resolve("text").key == "sk-secret-123"
    assert "sk-secret-123" not in json.dumps(state, ensure_ascii=False)  # 不回传界面


def test_unset_settings_return_none(monkeypatch):
    # 设置存储里还没有这几项时 get 返回 None，按空设置处理，不报 AttributeError
    class EmptyStore(MemoryStore):
        def __init__(self):
            super().__init__()
            self.data = {"ai_text": None, "ai_image": None, "ai_custom": None, "ai_keys": None}

    monkeypatch.setattr(local_cli, "detect", lambda: NO_LOCAL)
    svc = AiService(EmptyStore())
    state = svc.state()
    assert state["text"] == {"provider": catalog.DEFAULT["text"], "models": {}}
    assert state["custom"]["custom-1"] == {"name": "", "protocol": "openai", "base_url": ""}
    assert state["keys_set"] == {}
    state = svc.save({"text": {"provider": "deepseek", "model": "m"}, "custom": {"custom-1": {"name": "中转"}},
                      "keys": {"deepseek": "k"}})
    assert state["text"]["models"] == {"deepseek": "m"} and state["custom"]["custom-1"]["name"] == "中转"


def test_models_remembered_per_provider(svc):
    svc.save({"text": {"provider": "deepseek", "model": "a"}})
    svc.save({"text": {"provider": "custom-1", "model": "b"}})
    st = svc.state()["text"]
    assert st["provider"] == "custom-1" and st["models"] == {"deepseek": "a", "custom-1": "b"}


def test_save_rejects_bad_values(svc):
    with pytest.raises(ValueError):
        svc.save({"text": {"provider": "local-claude-x", "model": ""}})
    with pytest.raises(ValueError):
        svc.save({"image": {"provider": "local-claude", "model": ""}})  # Claude Code 不能出图
    with pytest.raises(ValueError):
        svc.save({"custom": {"custom-1": {"base_url": "ftp://x"}}})
    with pytest.raises(ValueError):
        svc.save({"custom": {"custom-9": {}}})
    with pytest.raises(ValueError):
        svc.save({"keys": {"local-codex": "x"}})  # 本机工具没有密钥


def test_custom_shared_and_resolve(svc):
    svc.save({"custom": {"custom-2": {"name": "中转", "protocol": "anthropic", "base_url": "https://relay.example.com"}},
              "text": {"provider": "custom-2", "model": "claude-x"}, "image": {"provider": "custom-2", "model": "img-x"},
              "keys": {"custom-2": "k2"}})
    t, i = svc.resolve("text"), svc.resolve("image")
    assert (t.protocol, t.base_url, t.key, t.model) == ("anthropic", "https://relay.example.com", "k2", "claude-x")
    assert (i.protocol, i.model) == ("openai", "img-x")  # 图片固定 OpenAI 兼容


def test_resolve_custom_needs_base_and_model(svc):
    with pytest.raises(AiError, match="接口地址"):
        svc.resolve("text", {"provider": "custom-1", "model": "m"})
    with pytest.raises(AiError, match="模型名"):
        svc.resolve("text", {"provider": "custom-1", "base_url": "https://x/v1"})


def test_builtin_default_model_and_need_key(svc):
    conf = svc.resolve("text", {"provider": "deepseek"})
    assert conf.model == catalog.builtin("deepseek")["models"][0]
    with pytest.raises(AiError, match="API Key"):
        svc.generate_text("hi", conf=conf)


# ---------------- 分派 ----------------

def test_generate_text_dispatch(svc, monkeypatch):
    calls = []
    monkeypatch.setattr(http_api, "openai_text", lambda *a, **k: calls.append(("openai", a)) or "ok1")
    monkeypatch.setattr(http_api, "anthropic_text", lambda *a, **k: calls.append(("anthropic", a)) or "ok2")
    assert svc.generate_text("p", "s", conf=svc.resolve("text", {"provider": "deepseek", "key": "k"})) == "ok1"
    assert svc.generate_text("p", conf=svc.resolve("text", {"provider": "claude", "key": "k"})) == "ok2"
    assert calls[0][1][1:] == ("k", catalog.builtin("deepseek")["models"][0], "p", "s")


def test_local_text_merges_system_and_needs_detect(svc, monkeypatch):
    with pytest.raises(AiError, match="没检测到 Claude Code"):
        svc.generate_text("p", conf=svc.resolve("text", {"provider": "local-claude"}))
    found = dict(NO_LOCAL, **{"local-claude": {"found": True, "path": "C:/x/claude.exe", "version": "2.1",
                                               "models": ["opus"], "current": ""}})
    monkeypatch.setattr(local_cli, "detect", lambda: found)
    got = {}
    monkeypatch.setattr(local_cli, "claude_text", lambda exe, prompt, model: got.update(exe=exe, prompt=prompt) or "好")
    assert svc.generate_text("正文", "要求", conf=svc.resolve("text", {"provider": "local-claude"})) == "好"
    assert got["prompt"] == "要求\n\n正文" and got["exe"] == Path("C:/x/claude.exe")


def test_generate_text_passes_timeout(svc, monkeypatch):
    # 长文本要放宽超时：传了就转给各通道，不传用通道默认值
    found = dict(NO_LOCAL, **{"local-claude": {"found": True, "path": "C:/x/claude.exe", "version": "2.1",
                                               "models": ["opus"], "current": ""}})
    monkeypatch.setattr(local_cli, "detect", lambda: found)
    got = {}
    monkeypatch.setattr(local_cli, "claude_text", lambda exe, prompt, model, **kw: got.update(kw) or "好")
    svc.generate_text("p", conf=svc.resolve("text", {"provider": "local-claude"}), timeout=600)
    assert got == {"timeout": 600}
    got.clear()
    monkeypatch.setattr(http_api, "openai_text", lambda *a, **kw: got.update(kw) or "好")
    svc.generate_text("p", conf=svc.resolve("text", {"provider": "deepseek", "key": "k"}))
    assert "timeout" not in got


def test_errors_become_ai_error(svc, monkeypatch):
    def boom(*a, **k):
        raise http_api.ApiError("API Key 不对")
    monkeypatch.setattr(http_api, "openai_text", boom)
    with pytest.raises(AiError, match="API Key 不对"):
        svc.generate_text("p", conf=svc.resolve("text", {"provider": "deepseek", "key": "k"}))


def test_test_image_only_lists_models(svc, monkeypatch):
    called = []
    monkeypatch.setattr(http_api, "list_models", lambda base, key: called.append((base, key)) or ["m"])
    monkeypatch.setattr(http_api, "openai_image", lambda *a, **k: pytest.fail("测试不该真出图"))
    msg = svc.test("image", {"provider": catalog.DEFAULT["image"], "key": "k"})
    assert "密钥可用" in msg and called == [(catalog.builtin(catalog.DEFAULT["image"])["base_url"], "k")]


# ---------------- 接口适配 ----------------

def test_openai_text_and_status_mapping(monkeypatch):
    seen = {}

    def post(url, json=None, headers=None, timeout=None):
        seen.update(url=url, body=json, headers=headers)
        return FakeResp(data={"choices": [{"message": {"content": " 收到 "}}]})
    monkeypatch.setattr(http_api.requests, "post", post)
    assert http_api.openai_text("https://api.x.com/v1/", "k", "m", "p", "s") == "收到"
    assert seen["url"] == "https://api.x.com/v1/chat/completions"
    assert seen["body"]["messages"][0] == {"role": "system", "content": "s"}
    assert seen["headers"]["Authorization"] == "Bearer k"
    for code, words in ((401, "API Key"), (404, "模型名"), (429, "太频繁"), (500, "暂时出错"), (402, "余额")):
        monkeypatch.setattr(http_api.requests, "post", lambda *a, c=code, **k: FakeResp(status=c, text="err"))
        with pytest.raises(http_api.ApiError, match=words):
            http_api.openai_text("https://x/v1", "k", "m", "p")


def test_anthropic_url_both_forms(monkeypatch):
    urls = []

    def post(url, json=None, headers=None, timeout=None):
        urls.append(url)
        assert headers["x-api-key"] == "k" and json["system"] == "s"
        return FakeResp(data={"content": [{"type": "text", "text": "好"}]})
    monkeypatch.setattr(http_api.requests, "post", post)
    http_api.anthropic_text("https://api.anthropic.com", "k", "m", "p", "s")
    http_api.anthropic_text("https://relay.example.com/v1/", "k", "m", "p", "s")
    assert urls == ["https://api.anthropic.com/v1/messages", "https://relay.example.com/v1/messages"]


def test_openai_image_b64_and_url(monkeypatch, tmp_path):
    png = b"\x89PNG fake"
    monkeypatch.setattr(http_api.requests, "post",
                        lambda *a, **k: FakeResp(data={"data": [{"b64_json": base64.b64encode(png).decode()}]}))
    assert http_api.openai_image("https://x/v1", "k", "m", "p", tmp_path / "a.png").read_bytes() == png
    monkeypatch.setattr(http_api.requests, "post", lambda *a, **k: FakeResp(data={"data": [{"url": "https://cdn/x.png"}]}))
    monkeypatch.setattr(http_api.requests, "get", lambda *a, **k: FakeResp(content=b"img2"))
    assert http_api.openai_image("https://x/v1", "k", "m", "p", tmp_path / "b.png").read_bytes() == b"img2"


def test_not_json_means_bad_base(monkeypatch):
    monkeypatch.setattr(http_api.requests, "post", lambda *a, **k: FakeResp(data=None, text="<html>"))
    with pytest.raises(http_api.ApiError, match="接口地址不对"):
        http_api.openai_text("https://x", "k", "m", "p")


# ---------------- 本机工具 ----------------

def test_codex_models_from_cache_and_config(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "models_cache.json").write_text(json.dumps({"models": [
        {"slug": "b", "visibility": "list", "priority": 2}, {"slug": "hidden", "visibility": "hide", "priority": 0},
        {"slug": "a", "visibility": "list", "priority": 1}]}), encoding="utf-8")
    (tmp_path / "config.toml").write_text('model = "a"\n[projects.x]\nmodel = "zzz"\n', encoding="utf-8")
    assert local_cli.codex_models() == (["a", "b"], "a")


def _done(stdout="", code=0, stderr=""):
    return subprocess.CompletedProcess([], code, stdout=stdout, stderr=stderr)


def test_claude_text_args_and_stdin(monkeypatch):
    got = {}

    def run(args, timeout, stdin=None, cwd=None):
        got.update(args=args, stdin=stdin)
        return _done(json.dumps({"type": "result", "is_error": False, "result": " 文案 "}))
    monkeypatch.setattr(local_cli, "_run", run)
    assert local_cli.claude_text(Path("C:/c/claude.cmd"), "写\"一篇\"\n笔记", "opus") == "文案"
    args = got["args"]
    assert got["stdin"] == "写\"一篇\"\n笔记"  # 提示词走标准输入，不进命令行
    assert "写" not in " ".join(args)
    assert args[args.index("--tools") + 1] == "" and args[args.index("--model") + 1] == "opus"
    assert "--no-session-persistence" in args and "--strict-mcp-config" in args


def test_claude_text_login_error(monkeypatch):
    monkeypatch.setattr(local_cli, "_run", lambda *a, **k: _done(json.dumps({"is_error": True, "result": "Not logged in"}), 1))
    with pytest.raises(local_cli.LocalError, match="没有登录"):
        local_cli.claude_text(Path("claude.exe"), "p")


def test_find_claude_prefers_exe(tmp_path, monkeypatch):
    exe = tmp_path / ".local/bin/claude.exe"
    cmd = tmp_path / "npm/claude.cmd"
    for p in (exe, cmd):
        p.parent.mkdir(parents=True)
        p.write_text("x")
    monkeypatch.setattr(local_cli.Path, "home", staticmethod(lambda: tmp_path))
    monkeypatch.setattr(local_cli.shutil, "which", lambda name: str(cmd) if name == "claude.cmd" else None)
    assert local_cli.find_claude() == exe
    exe.unlink()
    assert local_cli.find_claude() == cmd


def test_codex_image_only_takes_session_image(tmp_path, monkeypatch):
    home = tmp_path / "codex"
    monkeypatch.setenv("CODEX_HOME", str(home))
    thread = "0199aaaa-bbbb-cccc-dddd-eeeeffff0000"
    session = home / "generated_images" / thread
    session.mkdir(parents=True)
    made = session / "img.png"

    def run(args, timeout, stdin=None, cwd=None, path=made):
        assert stdin.startswith(local_cli.IMAGE_PROMPT) and stdin.endswith("画猫")
        path.write_bytes(b"cat")
        final = Path(args[args.index("--output-last-message") + 1])
        final.write_text(json.dumps({"image_path": str(path), "error": ""}), encoding="utf-8")
        return _done(json.dumps({"type": "thread.started", "thread_id": thread}))
    monkeypatch.setattr(local_cli, "_run", run)
    out = local_cli.codex_image(Path("codex.exe"), "画猫", tmp_path / "out/a.png")
    assert out.read_bytes() == b"cat" and not session.exists()  # 会话原图已删

    # 返回的路径不在本次会话目录里：不认
    other = tmp_path / "elsewhere.png"
    session.mkdir(parents=True)
    monkeypatch.setattr(local_cli, "_run", lambda args, timeout, stdin=None, cwd=None: run(args, timeout, stdin, cwd, path=other))
    with pytest.raises(local_cli.LocalError, match="不是本次生成"):
        local_cli.codex_image(Path("codex.exe"), "画猫", tmp_path / "out/b.png")


def test_codex_image_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))

    def run(args, timeout, stdin=None, cwd=None):
        Path(args[args.index("--output-last-message") + 1]).write_text(
            json.dumps({"image_path": "", "error": "工具不可用"}), encoding="utf-8")
        return _done(json.dumps({"type": "thread.started", "thread_id": "0199aaaa-bbbb-cccc-dddd-eeeeffff0000"}))
    monkeypatch.setattr(local_cli, "_run", run)
    with pytest.raises(local_cli.LocalError, match="工具不可用"):
        local_cli.codex_image(Path("codex.exe"), "p", tmp_path / "x.png")



def test_image_timeout(svc, monkeypatch):
    got = {}
    monkeypatch.setattr(svc, "_local_exe", lambda _: Path("tool"))
    monkeypatch.setattr(local_cli, "codex_image", lambda *args, **kw: got.update(kw))
    monkeypatch.setattr(http_api, "openai_image", lambda *args, **kw: got.update(kw))
    for form in ({"provider": "local-codex"}, {"provider": "glm-img", "key": "k"}):
        conf = svc.resolve("image", form)
        got.clear()
        svc.generate_image("p", Path("out.png"), conf=conf)
        assert "timeout" not in got
        svc.generate_image("p", Path("out.png"), conf=conf, timeout=65)
        assert got["timeout"] == 65


@pytest.mark.parametrize("timeout", [0, -1, True, float("nan"), float("inf")])
def test_invalid_timeout(svc, timeout):
    with pytest.raises(AiError, match="超时"):
        svc.generate_image("p", Path("out.png"), timeout=timeout)
    with pytest.raises(AiError, match="超时"):
        svc.generate_text("p", timeout=timeout)


def test_builtin_image_size_per_model_and_param(svc, monkeypatch):
    got = {}
    monkeypatch.setattr(http_api, "openai_image", lambda *a, **k: got.update(k) or Path("x.png"))
    svc.generate_image("p", Path("x.png"), conf=svc.resolve("image", {"provider": "glm-img", "model": "glm-image", "key": "k"}))
    assert got["size"] == "1152x1536" and got["size_param"] == "size"
    svc.generate_image("p", Path("x.png"), conf=svc.resolve("image", {"provider": "siliconflow-img", "key": "k"}))
    assert got["size_param"] == "image_size" and got["size"] == "1140x1472"


def test_image_size_param_and_images_list(monkeypatch, tmp_path):
    seen = {}

    def post(url, json=None, headers=None, timeout=None):
        seen.update(json)
        return FakeResp(data={"images": [{"url": "https://cdn/x.png"}]})
    monkeypatch.setattr(http_api.requests, "post", post)
    monkeypatch.setattr(http_api.requests, "get", lambda *a, **k: FakeResp(content=b"sf"))
    http_api.openai_image("https://x/v1", "k", "m", "p", tmp_path / "s.png", size="768x1024", size_param="image_size")
    assert seen["image_size"] == "768x1024" and "size" not in seen


def test_list_models_missing_endpoint(monkeypatch, svc):
    monkeypatch.setattr(http_api.requests, "get", lambda *a, **k: FakeResp(status=404, text="no"))
    assert http_api.list_models("https://x/v1", "k") is None
    assert "没法" in svc.test("image", {"provider": "doubao-img", "key": "k"})
    monkeypatch.setattr(http_api.requests, "get", lambda *a, **k: FakeResp(status=401, text="bad"))
    with pytest.raises(AiError, match="API Key"):
        svc.test("image", {"provider": "doubao-img", "key": "k"})


def test_text_extra_sent(monkeypatch, svc):
    seen = {}

    def post(url, json=None, headers=None, timeout=None):
        seen.update(json)
        return FakeResp(data={"choices": [{"message": {"content": "好"}}]})
    monkeypatch.setattr(http_api.requests, "post", post)
    svc.generate_text("p", conf=svc.resolve("text", {"provider": "deepseek", "key": "k"}))
    assert seen["thinking"] == {"type": "disabled"} and "max_tokens" not in seen
