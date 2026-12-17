# AI 文字与图片生成

文字、图片生成的统一调用：内置服务商（DeepSeek、通义、豆包、Kimi、智谱、硅基流动、OpenAI、Claude、Gemini；图片 豆包 Seedream、OpenAI、智谱、硅基流动）、本机 Claude Code / Codex（用本机已登录的账号）、自定义 1～3（OpenAI 兼容 / Anthropic 兼容）。用法：把本 Skill `scripts/` 里的四个文件一起复制进项目，文件之间用同目录导入。

## 文件

| 文件 | 用途 | 依赖 |
|---|---|---|
| `catalog.py` | 服务商清单：地址、模型（第一个是默认）、申请密钥网址、各家竖图尺寸。**加服务商、改模型只改这里** | 无 |
| `http_api.py` | 云端接口：OpenAI 兼容文字 / 图片、Anthropic 兼容文字、列模型（验证密钥）；报错转成给用户看的中文 | requests |
| `local_cli.py` | 本机工具：查找 Claude Code、Codex，读它们的可选模型，用命令行出文字、Codex 出图 | 无 |
| `service.py` | 统一入口 `AiService`：读写设置、按所选服务商分派、设置页“测试” | 上面三个 |

测试在本 Skill 的 `tests/`（不连真实服务商、不跑真实命令行）。

## 接入

1. 设置存储加四项（敏感项要加密，Windows 可用 DPAPI）：

   | 键 | 默认 | 说明 |
   |---|---|---|
   | `ai_text`、`ai_image` | `{}` | `{"provider": 服务商 id, "models": {服务商 id: 模型}}` |
   | `ai_custom` | `{}` | `{"custom-1": {"name", "protocol", "base_url"}, ...}`，文本、图片两组共用 |
   | `ai_keys` | `""`，**加密** | `{服务商 id: API Key}` 的 JSON 整串；通用的“读全部设置”接口里要清空它，只回传“已填” |

   `AiService(settings)` 只用到 `settings.get(key)` 和 `settings.update(dict)`，约定：
   - `ai_text`、`ai_image`、`ai_custom`：`get` 返回 dict；还没存过返回 `None` 也可以，按空设置处理。
   - `ai_keys`：`get` 返回**解密后**的 JSON 字符串，`update` 收到的也是明文字符串。`AiService` 自身不加密，加密、解密由 settings 对象负责（Windows 可用 DPAPI）。
2. 业务里只调两个方法，失败抛 `AiError`，消息可直接给用户看：
   ```python
   ai = AiService(settings)
   text = ai.generate_text("写一篇……", system="你是小红书文案写手……")
   path = ai.generate_image("一只猫……", Path("out/cover.png"))  # 内置服务商默认 3:4 竖图
   ```
   文字和图片生成都可以传 `timeout=600`（正数，单位秒）。不传时文本默认本机 300 秒、云端 180 秒，图片默认本机 900 秒、云端 300 秒。云端图片链接另有 120 秒下载超时。接口超时后先查生成结果，不自动重发。
   3:4 只对内置图片服务商有效（尺寸按 `catalog.py` 里该模型的写法传）。本机 Codex 不接收尺寸，2026-12-09 实测出的是 1254×1254 方图；自定义服务商也不传尺寸，由对方接口默认决定。要固定比例时出图后自己裁剪。
3. 设置页接口：`state()` 给界面全部内容（清单不带地址）、`save(payload)`（API Key 留空 = 不修改）、`test(slot, form)`（用还没保存的表单值）、`detect(force=True)`（重新检测本机工具）、申请密钥只按 id 打开 `catalog.apply_url(pid)`，不接受界面传来的网址。
   - **异常**：`save`、`test` 参数不对（服务商、接口地址格式、名称或密钥超长等）抛 `ValueError`，其余失败抛 `AiError`，两种消息都能直接给用户看。设置页接口要同时捕获 `ValueError` 和 `AiError`。
   - **测试会真实调用**：`test("text")` 真发一句短话，扣少量额度，本机工具会跑一次命令行（Claude Code 约 6 秒、Codex 约 35 秒）；`test("image")` 不出图，云端请求 `/models` 验证密钥，本机 Codex 跑 `codex login status`、`codex features list` 两条命令行。只在用户点“测试”时调用，不要自动触发。
   - **在后台调用**：`state()`、`detect()` 在检测结果没缓存时（首次、10 分钟过期后、`force=True`）会跑两次 `--version` 子进程，各最多 15 秒；`test`、`generate_*` 更慢。都放在接口请求或后台线程里，不要在界面线程里直接调。

## 设置页界面

整体布局和视觉按 desktop-ui Skill 的设置页模板（左侧分类 + 右侧表单面板 + 底部操作栏，见 desktop-ui 的 `references/guide.md`“设计规则 → 布局”）。本节只规定 AI 这一类里的内容。

