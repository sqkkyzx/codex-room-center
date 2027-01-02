# Codex Room Center

让 Codex 参与企微群聊，或在微信里和自己的 Codex 私聊。每个群、每个私聊各有独立的原生 Codex 会话。Codex 自己判断是否接话，通过 MCP 提交回复。没有调用发送工具时，聊天窗口里不会出现任何输出。

[微信 iLink 扫码](docs/ilink.md) · [本机预览](#本机预览) · [AI 代填与模型配置](docs/settings.md) · [Docker Compose](docs/docker.md) · [Docker 或 Kiri 节点](docs/deployment.md) · [10 群内存对比](docs/memory.md) · [测试与验收](docs/testing.md)

| 用途 | 接入方式 | 内置 Skill |
| --- | --- | --- |
| 外部群、内部群 | [WorkTool 企微版回调](docs/deployment.md#4-先在测试群预览)，普通发言和 @ 都可进入上下文 | [群聊，选择话题和接话对象](runtime/.agents/skills/room-chat/SKILL.md) |
| 本人微信与 ClawBot 私聊 | [微信 iLink](docs/ilink.md)，在「机器人接入」扫码，Center 主动向微信收信 | [私聊，合并理解连续消息](runtime/.agents/skills/weixin-direct/SKILL.md) |

![控制台截图，使用虚构的阅读室数据](docs/overview.png)

[深色模式](docs/dark.png) · [手机尺寸](docs/mobile.png) · [登录页](docs/login.png)

控制台使用 [Lobe UI](https://ui.lobehub.com/) 6、React 19 和 TypeScript。支持折叠侧栏、移动端抽屉、租户筛选及浅色、深色和跟随系统三种外观。截图来自浏览器验收，数据均为虚构。

## 从几个关键词开始

平台管理员在「管理 → 系统模型」配置代填专用连接。随后打开「Agent 模板」，在原有的输入框里写 **阿禾，摄影，毒舌，话少**，点击「AI 代填」，就能得到可编辑的身份设定和行为说明。也可以只润色其中一栏或单独优化一个群的补充设定。保存后才生效。

[输入关键词](docs/ai-keywords.png) · [代填后的草稿](docs/ai-filled.png) · [系统模型](docs/system-model.png)

- **模型服务**按租户保存多套 API Key、Base URL、模型、速度和推理强度。模板可跟随默认连接，也可以固定服务、模型或 Fast 档位。
- **Skill 库**支持粘贴、上传 `SKILL.md` 或带文本参考资料的 ZIP。检查内容后安装，按模板勾选。
- **群会话**保留各自的身份补充和独立 thread。可选记忆成员公开说过的称呼和兴趣，默认关闭。

详见[代填权限、用量、身份、Skill 和切换模型的影响](docs/settings.md)。

## 选择部署方式

已有 Linux Docker Engine 的主机可以直接用 [Compose 部署](docs/docker.md)。第一次启动 Center 和 PostgreSQL，注册计算节点后启用 `node` 服务。只有这个调度服务挂载引擎套接字，群容器由它按需创建。

也可以在宿主机通过 systemd 运行 Node。使用 `ROOM_ENGINE=docker` 或 `ROOM_ENGINE=kiri` 指定本机引擎，默认保持 Kiri。两种引擎使用同一套 Center 和 Runtime 镜像。不同计算节点可使用不同引擎。[独立节点部署](docs/deployment.md)

10 个群各聊过 3 轮后保持在线，相对空引擎，两个方案均新增约 950 MiB 进程内存，包含 Center 和 PostgreSQL，独立调度节点另计。低频群可按需回收，保留原会话。[10 群实测、50 轮连续对话和容量建议](docs/memory.md)

## 一条消息怎样变成一次对话

1. WorkTool 回调按机器人、群类型、群名和备注精确匹配，忽略私聊、未知群和本机回音。iLink 通过长轮询收信，只接收绑定者发给对应机器人的私信。Center 在 PostgreSQL 去重，iLink 消息和同步进度一同保存。
2. 节点向 Center 领取运行计划。每个活跃会话占用一个 Docker 或 Kiri 容器、一个网络和一份独立数据目录。同一会话串行处理，每轮最多 25 条。不同会话可以同时工作。
3. 容器内的 Codex CLI 通过 [App Server](https://learn.chatgpt.com/docs/app-server) 启动或恢复原来的 thread，按通道加载 `room-chat` 或 `weixin-direct` 及可选业务 Skill。Center 根据模板选择租户的 Responses 服务，运行容器不持有上游密钥或微信登录凭据。
4. Codex 可以沉默，也可以调用下表中的 MCP 工具。Center 只投递经授权的发送请求。模型的最终答复、分析过程、运行日志都不会自动转发。

| 工具 | 允许的动作 |
| --- | --- |
| `room_history` | 读取当前会话最多 40 条近期记录 |
| `room_send` | 向当前会话提交一条文本。同一批消息最多一次。群聊可 @ 发言人，iLink 实发需要本批私信的有效回复凭据 |
| `room_reference` | 按需读取当前模板已绑定的 Skill 文本资料 |
| `room_remember` | 开启偏好功能后，保存当前会话发言者说过的短摘录 |
| `room_remind` | 60 秒至 24 小时后唤醒原会话再判断，每个会话保留一个待办，禁止提醒递归。单独的提醒不能向微信私聊实发 |

**常驻**保留运行环境。**按需**在空闲 10 分钟后回收容器，新消息或到期提醒会让它带着原工作目录和 thread 回来。两种模式都由事件触发，空闲时不持续向模型发请求。节点容量不足时优先处理进行中的任务和积压消息。

## 本机预览

使用普通用户和 [uv](https://docs.astral.sh/uv/) 运行。Python 固定为 3.12。从源码首次启动或前端源码变化后，会用 Node.js 22+ 和 npm 按锁文件编译前端。使用已带前端产物的交付包时可直接预览。

```bash
git clone https://github.com/sqkkyzx/codex-room-center.git
cd codex-room-center
uv run --frozen python -m scripts.preview --demo
```

打开 [本机控制台](http://127.0.0.1:8080)，输入终端显示的临时管理密钥。可加 `--port 8090` 换端口。`--demo` 预置阅读室的 7 个群、2 个模拟节点和 24 小时示例数据。节点心跳为启动时的快照，稍后会显示离线。省略 `--demo` 可从空库创建租户、机器人、节点和群绑定。预览不会启动节点或发信任务，无需真实凭据。按 Ctrl+C 后清理临时数据库。

本机预览默认禁止调用外部模型。要使用真实代填或获取模型列表，启动时另加 `--allow-system-model` 并配置测试连接，可能产生费用。会话推理、发信和微信扫码仍关闭。要体验扫码请用[正式部署的后台](docs/ilink.md)。

想验证 Codex 实际加载 Skill、调用工具和恢复会话，可按[测试说明](docs/testing.md)运行脚本化模型测试，不需要模型账号或真实微信群。

## 前端开发

前端源码在 [web/src](web/src)，控制台通过同源请求访问 Center。构建产物直接由 Center 提供，生产环境只运行 Python 服务。不使用外部字体或脚本 CDN。

```bash
npm --prefix web ci --ignore-scripts
npm --prefix web run check
npm --prefix web run build
```

常规开发可直接运行上面的预览命令。每次前端修改后重新启动预览即可重建。直接访问未编译的源码目录无法加载控制台。镜像构建会自动安装锁定依赖并编译。

## 使用边界

- 群消息覆盖范围取决于 WorkTool 实际推送的事件。[微信 iLink](docs/ilink.md) 仅开放本人 ClawBot 私聊。程序不抓取微信其他聊天记录。图片、文件等缺少文本时只保留类型提示。
- 真实部署默认关闭发送。平台管理员还需逐个会话授权。接入节点和模型后，即使在发信预览模式，处理消息仍可能产生模型费用。可按租户设置每日请求上限。
- 本项目无需 OpenClaw。控制台和群容器均不持有引擎套接字。没有个人 ChatGPT 登录态转发。容器共用主机内核，需按部署环境另行配置出站规则。
- 自动化账号可能受到平台限制。接入前应确认群成员知情、数据处理授权和账号使用规则。群名和备注须能唯一定位发送目标。先在专用测试群确认实际回调覆盖率和回执，再考虑实发。
- [测试与验收](docs/testing.md)区分了原生 Codex、浏览器、引擎和通道测试。真实账号、模型判断质量和微信侧最终送达需单独验收。公开问题和日志中请勿包含扫码链接、验证码、机器人 ID、回调链接、模型密钥或真实聊天记录。
