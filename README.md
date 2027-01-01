# Codex Room Center

把 WorkTool 企微版收到的群消息交给 Codex。每个群保留一个原生 Codex 会话，普通发言和 @ 消息都可以进入上下文。Codex 自己判断是否接话、何时跟进，并通过 MCP 发言。没有调用发送工具时，群里不会出现任何输出。

[本机预览](#本机预览) · [部署到 Kiri](docs/deployment.md) · [测试与验收](docs/testing.md) · [群聊 Skill](runtime/.agents/skills/room-chat/SKILL.md)

![控制台截图，使用虚构的阅读室数据](docs/overview.png)

[查看手机尺寸截图](docs/mobile.png)。两张截图均来自浏览器验收测试，使用虚构数据。

## 一条消息怎样变成一次对话

1. WorkTool 向各机器人独立的回调地址推送消息。Center 按机器人、群类型、群名和备注精确匹配，在 PostgreSQL 落库去重后立即应答。私聊、未知群和本机昵称的消息会被忽略。
2. 节点向 Center 领取运行计划。每个活跃群占用一个 Kiri 容器、一个网络和一份独立数据目录。同群串行处理，每轮最多 25 条。不同群可以同时工作。
3. 容器内的 Codex CLI 通过 [App Server](https://learn.chatgpt.com/docs/app-server) 启动或恢复原来的 thread，加载内置的 `room-chat` 和可选业务 Skill。模型调用使用租户独立的 OpenAI API Key。
4. Codex 可以沉默，也可以调用下表中的 MCP 工具。Center 只投递经授权的发送请求。模型的最终答复、分析过程、运行日志都不会自动转发。

| 工具 | 允许的动作 |
| --- | --- |
| `room_history` | 读取当前群最多 40 条近期记录 |
| `room_send` | 向当前群提交一条纯文本，目标由服务端锁定，同一批消息最多一次 |
| `room_remind` | 60 秒至 24 小时后唤醒原会话再判断，每群保留一个待办，禁止提醒递归 |

**常驻**保留运行环境。**按需**在空闲 10 分钟后回收容器，新消息或到期提醒会让它带着原工作目录和 thread 回来。两种模式都由事件触发，空闲时不持续向模型发请求。节点容量不足时优先处理进行中的任务和积压消息。

## 本机预览

在有 [uv](https://docs.astral.sh/uv/) 的普通用户终端运行。Python 固定为 3.12。

```bash
git clone https://github.com/sqkkyzx/codex-room-center.git
cd codex-room-center
uv run --frozen python -m scripts.preview
```

打开 [本机控制台](http://127.0.0.1:8080)，输入终端显示的临时管理密钥。可加 `--port 8090` 换端口。预览从空数据库开始，可以创建模拟租户、机器人、节点和群绑定。此命令不启动节点和发信任务，不需要真实凭据。按 Ctrl+C 后清理临时数据库。

想验证 Codex 实际加载 Skill、调用工具和恢复会话，可按[测试说明](docs/testing.md)运行脚本化模型测试，不需要模型账号或真实微信群。

## 使用边界

- 仅支持 WorkTool 企微版回调的外部群和内部群。覆盖范围取决于机器人实际推送的事件，程序不会主动抓取微信记录。图片、文件等缺少文本时只保留类型提示。
- 真实部署默认关闭对群发送。平台管理员还需逐群授权。接入节点和模型后，即使在发信预览模式，处理消息仍可能产生模型费用。可按租户设置每日请求上限。
- 本项目不使用 OpenClaw、Docker Engine 或 Compose。仅节点访问 Kiri 本机兼容 API。没有个人 ChatGPT 登录态转发。容器共用主机内核，需按部署环境另行配置出站规则。
- 自动化账号可能受到平台限制。接入前应确认群成员知情、数据处理授权和账号使用规则。群名和备注须能唯一定位发送目标。先在专用测试群确认实际回调覆盖率和回执，再考虑实发。
- 此版本已用真实 Kiri、Codex CLI 和 PostgreSQL 搭配模拟的 WorkTool 与模型接口验证。真实账号、模型判断质量和微信侧最终送达仍需单独验收。公开问题和日志中请勿包含机器人 ID、回调链接、模型密钥或真实聊天记录。
