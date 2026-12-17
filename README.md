# jxskill

给 Claude Code、Codex 等 AI 编程助手用的中文 Skill 合集：小红书、抖音、视频号的内容采集、对标监控和口播逐字稿，九宫格生图，以及飞书、比特浏览器、AI 调用、语音合成、桌面界面、安卓设备控制、批量任务调度和本地程序执行等开发模块。每个 Skill 都能单独安装。

Agent Skills for Claude Code, Codex and other coding agents, focused on the Chinese creator ecosystem (Xiaohongshu, Douyin, WeChat Channels) plus Feishu/Lark, BitBrowser, LLM text & image generation and a pywebview desktop UI kit. Docs are in Chinese.

## 接口平台

| 平台 | 用途 | 用到的 Skill | 配置 |
| --- | --- | --- | --- |
| [TikHub](https://user.tikhub.io/register?ref=KjW1mXmL) | 小红书、抖音、视频号的搜索、作品和账号数据 | 小红书采集、对标监控、口播逐字稿 | `TIKHUB_API_KEY` |
| [阿里云百炼](https://bailian.console.aliyun.com/?tab=model)（[Qwen-ASR 文档](https://help.aliyun.com/zh/model-studio/qwen-asr-api-reference)、[获取密钥](https://help.aliyun.com/zh/model-studio/get-api-key)） | `qwen3-asr-flash` 语音转文字 | 对标监控、口播逐字稿 | `DASHSCOPE_API_KEY`、`DASHSCOPE_ASR_WORKSPACE_ID` |
| [API 易](https://ai.apii.cn) | `gpt-image-2.0-4k` 生图 | 九宫格生图 | `APII_API_KEY` |

三个平台都按调用收费。语音合成还可用本机 Windows 系统音色，或由接入项目指定兼容语音服务。

## Skill 一览

**内容采集**

| Skill | 能力 |
| --- | --- |
| [xiaohongshu-collector](xiaohongshu-collector/SKILL.md) | 按关键词采集小红书笔记、下载图片或视频，执行本地任务表里的待采集任务 |
| [video-reference-monitor](video-reference-monitor/SKILL.md) | 登记抖音、视频号对标账号，筛选近期作品，提取单条视频文案 |
| [video-transcript](video-transcript/SKILL.md) | 提取抖音、视频号、小红书视频的口播逐字稿，支持批量、时间戳、SRT |

**内容生成**

| Skill | 能力 |
| --- | --- |
| [nine-grid-image-generation](nine-grid-image-generation/SKILL.md) | 把主题或九格分镜生成统一风格的总图，检测结构后裁成九张单图 |
| [ai-tts](ai-tts/SKILL.md) | 通用文字转语音，支持 Windows 本地音色、百炼 CosyVoice 和兼容接口。可试听、预估请求、缓存分段及按授权复刻音色 |
| [ai-generation](ai-generation/SKILL.md) | 给软件接入 AI 写文案和出图：国内外大模型、本机 Claude Code / Codex、自定义兼容接口，带设置页约定 |

**飞书与浏览器**

| Skill | 能力 |
| --- | --- |
| [feishu](feishu/SKILL.md) | 飞书多维表格、字段预检与回读比对、消息、云文档，扫码创建应用和机器人，长连接收消息 |
| [bitbrowser](bitbrowser/SKILL.md) | 比特浏览器 Local API：列窗口、按序号和名称本地筛选、打开关闭、拿 CDP 地址交给 Playwright |

**开发工具**

| Skill | 能力 |
| --- | --- |
| [android-device](android-device/SKILL.md) | 按手机名称选机、重名检查、删除设备记录后立即重新识别、ADB 连接、文件传输、应用检查与安装、媒体索引、控件解析 |
| [task-scheduler](task-scheduler/SKILL.md) | 单进程并发队列、资源互斥、暂停取消、进度、定时、重试和可选断点记录 |
| [process-runner](process-runner/SKILL.md) | 执行本地程序，实时读取中文输出，支持超时、取消和进程树清理 |
| [desktop-ui](desktop-ui/SKILL.md) | Windows 桌面软件界面方案（pywebview）：设计变量、组件、页面模板、窗口外壳、图标、验收规则 |
| [project-cleanup](project-cleanup/SKILL.md) | 找出项目里的旧构建、旧安装包、旧备份、日志和缓存，确认后清理 |
| [ai-fixed-proxy](ai-fixed-proxy/SKILL.md) | 按 VPS Shadowsocks 或静态 SOCKS5 参数生成 Clash Verge Rev 扩展脚本，让 AI 域名走固定出口 |

三个采集 Skill 的结果都保存在本地，不需要飞书等外部账号；除 Markdown 外，还会在各自数据目录的 `_records/` 里追加结构化记录（JSONL，附字段说明），方便导入表格。

各 Skill 独立携带运行资源。接入开发模块时，Agent 会把需要的源码复制到目标项目，按项目接口调整。安卓、调度和进程模块可分别使用，也可以由宿主按手机名称选机，选中后用当前连接的序列号作为调度资源键，再将任务的取消状态传给进程执行器。

## 安装

```powershell
npx skills add pork1234cc/jxskill
```

按提示选择 Skill 和 Agent。也可以只装一个：

```powershell
npx skills add pork1234cc/jxskill --skill video-transcript
```

装完重启 Agent。NPX 只复制 Skill 文件，不会安装 Python、Node.js、FFmpeg，也不会替你填密钥。各 Skill 单独使用时的准备：

| Skill | 准备 |
| --- | --- |
| xiaohongshu-collector | 在工作目录 `python -m venv .venv`，按[配置说明](xiaohongshu-collector/references/configuration.md)填凭据；只用标准库 |
| video-reference-monitor | 在 Skill 目录运行 `scripts/bootstrap.ps1`，按[配置说明](video-reference-monitor/references/configuration.md)初始化 |
| video-transcript | 在 Skill 目录运行 `py -3.12 scripts/bootstrap.py`，按[配置说明](video-transcript/references/configuration.md)填 `.env` |
| nine-grid-image-generation | 在 Skill 目录 `python -m pip install -r requirements.txt`，参考 `assets/.env.example` 设置 `APII_API_KEY` |
| ai-fixed-proxy | 向 Agent 提供 VPS Shadowsocks 或 SOCKS5 参数即可，不需要 Python |
| feishu、bitbrowser、ai-generation、desktop-ui | 不用准备，依赖装在你的项目里（见各 Skill 的 `requirements.txt`） |
| ai-tts | Python 3.10+，按引擎选装 [依赖](ai-tts/requirements.txt)。云端凭据和缓存目录由调用方提供，离线合成不需要云端凭据 |
| android-device | Python 3.10+ 和 ADB，使用默认 UI 自动化连接器时再安装目录内 requirements.txt 中的依赖 |
| task-scheduler | Python 3.10+ 标准库 |
| process-runner | Python 3.10+，Windows 在宿主环境安装目录内 requirements.txt 中的依赖 |
| project-cleanup | 任意 Python 3.11+，只用标准库 |

## 克隆仓库，共用运行环境

以 Windows PowerShell 为例。先准备 Python 3.12+、Git、Node.js 20+ 和 npm；视频文案提取还需要 FFmpeg 和 ffprobe，并加入 `PATH`。

```powershell
git clone https://github.com/pork1234cc/jxskill.git
Set-Location jxskill
Copy-Item -LiteralPath .env.example -Destination .env
```

填写根目录 `.env`，其中 `PLAYWRIGHT_BROWSERS_PATH` 要改成当前仓库的绝对路径，例如 `C:/work/jxskill/.cache/ms-playwright`。FFmpeg、ffprobe、Node.js 不在 `PATH` 时再填对应路径。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\video-reference-monitor\scripts\bootstrap.ps1 -PythonCommand python
.\.venv\Scripts\python.exe -m pip install -r .\nine-grid-image-generation\requirements.txt
Push-Location .\video-transcript\tools\wechat-decrypt; npm ci; Pop-Location
```

初始化会创建根目录 `.venv`，安装监控的本地 Python 包、ruff、锁定版本的 Playwright 和 Chromium；逐字稿和监控用同一版 Playwright，共用这份 Chromium。已有 `.env` 不会被覆盖，初始化不调用业务接口。

`skills-workspace.json` 列出共用这套环境的 Skill。监控只在自己被列出时使用上一级目录的共用环境，单独安装后回退到自己的环境；账号、素材、案例和临时媒体仍写在监控 Skill 内。搬动仓库目录后，要重建虚拟环境并更新 `.env` 里的绝对路径。

## 配置参数

| 用途 | 参数 |
| --- | --- |
| TikHub（采集、监控、逐字稿） | `TIKHUB_API_KEY` |
| API 易生图（九宫格） | `APII_API_KEY` |
| Qwen ASR（监控、逐字稿） | `DASHSCOPE_API_KEY`、`DASHSCOPE_ASR_WORKSPACE_ID`，其他参数见模板 |

采集结果的位置：

| Skill | 本地结果 |
| --- | --- |
| xiaohongshu-collector | `projects/03小红书/`：`采集任务.md`、`_records/`、`01小红书素材/` |
| video-reference-monitor | 监控 Skill 目录：`1-对标账号/accounts.md`、`2-素材库/`、`3-对标案例/`、`_records/` |
| video-transcript | `--output` 目录（默认 `output/`）：逐字稿和 `_records/` |

真实采集会产生 TikHub、Qwen 调用费用，正式九宫格生图会产生 API 易费用。真实 `.env`、运行环境、缓存、业务数据和生成结果都被 Git 忽略，不要把凭据填进公开模板。

## 运行

在仓库根目录用共用 Python，不用激活虚拟环境：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m article_monitor monitor --json
.\.venv\Scripts\python.exe -X utf8 -m article_monitor extract "作品链接" --json
.\.venv\Scripts\python.exe -X utf8 .\video-transcript\scripts\extract_transcript.py --input "分享文案或链接" --format markdown --output .\output
.\.venv\Scripts\python.exe -X utf8 .\xiaohongshu-collector\scripts\run_collector.py collect "关键词" --count 5
.\.venv\Scripts\python.exe -X utf8 .\nine-grid-image-generation\scripts\generate_grid.py --help
```

## 开发与验证

```powershell
.\.venv\Scripts\python.exe -m pip install pytest -r .\feishu\requirements.txt -r .\desktop-ui\requirements.txt -r .\process-runner\requirements.txt -r .\ai-tts\requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -s video-reference-monitor/tests
.\.venv\Scripts\python.exe -m unittest discover -s xiaohongshu-collector/tests
.\.venv\Scripts\python.exe -m unittest discover -s nine-grid-image-generation/tests
foreach ($s in "video-transcript","feishu","bitbrowser","ai-generation","ai-tts","desktop-ui","project-cleanup","android-device","task-scheduler","process-runner") { .\.venv\Scripts\python.exe -m pytest -q $s/tests }
node --test ai-fixed-proxy/tests/extension.test.cjs
```

每个 Skill 的测试单独跑，不要一次跑全仓库：不同 Skill 里有同名模块。语音测试使用模拟云端响应，Windows 有可用系统音色时还会在内存合成一段音频。安卓模块的测试使用模拟设备，进程模块的测试会启动短时本地进程。监控和逐字稿里真实 Chromium/WASM 的向量测试默认跳过，准备好浏览器后设 `RUN_WECHAT_WASM_TEST=1` 再跑。

## 相关项目

- [awesome-xianyu-autoreply](https://github.com/pork1234cc/awesome-xianyu-autoreply)：闲鱼多账号自动回复桌面工具
- [aitokencollector](https://github.com/pork1234cc/aitokencollector)：Claude Code / Codex 今日 Token 用量悬浮窗

## 许可证

[MIT](LICENSE)。监控 Skill 自带 [LICENSE](video-reference-monitor/LICENSE)，第三方视频号解密资产的许可证随各自的 `vendor/` 保留。第三方 API 密钥和飞书权限需要使用者自行配置与验收。