- AI 是设置页左侧的一个分类“AI”；右侧表单区上下两组：**文本模型**、**图片模型**，表单区内单列排布，不再分左右栏。
- 每组第一行“服务商”下拉框按 `optgroup` 分三组：内置 / 本机 / 自定义。本机工具**自动检测后放进下拉框**，不单设一组设置：文本组有 Claude Code、Codex，图片组只有 Codex；没检测到显示“（未检测到）”且不可选。
- **“测试”按钮在服务商下拉框同一行右侧**，结果显示在这一行下面（不放行末：结果出现、消失时下拉框会被挤窄又弹回，失败提示也长、放不下）；**结果不常驻**，成功 5 秒、失败 10 秒后自动消失，“测试中…”一直显示到出结果；切换服务商时清掉。
- 下面的行按服务商变化：内置 = API Key（旁边“申请密钥”）+ 模型下拉；本机 = 本机状态（已检测到 · 版本 · 当前模型 + “重新检测”）+ 模型下拉（第一项“跟随 XX 设置”）；自定义 = 名称、协议（只有文本组）、接口地址、API Key、模型手填。
- 自定义 1～3 两组共用：一组里改了名称，另一组下拉框里的名字跟着变。表单在前端存一份工作副本，切换服务商再切回来，没保存的输入还在。
- 已保存的密钥只显示“已保存，不修改就留空”，不回传原文。

## 踩过的坑 / 约定

- **本机 Claude Code**：先找 `~/.local/bin/claude.exe`，没有再用 npm 装的 `claude.cmd`。`.cmd` 经 cmd.exe 转一道，参数里的引号、换行会被转坏，所以**提示词一律走标准输入**；`--system-prompt` 只放一句固定英文（替掉默认那套写代码用的长提示词），调用方的要求拼在正文前。参数：`-p --output-format json --tools "" --no-session-persistence --strict-mcp-config --setting-sources user --permission-mode dontAsk --no-chrome`，结果在 `result` 字段。实测一句话约 6 秒。
- **本机 Codex**：出文字 `exec --json --ephemeral --skip-git-repo-check --sandbox read-only --output-last-message <文件> -`（提示词走标准输入），实测一句话约 35 秒，比 Claude Code 慢很多。出图让它用内置 image_gen 工具，`--output-schema` 要它返回 `image_path`，**只认 `~/.codex/generated_images/<本次会话>` 里、本次开始之后生成的文件**，复制出来后删掉会话原图。出图前检查用 `codex login status`（要 ChatGPT 登录）+ `codex features list`（`image_generation` 为 true），不出图不扣额度。
- **可选模型**：Codex 读 `~/.codex/models_cache.json` 里 `visibility=list` 的、按 `priority` 排，当前模型读 `config.toml` 开头的 `model`；Claude Code 用别名 fable / opus / sonnet / haiku，当前模型读 `~/.claude/settings.json` 的 `model`。界面上加一项“跟随本机设置”（值为空，不传 `--model`）。
- 同一个本机工具同时最多跑 2 个（`MAX_PARALLEL`），多个任务同时生成时排队。
- **Codex 出图实测**（2026-12-09）：`codex_image` 成功出图，1254×1254 方图，约 146 秒。不接收尺寸参数，调用方要给足超时（`IMAGE_TIMEOUT` 900 秒）并在界面显示“生成中”。
- **不传 max_tokens**：OpenAI 新模型改用 `max_completion_tokens`；推理类模型限得太小，额度全用在思考上，回复为空。
- DeepSeek 默认开思考模式，写文案慢，清单里带了 `thinking: disabled`。Gemini 走官方 OpenAI 兼容地址（国内要代理），不用单写适配。
- **图片尺寸各家规则不同**（清单里按模型写好了 3:4）：豆包总像素 92 万～829 万（768x1024 不行）；OpenAI 宽高都要是 16 的倍数（1080x1440 不行）、只返回 b64；智谱 cogview 864x1152、glm-image 1152x1536；硅基流动参数名是 `image_size`、结果在 `images[]`、url 只有 1 小时有效。
- 豆包、智谱、通义（兼容模式）查不到 `/models`：图片“测试”遇到 404 如实提示“没法在不出图的情况下验证”，不要当成功。
- Anthropic 兼容地址两种写法都认（带不带 `/v1`）；请求头同时带 `x-api-key` 和 `Authorization`，兼容各家中转。

## 清单来源（2026-12-08 核对）

DeepSeek https://api-docs.deepseek.com/ ；通义 https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope ；豆包 https://docs.volcengine.com/docs/82379/1330626 、图片 /docs/82379/1541523 ；Kimi https://platform.kimi.com/docs/api/chat ；智谱 https://docs.bigmodel.cn/cn/guide/develop/openai/introduction ；硅基流动 https://docs.siliconflow.cn/cn/api-reference/chat-completions/chat-completions 、https://docs.siliconflow.com/cn/api-reference/images/images-generations ；OpenAI https://developers.openai.com/api/docs/models 、图片 /api/reference/resources/images/methods/generate ；Claude https://platform.claude.com/docs/en/about-claude/models/overview ；Gemini https://aistudio.google.com/docs/openai 。

模型名来自文档，**还没有用真实 API Key 逐家调过**。本机 Codex 出图 2026-12-09 真出过一次（1254×1254 方图，约 146 秒），会扣额度，开发时不要反复出图。
