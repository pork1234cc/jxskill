# TikHub 三平台接口摘要

> 接口可能调整。实施和排错时以 TikHub 当前官方文档及 OpenAPI 为准。

## 公共约定

- 中国大陆基础地址：`https://api.tikhub.dev`
- 鉴权：`Authorization: Bearer <TIKHUB_API_KEY>`
- 同时判断 HTTP 状态和响应体业务字段 `code`。
- 保存非敏感的 `request_id` 用于排错和计费核对。
- 媒体地址可能具有时效性，不长期缓存。

## 抖音

首选：

```http
GET /api/v1/douyin/app/v3/fetch_one_video_by_share_url?share_url=...
```

App V3 发生明确的临时供应商错误时，才考虑 Web 分享链接接口。逐字稿任务默认不调用高画质地址接口。

## 视频号

首选：

```http
POST /api/v1/wechat_channels/v2/fetch_video_detail
Content-Type: application/json

{
  "share_url": "https://weixin.qq.com/sph/...",
  "raw": false
}
```

- 分享链接场景只传 `share_url` 这一种作品定位参数；不要补空的 `object_id`、`export_id` 或 `object_nonce_id`。
- `raw` 只是响应结构控制参数，不是作品定位参数；当前实现显式使用 `false` 获取适合下载的精简结构。
- Swagger 中同时展示多个空字段是请求模型示例，不代表正常调用需要发送这些空字段。

重点字段：

```text
data.id
data.media.url
data.media.url_token
data.media.full_url
data.media.decode_key
```

媒体 URL、URL Token 和 `decode_key` 必须作为同一响应快照使用。下载文件需要按 `isaac64-xor-first-128k` 本地解密。

## 小红书

首选：

```http
GET /api/v1/xiaohongshu/app_v2/get_video_note_detail?share_text=...
```

支持 `xiaohongshu.com`、`xhslink.com` 和 `xhslink.cn`。本 Skill 只处理视频笔记，不先调用图文详情接口做付费类型探测。没有视频播放地址时返回不支持，不继续调用其他付费详情接口。

App V2 当前已知的视频笔记结构：

```text
data.data[].id
data.data[].title
data.data[].user.nickname
data.data[].video_info_v2.media.video.duration
data.data[].video_info_v2.media.stream.h264[].default_stream
data.data[].video_info_v2.media.stream.h264[].master_url
data.data[].video_info_v2.media.stream.h265[].default_stream
data.data[].video_info_v2.media.stream.h265[].master_url
```

播放流按“默认 H.264、首个 H.264、默认 H.265、首个 H.265”的顺序选择；同时保留旧版 `video.master_url` 等结构的兼容解析。`data.data` 可能是列表，不能只按嵌套对象读取。

## 错误与重试

- 可重试：连接超时、读取超时、429、5xx、明确的临时上游错误。
- 不重试：401、403、参数错误、余额不足、私密、删除、图文笔记。
- 最大重试次数默认 3；使用指数退避和随机抖动。
- 视频号响应缺少成对媒体地址和密钥时，只记录 `request_id` 与有限深度字段路径，不记录 URL、Token、`decode_key` 或其他字段值。

## 官方资料

- Swagger/OpenAPI：<https://api.tikhub.io/>
- 抖音 App V3：<https://docs.tikhub.io/186826220e0>
- 小红书 App V2 视频笔记：<https://docs.tikhub.io/420136392e0>
- 定价：<https://tikhub.io/pricing>
