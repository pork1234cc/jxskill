---
name: feishu
description: 在 Python 项目代码里接入飞书开放平台：多维表格读写与附件、发消息、读云文档文本、分享与转移所有者，扫码创建企业自建应用或机器人并绑定本人，长连接接收消息和卡片按钮回调。用户提到“飞书”“多维表格”“飞书机器人”“飞书推送”“飞书收消息”，或要在自己的 Python 项目代码里接入飞书时使用；本 Skill 不会直接把数据同步到飞书，是把现成文件复制进项目再改，不从头重写。只支持飞书国内版。
---

# 飞书

文件在本 Skill 的 `scripts/`，文件之间用同目录导入。按要做的事复制，依赖的文件一起带上：

| 要做的事 | 复制 | 依赖 |
|---|---|---|
| 调接口：凭证、多维表格、附件、消息、读云文档文本、分享与转移所有者 | `feishu_api.py` | requests |
| 扫码创建企业自建应用并开通指定权限 | `feishu_app.py` + `feishu_registration.py` | requests、segno |
| 扫码创建机器人，让机器人私聊扫码人完成绑定 | `feishu_bot.py` + `feishu_app.py` + `feishu_registration.py` + `feishu_ws.py` | 同上 + lark-oapi |
| 长连接收消息、卡片按钮回调，断线自动重连 | `feishu_ws.py` | lark-oapi>=1.9.0、requests，Python 3.11+ |

`feishu_registration.py` 是扫码注册协议，摘自 lark-oapi 1.9.0，只保留同步流程，扫码建应用不再依赖 lark-oapi。

只支持飞书国内版：接口地址固定 `open.feishu.cn`。Lark 国际版账号扫码时 `create_app` 返回 `brand="lark"`，建出的应用用不了，要提示用户换飞书国内版账号。

## 接入

1. 读要复制的文件开头的说明：接口限制、权限、踩过的坑都写在那里，照着用。
2. 复制进项目后在文件头注明来源（“复制自 jxskill/feishu”），项目特有的改动写在来源下面。
3. 凭据（App ID、App Secret、表格 token）放项目的 `.env` 或加密设置，不写进代码。
4. 对应的测试在本 Skill 的 `tests/`，需要时一起复制改成项目的测试。

## 多维表格预检和回读

- `plan_fields(fields, spec, compatible=...)` 对已经取得的字段清单做本地预检，按列名和类型返回 missing 和 mismatched。spec 与 ensure_fields 相同，可用 `{"列名": {1}}` 指定额外允许的类型。预检不检查选项和格式。执行 ensure_fields 会补缺失列，已有列类型不动。
- `compare_fields(expected, record["fields"], text_fields=("列名",), attachment_fields=("附件列",))` 比较已回读的数据，只返回不一致的列名。默认比较原值，富文本按显示文字比较，附件按 file_token 和顺序比较。缺列会报告差异，格式不明的附件会报错。两项比较都不发请求，回读有差异时先核实，不自动重写。

## 阻塞调用

- `create_app`、`create_standard_app`、`create_bot` 会阻塞到用户扫码确认、取消或二维码过期（最长约 3600 秒）：放后台线程；界面“取消”时对传入的 `cancel_event` 调 `set()`；运行时会临时替换 `feishu_registration` 模块级的 `requests`，同一进程同一时刻只运行一个（调用方加锁或禁用按钮）。
- `bind_owner` 阻塞最长 `timeout` 秒（默认 600），放后台线程。结果：返回 dict = 绑定成功；返回 `None` = `stop_event` 被设置、主动停止；抛 `TimeoutError` = 期限内本人没回复；抛 `RegisterError` = 长连接被拒绝，要重新扫码创建。
- `feishu_api` 的响应超时和网络错误不自动重试（写操作超时可能已生效），只有限流、写冲突等暂时错误会退避重试。

## 需用户确认的操作

下面这些会改动别人能看到的内容、无法撤回或对外发出消息。项目代码里由用户的明确操作触发；Agent 联调或测试时要调用，先问用户：

| 操作 | 函数 |
|---|---|
| 公开链接到互联网 | `set_link_share` 传 `anyone_readable` / `anyone_editable`（默认 `tenant_readable` 只在企业内可读） |
| 转移所有者（转出后应用只保留协作者权限） | `transfer_owner` |
| 给文档加协作者 | `add_member` |
| 删除数据表、删除记录 | `delete_table`、`delete_record`、`batch_delete_records` |
| 发消息、更新已发出的卡片 | `send_message`、`send_text`、`send_image`、`send_card`、`update_card`、`webhook_send`；`feishu_bot.send_text` 和 `bind_owner`（会私聊本人） |
| 整列替换附件、批量改写已有记录 | `update_record`（传附件列时整列替换）、`batch_update_records`、`upsert_records` |

## 收尾

在项目里改出了通用的改进（新接口、修 bug、新踩的坑），同步回本 Skill 的 `scripts/`，跑 `tests/`，并告诉用户。
