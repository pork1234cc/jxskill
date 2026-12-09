---
name: video-reference-monitor
description: 使用自包含工具登记并监控抖音或微信视频号对标账号，也可把单条公开视频的文案提取进对标案例库（3-对标案例）；用户说“记录对标”“监控对标”“手动提取文案”，明确要求把某条作品存进对标案例库，或用“监控”描述点赞、收藏、评论、转发、转赞比、时间时使用。一般的逐字稿提取（批量、小红书、SRT/时间戳、指定输出目录）用 video-transcript。不用于文案改写、评分或创建定时任务。
---

# 对标账号登记、监控与手动文案提取

本 Skill 使用通用 Agent Skill 结构，不依赖特定 Agent 产品。业务源码、素材和临时文件都属于当前 Skill，不得导入或调用其他 Skill 的业务代码。配置、Python 虚拟环境和浏览器缓存可以使用显式声明的共用工作区。

## 执行前检查

以本 `SKILL.md` 所在目录作为 Skill 根。如果紧邻父目录的 `skills-workspace.json` 中 `skills` 列表包含当前 Skill 目录名，则该父目录是环境根；否则环境根就是 Skill 根。声明格式错误时停止。下文 `<ENV_ROOT>` 必须替换为解析后的绝对环境根路径；执行命令时工作目录仍设为 Skill 根。

确认存在：

- 环境根 `.venv/Scripts/python.exe`
- `scripts/article_monitor/`
- `scripts/bootstrap.ps1`
- `assets/env.example`
- 环境根 `.env`

缺少虚拟环境或配置时停止，并根据需要读取 [配置说明](references/configuration.md) 报告缺失项；不得自动安装依赖、复制其他项目的 `.env` 或猜测密钥。

## 本地数据

