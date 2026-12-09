# 配置说明

配置默认读取环境根的 `.env`，进程环境中的同名变量优先。Skill 紧邻父目录存在 `skills-workspace.json`，且其中 `skills` 名称列表包含当前 Skill 目录名时，以该父目录为环境根；否则以独立 Skill 根目录为环境根。不会继续向上搜索，也不会读取其他未声明项目的配置。

环境根统一保存 `.env`、`.venv/` 和 `.cache/ms-playwright/`。`scripts/bootstrap.ps1` 使用同一定位规则，已有 `.env` 不覆盖。Python 运行包和 Node 依赖仍来自当前 Skill，账号、素材、案例及临时媒体仍写入当前 Skill 目录。

CLI `--env-file` 可以指向 Skill 内文件，或精确指向已声明环境根的 `.env`；这不会放开其他父目录文件的读取或业务数据的写入权限。`PLAYWRIGHT_BROWSERS_PATH` 必须填写环境根 `.cache/ms-playwright` 的绝对路径（`bootstrap.ps1` 把 Chromium 安装在这里）；相对路径会随工作目录变化而失效。

## 基础配置

```env
TIKHUB_API_KEY=your_tikhub_api_key
```

账号清单固定保存在项目 `1-对标账号/accounts.md`。旧版 `.env` 里如果还有 `ARTICLEMONITOR_STORAGE_BACKEND=feishu`，运行时会报错，删除这一行即可。

## 本地记录

每次新增或刷新案例（含手动提取命中已有案例），都会从案例 Markdown 读取字段，向 Skill 根 `_records/monitor.case.jsonl` 追加一行完整快照，同一 `案例 ID` 以最后一行为准；`_records/monitor.case.schema.json` 保存字段名和类型。该目录被 Git 忽略。

| 字段 | 类型 |
| --- | --- |
| 案例 | text（书名或标题｜作者｜采集时间） |
| 案例 ID | text，主键 |
| 采集时间 | datetime（ISO 8601） |
| 原始链接 | url |
| 平台 | single_select（douyin、wechat_channels） |
| 作者、书名、标题/描述 | text |
| 话题 | multi_select |
| 点赞、收藏、评论、转发 | number |
| 时长、清洗逐字稿 | text |

## 监控新增素材与手动提取额外配置

```env
DASHSCOPE_API_KEY=sk-your_dashscope_api_key
DASHSCOPE_ASR_WORKSPACE_ID=your_workspace_id
DASHSCOPE_ASR_BASE_URL=https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1
DASHSCOPE_ASR_REGION=cn-beijing
DASHSCOPE_ASR_MODEL=qwen3-asr-flash
DASHSCOPE_ASR_LANGUAGE=zh
DASHSCOPE_ASR_ENABLE_ITN=false
```

监控处理新增素材和手动提取新作品时，还要求 FFmpeg 和 FFprobe 位于 `PATH`，或分别配置 `FFMPEG_PATH`、`FFPROBE_PATH`。手动提取若命中已有案例，不会再次调用媒体工具或 ASR。

视频号新增监控素材或手动提取新作品还要求：

- Node.js 20+
- `scripts/wechat-decrypt/node_modules/` 已安装
- Playwright Chromium 已安装
- Node 不在 `PATH` 时配置 `WECHAT_DECRYPT_NODE_PATH`

`.env` 包含密钥，不得提交、打印、写入 Markdown 或复制到其他目录。

手动提取不访问账号清单。新作品需要 TikHub、DashScope 和媒体工具配置，已有案例只需 TikHub 用于解析稳定案例 ID。
