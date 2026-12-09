# 配置与运行环境

## 基础环境

- Python：3.12.x
- 虚拟环境：本 Skill 目录 `.venv`；克隆整个 jxskill 时用仓库根目录共用的 `.venv`
- FFmpeg：命令行可执行，并已加入 `PATH`
- ffprobe：命令行可执行，并已加入 `PATH`
- Node.js：20 或更高版本
- Playwright：视频号需要在 `tools/wechat-decrypt` 安装锁定依赖和 Chromium

## 安装

先安装 Python 3.12、Node.js 20 或更高版本、FFmpeg 和 ffprobe，并确保都已加入 `PATH`。在本 Skill 目录执行初始化脚本：

```powershell
py -3.12 .\scripts\bootstrap.py
```

macOS 或 Linux 使用：

```bash
python3.12 scripts/bootstrap.py
```

脚本会创建 `.venv`、安装锁定的 Node.js 依赖和 Playwright Chromium，并在 `.env` 不存在时从 `assets/.env.example` 创建。已有 `.env` 永远不会被覆盖。初始化需要下载 Node.js 依赖和 Chromium，但不会调用 TikHub 或 Qwen。

开发者需要 pytest 和 ruff 时添加 `--dev`。完成 API 配置后运行无网络检查：

```powershell
py -3.12 .\scripts\bootstrap.py --check
```

如果不使用初始化脚本，必须自行完成等价步骤：创建 Python 3.12 虚拟环境，在 `tools/wechat-decrypt` 中执行 `npm ci` 和 `npx playwright install chromium`，并将 `assets/.env.example` 复制为本 Skill 目录的 `.env`。

## Agent 发现

- 用 `npx skills add pork1234cc/jxskill --skill video-transcript` 安装后，Codex、Claude Code 都能自动发现。
- Agent 未发现新 Skill 时，重新启动会话。

## 必需变量

```env
TIKHUB_API_KEY=
DASHSCOPE_API_KEY=
DASHSCOPE_ASR_WORKSPACE_ID=
```

程序根据 Workspace ID 自动生成 Qwen ASR 接口地址。

## 内置默认值

TikHub 地址、60 秒超时和最多 3 次尝试，以及 Qwen ASR 的北京地区、`qwen3-asr-flash` 模型、中文识别和 Markdown 输出格式均由程序提供默认值，不需要写入 `.env`。

## 本地记录

逐字稿保存到文件时，同一目录下的 `_records/` 会追加一条结构化记录，供以后导入表格或接其他写入方式：

- `transcript.jsonl`：每行一条完整快照，同一 `平台:作品ID` 以最后一行为准。
- `transcript.schema.json`：字段名和类型。

| 字段名 | 类型 |
| --- | --- |
| 口播文案 | text |
| 平台 | single_select（douyin、wechat_channels、xiaohongshu） |
| 作品ID | text |
| 标题 | text |
| 作者 | text |
| 原链接 | url |
| 时长（秒） | number |
| 采集时间 | datetime（ISO 8601） |

只输出到屏幕（省略 `--output`）时不写记录。

## 本地工具

FFmpeg、ffprobe 和 Node.js 均自动从 `PATH` 查找，不需要写入 `.env`。初始化检查会在工具缺失时给出明确提示。

媒体下载硬限制当前为 500 MiB。Qwen 内联原始音频阈值为 7,500,000 字节，超过后使用 FFmpeg 按 180 秒分块。本地推荐输出 `markdown`；Markdown 只包含基础信息和清洗逐字稿，不生成“分句逐字稿”。`timestamps` 和 `srt` 只接受 ASR 返回的真实时间戳。

## 运行

```powershell
.\.venv\Scripts\python.exe .\scripts\extract_transcript.py `
  --input "分享文案或链接" `
  --format markdown `
  --output .\output
```

macOS 或 Linux 使用：

```bash
./.venv/bin/python scripts/extract_transcript.py \
  --input "分享文案或链接" \
  --format markdown \
  --output ./output
```

`--output` 指向已有目录或不带扩展名的新目录时，脚本自动生成 `文案前8字_YYYYMMDD_HHMMSS.md`；前 8 字只统计字母、数字和汉字，忽略空格、换行与标点。显式传入带扩展名的文件路径时保留指定名称。也可以省略 `--input`，从 stdin 传入完整分享文案；省略 `--output` 时，逐字稿写到 stdout，非敏感元数据写到 stderr。

批量提取只接受 UTF-8 编码的 `.md` 或 `.txt` 文件，每个非空行放一个链接：

```powershell
.\.venv\Scripts\python.exe .\scripts\extract_transcript.py `
  --batch-file .\links.md `
  --format markdown `
  --output .\output
```

macOS 或 Linux 使用：

```bash
./.venv/bin/python scripts/extract_transcript.py \
  --batch-file ./links.txt \
  --format markdown \
  --output ./output
```

`--batch-file` 与 `--input` 互斥。脚本忽略空行，使用单条模式的链接提取规则规范化 URL，并按首次出现顺序去重和串行处理；不同短链或查询参数不同的 URL 仍视为不同输入。每条成功结果独立保存并追加本地记录。单条失败只记录行号和错误，不中断后续任务；批量结束后输出总行数、有效链接数、重复跳过数、成功数和失败数，存在任何失败时退出码为 `1`。省略 `--output` 时默认写入当前目录的 `output`；显式指定时必须是目录。同秒内生成相同前缀文件名时自动追加 `_2`、`_3` 等数字序号。

## 安全要求

- 将真实密钥写入本地 `.env`，不得修改 `.env.example` 填入密钥。
- 日志不得输出 Bearer Token、媒体 Token、Cookie 或 `decode_key`。
- 当前版本始终清理任务临时媒体，不支持保留失败文件。
- 视频号 `decode_key` 只通过 stdin 交给本地 Node 进程；浏览器仅访问 `127.0.0.1` 资产。
- 最终逐字稿必须使用 UTF-8 保存。