全部数据保存在 Skill 根：账号清单 `1-对标账号/accounts.md`，监控素材 `2-素材库/`，人工案例和手动提取 `3-对标案例/文案/`。每次新增或刷新案例，都会向 `_records/monitor.case.jsonl` 追加一条结构化记录（字段见 [配置说明](references/configuration.md#本地记录)），供以后导入表格或接其他写入方式。

## 记录对标

用户输入“记录对标 + 作品链接”或“作品链接 + 记录对标”时，提取唯一的抖音或微信视频号 HTTP/HTTPS 作品链接，在 Skill 根执行：

```powershell
& "<ENV_ROOT>\.venv\Scripts\python.exe" -X utf8 -m article_monitor record "作品链接" --json
```

登记按“平台 + API 查询 ID”向 `1-对标账号/accounts.md` 幂等写入账号。命令完成后立即停止，不得读取作品列表、下载媒体或调用 ASR。

没有唯一支持链接时停止并说明；不得因“记录对标”指令而自动提取文案。

## 手动提取文案

只有两种情况触发：用户输入“手动提取文案 + 作品链接”，或明确要求把某条作品的文案存进对标案例库（`3-对标案例`）。此时提取唯一的抖音或微信视频号 HTTP/HTTPS 作品链接，在 Skill 根执行：

```powershell
& "<ENV_ROOT>\.venv\Scripts\python.exe" -X utf8 -m article_monitor extract "作品链接" --json
```

用户只说“提取这个视频的文案”“转成逐字稿”而没有提到对标案例库时，不使用本 Skill。批量提取、小红书、SRT/时间戳格式或要求指定输出目录的逐字稿提取，使用 video-transcript。

手动提取不登记账号、不读取账号作品列表，也不应用监控时间窗口或传播指标。新作品直接下载、解密（视频号）、提取音频并调用 ASR，Markdown 固定保存到 `3-对标案例/文案/`，文件名为“标题或描述前 50 字_执行时间（`YYYYMMDD_HHMMSS`）.md”，标题和描述都为空时用作品 ID。新作品需要 TikHub、DashScope 和 FFmpeg 配置，视频号还需要 Node.js 与 Playwright Chromium。

执行前会按案例 ID 递归检查 `2-素材库/` 与 `3-对标案例/文案/`。相同作品已存在时直接返回现有 Markdown，不下载媒体、不调用 ASR，并补写一条案例记录。

新作品的 Markdown 已生成、但写 `_records/` 失败时，命令返回 `ok: false` 且不带文件路径。这时文件可能已经生成；用同一链接重跑一次即可命中已有文件（`action: existing`）并补写记录，不会重复 ASR。

没有唯一支持链接时停止并说明。不得添加输出目录参数、写到 Skill 根之外、把“提取文案”误解为文案改写，或在一次命令中猜测处理多个链接。

## 监控对标

用户明确说“监控对标”且没有额外监控参数时，在 Skill 根执行：

```powershell
& "<ENV_ROOT>\.venv\Scripts\python.exe" -X utf8 -m article_monitor monitor --json
```

用户同时提供自然语言筛选条件时，先用一句话回显本轮实际条件，然后直接转换为 CLI 结构化参数并执行，不等用户确认（明确发出监控请求即授权本次执行）。只有条件含糊或混合“且/或”时才停下请用户澄清。核心程序不接收自然语言，也不得猜测含糊条件。

指标映射：

- 点赞、赞 → `like_count`
- 收藏 → `fav_count`
- 评论 → `comment_count`
- 转发、分享，以及“转 500”这类单字简称 → `forward_count`（抖音接口的分享数 `share_count` 已归一为 `forward_count`）
- 转赞比、转发点赞比、分享点赞比 → `forward_like_ratio`，计算公式固定为转发数除以点赞数

比较词映射：

先匹配否定式：“不超过”里含“超过”、“不低于”里含“低于”、“不少于”里含“少于”，必须先按否定式整体映射，再匹配下面其他词。

- “不超过”“不高于”“不多于”“最多”“至多”“以下” → `lte`
- “不少于”“不低于”“至少”“最少”“以上”，以及“点赞 500”这类未写比较词的指标数字 → `gte`
- “超过”“高于”“多于”“大于” → `gt`
- “低于”“少于”“小于”“不到” → `lt`
- “等于”“恰好” → `eq`

数值带“万”“w”“W”时乘以 10000，带“千”“k”“K”时乘以 1000，例如“点赞 1.2万” → `like_count:gte:12000`、“转发不超过 5k” → `forward_count:lte:5000`。转赞比是比例，不做换算。

每个指标生成一个 `--filter "字段:运算符:阈值"`。多个条件默认使用 `all`，无需额外参数；只有用户明确说“或”“任一”时才增加 `--filter-logic any`。例如“监控点赞 500，转赞比至少 1.5”执行：

```powershell
& "<ENV_ROOT>\.venv\Scripts\python.exe" -X utf8 -m article_monitor monitor --filter "like_count:gte:500" --filter "forward_like_ratio:gte:1.5" --json
```

“最近 N 小时”增加 `--window-hours N`；“最近 N 天”先换算成小时再传入。未说明时间时不传该参数，使用默认 72 小时。明确说“或”时的示例参数为 `--filter-logic any`。

自定义指标条件整体替换原有指标门槛，没有提到的指标不参与筛选。没有自定义指标条件时继续使用原有默认门槛。混合“且/或”、负数、无法确定指标或比较关系时，必须停止并请用户澄清，不得自行改写逻辑。

监控只从 `1-对标账号/accounts.md` 读取账号，并把新素材 Markdown 保存到 `2-素材库/<账号中文名称>/`。人工筛选后的文件可移动到 `3-对标案例/文案/`；监控只刷新时间窗口内的已有作品，并在文件当前位置刷新数据。不得增加输出目录参数、写到 Skill 根之外、并发下载或 ASR。

详细窗口、门槛、本地目录和幂等规则见 [数据契约](references/data-contracts.md)。仅在执行监控或诊断监控结果时读取该文件。

## 结果处理

- 失败时进程退出码为 1，但 stdout 仍是完整 JSON，照常解析。
- 顶层 `ok` 为 `false` 且带 `error` 时，是整条命令失败，原样报告该错误。
- 登记成功时报告账号、`account_action` 和本地 `account_id`。
- 手动提取成功时报告 `action`（`create` 或 `existing`）、案例 ID 和 Markdown 路径。
- 监控时报告账号数，以及新增、更新、跳过和失败数量。`summary.failed` 大于零时 `ok` 也为 `false`，仍要报告新增、更新、跳过数，再原样列出错误：整轮汇总在 `summary.errors`，各账号在 `results[].summary.errors`。
- `skipped` 同时包含时间窗口外、非视频、未达筛选门槛三种情况，报告为“跳过”，不要说成“未达标”。
- `accounts` 为 0（`accounts.md` 不存在或没有账号）时，提示用户先用“记录对标 + 作品链接”登记账号。
- 不得伪造成功、吞掉失败、自动重试整轮任务或启动后台定时监控。
- 用户明确发出“记录对标”“监控对标”或“手动提取文案”即授权本次 TikHub 查询和 Skill 根内约定目录的读写；安装依赖、删除数据或创建定时任务仍需另行授权。
