---
name: video-transcript
description: 从抖音、视频号、小红书视频笔记的分享链接中提取口播逐字稿，支持批量链接文件，可输出 Markdown、纯文本、时间戳或 SRT，保存到指定的本地目录。用户给出这三个平台的分享链接，要求提取或归档口播文案、生成逐字稿或字幕时使用；用户说“手动提取文案”，或要把单条抖音、视频号作品存进对标案例库（3-对标案例）时，改用 video-reference-monitor。
---

# 三平台口播逐字稿提取

将抖音、视频号或小红书视频笔记的分享链接转换为逐字稿。默认使用 TikHub 解析媒体，使用本地临时目录处理媒体，并在任务结束后清理。

## 与 video-reference-monitor 的分工

- 本 Skill：一般的逐字稿提取，包括批量链接文件、小红书视频笔记、时间戳或 SRT 输出、指定输出目录。
- video-reference-monitor：用户说“手动提取文案”，或要把单条抖音、视频号作品存进对标案例库 `3-对标案例/`（会按案例 ID 查重、固定保存位置）时使用。

## 执行流程

1. 从用户输入中提取分享链接并识别平台；用户传入 `.md` 或 `.txt` 批量文件时，按每个非空行一个链接读取。
2. 检查 TikHub、Qwen Workspace、FFmpeg、Node.js 和视频号 Playwright 运行时；运行环境未初始化时读取 `references/configuration.md`。
3. 调用 `scripts/extract_transcript.py` 执行解析、媒体处理和识别。
4. 返回逐字稿、平台、作品 ID、标题和作者等非敏感信息；保存到文件时同目录 `_records/transcript.jsonl` 追加一条结构化记录。
5. 无论成功或失败，清理临时视频、音频、Token 和解密密钥。

## 平台规则

- 抖音：调用 TikHub App V3 分享链接接口，不请求高画质地址。
- 视频号：确保媒体 URL、URL Token 和 `decode_key` 来自同一次响应；本地解密通过验证后再提取音频。
- 小红书：只处理视频笔记；图文笔记应明确返回不支持，不继续调用额外付费接口。

## 视频号解密

使用 `isaac64-xor-first-128k` 方案：Python 通过 stdin 将字符串 `decode_key` 传给本地 Node 桥接，Playwright 在禁止外网的本地页面中加载随 Skill 分发的 WASM，生成并反转 131072 字节 ISAAC64 密钥流。媒体前 128 KiB 在 Python 中逐字节 XOR，其余字节原样复制；媒体本体不进入浏览器。解密后同时检查 `ftyp` 和 `ffprobe`，验证失败时停止处理。

## 运行入口

先判断属于哪种安装方式，两种方式的运行目录和输出位置不同。

### 方式一：单独安装本 Skill

首次使用在本 Skill 目录初始化，填写本 Skill 目录的 `.env`，再做无网络检查：

```powershell
py -3.12 .\scripts\bootstrap.py
py -3.12 .\scripts\bootstrap.py --check
```

之后都在本 Skill 目录运行，`.\output` 即本 Skill 目录下的 `output`：

```powershell
.\.venv\Scripts\python.exe .\scripts\extract_transcript.py --input "分享文案或链接" --format markdown --output .\output
.\.venv\Scripts\python.exe .\scripts\extract_transcript.py --batch-file .\links.md --format markdown --output .\output
```

### 方式二：克隆整个 jxskill 仓库

不运行 `bootstrap.py`，也不要用 `--check`：它只检查本 Skill 目录下的 `.venv` 和 `.env`，在这种方式下会误报缺失。直接使用仓库根目录共用的 `.venv` 和 `.env`，并在 `video-transcript/tools/wechat-decrypt` 执行一次 `npm ci`（Chromium 与监控 Skill 共用）。

之后都在仓库根目录运行，`.\output` 即仓库根目录下的 `output`：

```powershell
.\.venv\Scripts\python.exe .\video-transcript\scripts\extract_transcript.py --input "分享文案或链接" --format markdown --output .\output
.\.venv\Scripts\python.exe .\video-transcript\scripts\extract_transcript.py --batch-file .\links.md --format markdown --output .\output
```

