---
name: bitbrowser
description: 在 Python 项目里调用比特浏览器 Local API：分页列出窗口、打开 / 关闭（含无头）、打开后拿到 CDP 地址交给 Playwright、批量或部分修改窗口配置，报错转成给使用者看的中文。用户提到“比特浏览器”“BitBrowser”“多开窗口”“指纹浏览器”或要用比特窗口跑自动化时使用；把本 Skill 的现成文件复制进项目再改，不从头重写。
---

# 比特浏览器

文件是本 Skill 的 `scripts/bitbrowser_api.py`，只依赖 requests。

## 接入

1. 复制 `scripts/bitbrowser_api.py` 进项目，文件头注明来源（“复制自 jxskill/bitbrowser”）。
2. 先读文件开头的“踩坑”：列表接口慢、打开不幂等、关闭是异步的、并发要错开、不能走系统代理、`update_window` 会重置未传字段，调用方式照那里写。
3. 界面上给使用者看的报错用 `plain_failure`，不直接显示 `str(异常)`（带接口路径）。网络类失败给固定的中文提示；接口返回 `success=false` 时给整理后的接口原因（“比特浏览器提示：…”，过长截断，超时类原因改成“正忙，请稍后再试”）。
4. 地址默认 `http://127.0.0.1:54345`，用 `set_base_url` 改；联调界面时设成 `http://127.0.0.1:1`，免得碰到真实的比特浏览器。单元测试在本 Skill 的 `tests/`。
5. 打开后交给 Playwright：`open_window` 返回接口的整个 `data`，CDP 地址在 `data["ws"]`：
   ```python
   data = open_window(window_id)
   browser = p.chromium.connect_over_cdp(data["ws"])
   ```
6. `close_window` 等 5 秒进程仍在运行会抛 `BitBrowserError`。放在 `finally` 里时它会盖掉 `try` 里的原异常：用 `try/except BitBrowserError` 包住只记日志，或传 `wait=False`。
7. `get_cookies` 用 `browserId`、`set_cookies` 用 `id` + `cookie`，参数名不一致且未核实，用到时先对测试窗口验证（见代码注释）。

## 本地筛选

用 `filter_windows(windows, query)` 筛选已有列表。多个关键词用空白、中英文逗号分隔，命中任一项即可，保留原顺序。数字忽略前导零优先精确匹配序号，没有对应序号时才按原词匹配名称，名称不区分大小写。空白查询返回完整列表。筛选只影响展示，具体操作仍按调用方明确选中的窗口 ID 执行。

## 需用户确认的操作

下面这些不可恢复。项目代码里由用户的明确操作触发并二次确认；Agent 联调或测试时要调用，先问用户：

- 删除窗口：`delete_window`、`delete_windows`
- 删除分组：`delete_group`
- 清空代理：`update_windows_proxy(ids, "noproxy")`（`proxy_type` 必传，没有默认值）；改成别的代理也会覆盖原代理
- 整体改窗口配置：`update_window`（未传的字段会被重置，只改个别字段用 `update_windows_partial`）

## 收尾

在项目里改出了通用的改进，同步回本 Skill 的 `scripts/`，跑 `tests/`，并告诉用户。
