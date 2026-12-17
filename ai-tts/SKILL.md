---
name: ai-tts
description: 为 Python 桌面或服务项目接入文字转语音（TTS）、音色试听、长文本合成、分段缓存和授权音色复刻。可选 Windows 本地语音、百炼 CosyVoice、兼容 /audio/speech 的服务或自定义引擎。用于移植通用语音模块，不含应用界面或内容创作流程。
---

# AI 语音合成

复制 [ai_tts.py](scripts/ai_tts.py) 和按需选用的 [tts_providers.py](scripts/tts_providers.py) 到目标项目同一目录。Python 3.10+。核心只用标准库，内置引擎依赖见 [requirements.txt](requirements.txt)。配置、凭据、保存目录、播放方式和任务进度由调用方管理。

## 最小接入

```python
from ai_tts import Speech, Voice
from tts_providers import WindowsSpeech

engine = WindowsSpeech()
names = engine.list_voices()
if not names:
    raise RuntimeError("本机没有可用的系统音色")
voice = Voice("sapi", names[0], rate=1.0, volume=50)
speech = Speech(engine)
wav_bytes = speech.preview("你好，欢迎使用语音合成。", voice)
```

- `Voice(model, voice, rate, volume)` 不含凭据。语速 0.5 到 2，音量为 0 到 100 的整数。系统语速按 SAPI 档位近似映射。音色列表由引擎或宿主提供，切换服务时按服务分别保存选项。
- `Speech(engine, cache_dir=path, limit=300, timeout=120)` 接收可选缓存目录、每段字符上限和每段超时秒数。仅合成纯文本。根据服务商实际限制调整 limit。接入 GUI 时放到工作线程，进度回调不要再次调用同一实例合成。
- `p = speech.plan(text, voice)` 只在本地统计片段数、待合成的不同片段数 requests 和这些片段的字符数 characters。调用收费服务前先告知预计请求数，按授权执行。字数用于预估，不等同于账单。
- `speech.preview(short_text, voice)` 要求单段，可能计费一次。正式调用 `speech.synthesize(text, voice, max_requests=p.requests, progress=callback)` 返回 WAV 字节。进度回调参数为已完成段数、总段数。也可 `speech.save(text, voice, path, max_requests=p.requests)` 保存新 WAV，不覆盖旧文件。目标目录需支持硬链接。
- 合成失败抛 SpeechError，参数错误抛 ValueError，文件失败抛 OSError。无隐式重试或切换服务。启用缓存后，每成功一段立即保存音频，同一实例串行合成。失败后先核实服务端结果再重新预估。缓存包含语音内容，按用户隔离目录，不跨账号共享。音色内容更新但 ID 不变时请切换缓存目录。

## 更换引擎

- WindowsSpeech 使用系统已安装的 SAPI 音色，依赖 pywin32，无需云端凭据。
- `CosyVoice(workspace, key, region="cn-beijing")` 接收百炼业务空间 ID 和对应地域的凭据。合成用 websocket-client，可传入 `Voice("cosyvoice-v3-flash", "longanyang")`，其他组合请查[音色列表](https://help.aliyun.com/zh/model-studio/cosyvoice-voice-list)与[合成协议](https://help.aliyun.com/zh/model-studio/cosyvoice-websocket-api)。系统音色与复刻音色按模型区分。
- 仅用户明确授权使用声音及上传录音后，才用 `engine.create_voice(wav_bytes, model, prefix, authorized=True)` 上传 WAV。前缀为 1 到 10 个英文字母或数字。保存返回的 voice_id 与目标模型。按需单次调用 `engine.voice_status(voice_id)` 或 `engine.list_voices(page=0, size=10)` 查询自定义音色。状态为 OK 后用原模型和该 ID 合成。每次操作各发一个 HTTP 请求，超时先查记录，避免重复创建。详见[音色管理协议](https://help.aliyun.com/zh/model-studio/voice-clone-design-http-api)。
- `CompatibleSpeech(base_url, key)` 用 requests 请求可信 HTTPS 根地址下的 `/audio/speech`。需支持 [Speech 协议](https://developers.openai.com/api/reference/cli/resources/audio/subresources/speech/methods/create) 的 PCM 和 speed 参数。模型及音色由调用方提供，音量保留默认值。HTTP 超时是网络等待限制。
- 自定义引擎提供不含凭据的稳定字符串 cache_id 和 `speak(text, voice, timeout)`，每段返回 24 kHz 单声道 16 位小端有符号 PCM 字节。总装由 Speech 生成一个 WAV 文件头。

凭据通过宿主环境或安全设置注入，不记录明文。运行 [测试](tests/test_speech.py) 使用 `python -m pytest -q tests`。云端协议全部模拟，Windows 有可用音色时会在内存中合成一句，不播放或上传。
