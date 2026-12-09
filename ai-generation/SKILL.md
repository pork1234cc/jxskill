---
name: ai-generation
description: 给 Python 桌面或本地服务项目接入 AI 生成文字和图片：内置 DeepSeek、通义、豆包、Kimi、智谱、硅基流动、OpenAI、Claude、Gemini，本机已登录的 Claude Code / Codex 命令行，以及 OpenAI / Anthropic 兼容的自定义接口；带设置页（选服务商、填密钥、测试）的界面约定。用户要在软件里“接 AI”“调大模型写文案”“AI 出图”“用本机 Claude Code 或 Codex 生成”“加 AI 设置页”时使用；把本 Skill 的四个文件复制进项目再接入，不从头重写。
---

# AI 文字与图片生成

文件在本 Skill 的 `scripts/`，四个一起复制，文件之间用同目录导入：

| 文件 | 用途 |
|---|---|
| `catalog.py` | 服务商清单：地址、模型（第一个是默认）、申请密钥网址、各家竖图尺寸。加服务商、改模型只改这里 |
| `http_api.py` | 云端接口：OpenAI 兼容文字 / 图片、Anthropic 兼容文字、列模型（验证密钥），报错转成中文。依赖 requests |
| `local_cli.py` | 本机工具：查找 Claude Code、Codex，读可选模型，用命令行出文字、Codex 出图 |
| `service.py` | 统一入口 `AiService`：读写设置、按所选服务商分派、设置页“测试” |

## 接入

1. 读 `references/guide.md`：设置存储的四个键、`AiService` 的用法、设置页接口和界面约定、各家的坑都在里面，照着做。
2. 业务里只调 `generate_text`、`generate_image` 两个方法，失败抛 `AiError`，消息可以直接给用户看。设置页的 `save`、`test` 还会抛 `ValueError`（参数不对），两种都要捕获。
3. API Key 要加密存储，“读全部设置”的接口里不回传原文。`AiService` 自身不加密：settings 对象的 `get("ai_keys")` 返回解密后的字符串，加密由它负责。
4. 设置页布局按 desktop-ui Skill 的设置页模板，AI 是左侧的一个分类，右侧表单单列排布（见 guide“设置页界面”）。
5. `state()`、`test()`、`generate_*` 会跑子进程或网络请求，放在后台调用；`test("text")` 会真实调用、扣少量额度。
6. 单元测试在本 Skill 的 `tests/`，不连真实服务商、不跑真实命令行。

## 注意

- 模型名按各家文档整理，没有逐家用真实密钥调过。第一次接某家时用设置页“测试”实际验证一次。
- Codex 出图会扣额度（2026-12-09 实测成功：1254×1254 方图，约 146 秒，不接收尺寸），开发时只做登录和开关检查，不要反复真出图。

## 收尾

在项目里改出了通用的改进（新服务商、修 bug、新踩的坑），同步回本 Skill 的 `scripts/` 和 `references/guide.md`，跑 `tests/`，并告诉用户。