### `.env` 读取规则

已在进程环境中的变量优先；否则先找当前运行目录的 `.env`，不存在时才找本 Skill 目录的 `.env`。只读第一个找到的文件，不合并两个文件。详见 `references/configuration.md`。

## 批量文件

`--batch-file` 只接受 UTF-8 `.md` 或 `.txt` 文件，每个非空行包含一个链接。空行忽略，规范化后完全相同的 URL 自动去重；不同短链或查询参数不同的 URL 不合并。严格串行，单条失败时记录行号并继续后续任务，最终汇总总行数、有效链接数、重复跳过数、成功数和失败数。省略 `--output` 时默认使用运行目录下的 `output`，显式指定时必须是目录。

## 输出文件

- `--output` 指向目录时，文件名为 `文案前8字_YYYYMMDD_HHMMSS` 加扩展名：`markdown` → `.md`，`text` 和 `timestamps` → `.txt`，`srt` → `.srt`。前 8 字只统计字母、数字和汉字。
- `--output` 是带扩展名的文件路径时保留指定名称。
- 单条模式下目标文件已存在会直接覆盖（显式路径，或目录模式同一秒生成同名文件）；批量模式自动追加 `_2`、`_3` 等序号，不覆盖。
- 省略 `--output` 时逐字稿写到 stdout，元数据写到 stderr，不写本地记录。
- 默认用 `--format markdown`，只包含基础信息表和清洗逐字稿，不添加分句逐字稿章节。不要把脚本生成的文件名改回平台 ID 等不直观名称。
- 只有用户明确要求纯文本时才使用 `--format text`。
- `timestamps`、`srt` 只使用 ASR 返回的真实时间戳，不伪造。ASR 没返回时间戳时，这时 TikHub 和 ASR 已经计费，脚本先把纯文本逐字稿保存为同目录的 `<原文件名>_纯文本.txt`（stdout 模式直接打印），再以退出码 1 报错。把纯文本文件交给用户，不要重跑。

本地记录 `_records/` 的字段和类型见 `references/configuration.md`。实现或排错 TikHub 字段映射时读取 `references/tikhub-api.md`。

## 退出码与重跑

| 退出码 | 含义 |
|--------|------|
| 0 | 成功；单条已保存或已输出，批量全部成功 |
| 1 | 单条失败，或批量中至少一条失败 |
| 2 | 命令行参数错误 |
| 130 | 用户取消 |

- 退出码 1 时不要自动重跑整条命令：已成功的部分会再次调用 TikHub 和 ASR 计费。按 stderr 中的错误类别向用户报告。
- 批量任务只对 stderr 中“第 N 行失败”的行单独处理：只有临时类错误（网络、超时、429、5xx）才值得重试，把这些行单独执行或另存为新的批量文件；先告诉用户会再次计费。
- 输入错误、内容不可用（私密、删除）、图文笔记、鉴权或余额问题属于永久失败，不重复调用付费接口。
- 缺时间戳报错时纯文本已保存，不重跑。
- stderr 出现“逐字稿已保存，结构化记录未写入”只是警告，退出码仍为 0，不重跑；告诉用户记录没写入及原因。

## 失败处理

- 区分输入错误、内容不可用、供应商错误、下载错误、解密错误、音频提取错误和 ASR 错误。
- 自动重试只发生在 TikHub 解析请求：网络错误、超时、HTTP 或业务码 429、5xx 时，最多共尝试 3 次，间隔 1 秒、2 秒。Qwen ASR、媒体下载、视频号解密和 FFmpeg 都不重试，失败即报错。
- 脚本或依赖尚不可用时明确报告缺失项，不静默降级或伪造逐字稿。
- 不在输出或日志中暴露 API Token、媒体 Token、Cookie、临时媒体 URL 或 `decode_key`。
- 在线端到端运行会调用 TikHub 和 Qwen 并可能产生费用；测试默认全部使用模拟响应。
