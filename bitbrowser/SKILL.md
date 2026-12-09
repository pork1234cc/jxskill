---
name: bitbrowser
description: 在 Python 项目里调用比特浏览器 Local API：分页列出窗口、打开 / 关闭（含无头）、打开后拿到 CDP 地址交给 Playwright、批量或部分修改窗口配置，报错转成给使用者看的中文。用户提到“比特浏览器”“BitBrowser”“多开窗口”“指纹浏览器”或要用比特窗口跑自动化时使用；把本 Skill 的现成文件复制进项目再改，不从头重写。
---

# 比特浏览器

文件是本 Skill 的 `scripts/bitbrowser_api.py`，只依赖 requests。

## 接入

1. 复制 `scripts/bitbrowser_api.py` 进项目，文件头注明来源（“复制自 awesome-jxskills/bitbrowser”）。
2. 先读文件开头的“踩坑”：列表接口慢、打开不幂等、关闭是异步的、并发要错开、不能走系统代理、`update_window` 会重置未传字段，调用方式照那里写。
3. 界面上给使用者看的报错用 `plain_failure`，不直接显示接口返回的原文。
4. 地址默认 `http://127.0.0.1:54345`，用 `set_base_url` 改；联调界面时设成 `http://127.0.0.1:1`，免得碰到真实的比特浏览器。单元测试在本 Skill 的 `tests/`。

## 收尾

在项目里改出了通用的改进，同步回本 Skill 的 `scripts/`，跑 `tests/`，并告诉用户。
