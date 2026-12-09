---
name: feishu
description: 在 Python 项目里接入飞书开放平台：多维表格读写与附件、发消息、云文档、分享与转移所有者，扫码创建企业自建应用或机器人并绑定本人，长连接接收消息和卡片按钮回调。用户提到“飞书”“多维表格”“飞书机器人”“飞书推送”“飞书收消息”或要把数据同步到飞书时使用；把本 Skill 的现成文件复制进项目再改，不从头重写。
---

# 飞书

文件在本 Skill 的 `scripts/`，文件之间用同目录导入。按要做的事复制，依赖的文件一起带上：

| 要做的事 | 复制 | 依赖 |
|---|---|---|
| 调接口：凭证、多维表格、附件、消息、云文档、分享与转移所有者 | `feishu_api.py` | requests |
| 扫码创建企业自建应用并开通指定权限 | `feishu_app.py` + `feishu_registration.py` | requests、segno |
| 扫码创建机器人，让机器人私聊扫码人完成绑定 | `feishu_bot.py` + `feishu_app.py` + `feishu_registration.py` + `feishu_ws.py` | 同上 + lark-oapi |
| 长连接收消息、卡片按钮回调，断线自动重连 | `feishu_ws.py` | lark-oapi>=1.9.0、requests，Python 3.11+ |

`feishu_registration.py` 是扫码注册协议，摘自 lark-oapi 1.9.0，只保留同步流程，扫码建应用不再依赖 lark-oapi。

## 接入

1. 读要复制的文件开头的说明：接口限制、权限、踩过的坑都写在那里，照着用。
2. 复制进项目后在文件头注明来源（“复制自 awesome-jxskills/feishu”），项目特有的改动写在来源下面。
3. 凭据（App ID、App Secret、表格 token）放项目的 `.env` 或加密设置，不写进代码。
4. 对应的测试在本 Skill 的 `tests/`，需要时一起复制改成项目的测试。

## 收尾

在项目里改出了通用的改进（新接口、修 bug、新踩的坑），同步回本 Skill 的 `scripts/`，跑 `tests/`，并告诉用户。
