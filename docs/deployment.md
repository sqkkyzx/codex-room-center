# 在已有 Linux 主机上部署

单机 Docker 用户可直接按 [Compose 快速部署](docker.md)操作。本页适用于使用外部 PostgreSQL、独立宿主机节点或混合引擎的情况。

已在 Linux x86_64、Docker Engine 29.10.2 和 Kiri Lite 0.3.4 上验证，使用 Python 3.12、Codex CLI 0.177.4 和 PostgreSQL 17。每台主机由管理员指定本地引擎，Node 只管理当前节点的群。每个数据库运行一个 Center。PostgreSQL 使用独立的持久存储。

## 1. 准备程序和镜像

按 [Docker Engine Linux 安装文档](https://docs.docker.com/engine/install/)或 [Kiri Linux 文档](https://docs.runkiri.com/kiri-runtime/linux/)准备本机服务。使用本机的标准 Linux 引擎和默认 UID 映射。Docker Desktop、rootless 和自定义 UID 映射未验证。

| 引擎 | 环境变量 | 默认路径 | 配置自定义路径 |
| --- | --- | --- | --- |
| Docker | `ROOM_ENGINE=docker` | `/var/run/docker.sock` | `DOCKER_SOCKET` |
| Kiri | `ROOM_ENGINE=kiri` | `/run/kiri/docker.sock` | `KIRI_SOCKET` |

也可在子命令前传 `--engine docker` 和 `--socket /绝对路径`。未指定时保留 Kiri 默认值。引擎不匹配时退出，不会自动切换。Docker 选择双方支持的 API 版本，客户端范围为 1.41 至 1.57。建议使用 28 及以上版本，旧版回环端口存在[同一二层网络可达的限制](https://docs.docker.com/engine/network/port-publishing/)。Node 只连接本地 Unix socket，忽略 Docker CLI context 与 `DOCKER_HOST`。

接触该套接字的账号应视为主机管理员。不要把套接字交给 Center、群容器或公开 CI 作业。

下面假设受信任的代码已检出到 `/opt/codex-room-center`，仅管理员可修改。依赖 Bash、curl、tar、xz、sha256sum 和系统 python3。构建可在无引擎的 Linux x86_64 构建机上完成。

```bash
cd /opt/codex-room-center
scripts/bootstrap-linux.sh
export PATH="$PWD/.local/bin:$PATH"
uv sync --frozen --no-dev
scripts/build-images.sh dev
(cd dist && sha256sum -c SHA256SUMS)
crane validate --tarball dist/room-center.tar
crane validate --tarball dist/room-runtime.tar
```

引导脚本按 SHA-256 验证 Node.js 24.21.0、uv、crane 和独立版 Codex CLI，工具安装在项目的 `.local/`。镜像基于固定摘要的 Python 基础镜像，依赖使用锁文件及哈希。构建脚本用 npm 锁文件和 TypeScript 编译 Lobe UI 控制台，向 Center 镜像写入 JS、CSS、gzip 副本和依赖许可声明。Node.js 和 npm 仅用于构建。镜像不会推送到外部仓库。

若已取得可信的镜像包，可跳过构建，将两个 tar 和校验文件放入 `dist/`。运行节点只需对应版本的源代码、uv 和 `uv sync --frozen --no-dev` 生成的环境。

在部署机用有权访问所选引擎的管理员账号导入。下例用 Docker，改为 `export ROOM_ENGINE=kiri` 即可使用 Kiri。分离部署时仅在 Center 所在主机加载 Center 镜像，在各计算节点加载 Runtime 镜像。

```bash
export ROOM_ENGINE=docker
.venv/bin/python -m node version
.venv/bin/python -m node load dist/room-center.tar dist/room-runtime.tar
```

## 2. 启动 Center

先创建可从 Center 容器访问的 PostgreSQL 数据库和专用账号，授予此库建表、建索引和迁移权限。容器内的 `127.0.0.1` 只指向容器本身。推荐使用带证书校验的数据库连接。下面的命令交互读取数据库 URL，生成权限为 0600 的配置，拒绝覆盖旧文件。

```bash
cd /opt/codex-room-center
install -d -m 0700 /etc/room-center
.venv/bin/python -m scripts.new_config /etc/room-center/center.env --engine "$ROOM_ENGINE" --url https://rooms.example.org
(
  set -a
  . /etc/room-center/center.env
  set +a
  .venv/bin/python -m node center --image localhost/room-center:dev
)
curl -fsS http://127.0.0.1:8080/healthz
```

请替换示例域名并使用 HTTPS 根地址。首次启动会建表，数据库就绪后健康检查返回 `{"status":"ok"}`。首次登录可使用登录页右上角的外观切换器，刷新页面后需要再次输入密钥。请保管好 [Center 配置](../deploy/center.env.example)。

| 字段 | 含义 |
| --- | --- |
| `ADMIN_TOKEN` | 平台管理密钥，用于登录控制台。与租户和节点密钥分开保管 |
| `CENTER_KEY` | 加密模型凭据和机器人 ID，并用于派生群凭据，必须与数据库一起安全备份 |
| `DATABASE_URL` | PostgreSQL 连接 URL，用户名和密码中的特殊字符应做 URL 编码 |
| `PUBLIC_URL` | 生成 WorkTool 回调链接的 HTTPS 根地址 |
| `ENABLE_LIVE_SEND` | 默认 0。以 0 启动时撤销以前的逐群授权，取消待提交的发信和原实发群的提醒 |
| `IDLE_SECONDS` | 按需模式中，从最近事件算起的空闲时间，默认 600 秒 |
| `MODEL_BASE_URLS` | 可选。留空仅允许公网 HTTPS。填入一组以逗号分隔的完整 Base URL 后，系统代填和所有租户只能选择这些服务。[内网网关配置](settings.md#内网网关) |
| `DEDUP_SECONDS` | 缺少上游消息 ID 时同群短期去重窗口，默认 3 秒，设为 0 可关闭 |

Center 仅向主机 `127.0.0.1:8080` 发布端口。可通过 `--port` 更改端口，或通过 `--network` 指定本机引擎的已有网络。反向代理应保留 Authorization 和请求体，关闭包含完整 URL、身份信息、请求体或响应体的日志。建议按来源限制路由。

| 路径 | 可访问者 |
| --- | --- |
| `POST /hooks/worktool/{secret}` | WorkTool。链接本身是凭据，外部仅开放此路径，尽量再限制来源 |
| `POST /node/sync` | 受信节点 |
| `POST /runtime/*` | 群容器。对 `/runtime/v1/responses` 关闭 SSE 缓冲，读取超时至少 300 秒 |
| `/`、静态资源、`/api/*`、`/healthz` | 管理网络和运维人员 |

请求体上限 10 MiB。无需文件内容时关闭 WorkTool 文件 Base64 推送。容器经反向代理访问 Center 时，确认它能解析域名和验证 TLS 证书。建议用防火墙将群容器出站限制到 Center 和必要 DNS，禁止访问其他内部服务。

## 3. 连接节点

用 `ADMIN_TOKEN` 登录。在「计算节点」注册一个节点，按可用内存和 CPU [设置容量](memory.md)。保存只显示一次的节点密钥。复制[节点配置](../deploy/node.env.example)并通过受信任的编辑器填写，已有文件不要覆盖。

```bash
cd /opt/codex-room-center
install -d -m 0700 /etc/room-center
test -e /etc/room-center/node.env || install -m 0600 deploy/node.env.example /etc/room-center/node.env
```

- 在 `node.env` 中写入 `ROOM_ENGINE=docker` 或 `ROOM_ENGINE=kiri`。确保对应引擎已启动并设置开机启动。使用自定义套接字时填写该引擎对应的路径。
- `NODE_TOKEN` 填节点密钥。`CENTER_URL` 由主机访问，`RUNTIME_URL` 由群容器访问。两者应指向同一个 Center，可以使用不同内网域名。
- `RUNTIME_IMAGE` 填已导入的版本标签。镜像、挂载路径、CPU 和内存由本机管理员控制，远程租户不能指定。
- 默认数据根目录为 `/var/lib/room-node`，每群一个子目录，属主为 UID 10001。若自定义路径，需同步调整 systemd 的可写目录。
- 单个群容器默认上限为 1 核、640 MiB 和 192 个进程，根文件系统只读。每群持久目录包含独立的 `workspace` 和 `codex`。不要将宿主机的个人 Codex 配置或登录文件挂入容器。

```bash
install -m 0644 deploy/room-node.service /etc/systemd/system/room-node.service
systemctl daemon-reload
systemctl enable --now room-node.service
systemctl status room-node.service --no-pager
```

使用 [systemd 样例](../deploy/room-node.service)时，Node 以受限的 root 身份启动，以便创建并分配群目录。节点大约每 4 秒拉取计划。在控制台检查其心跳。若轮换节点密钥，须同步更新本机环境文件并重启此服务。

## 4. 先在测试群预览

如果只用本人微信私聊，完成下面第 1 步后，按[微信 iLink 扫码说明](ilink.md)操作即可。Center 主动向微信发起 HTTPS 长轮询，不必开放 WorkTool 回调。节点和运行容器仍需能访问 Center。两种通道可以共用一个 Center。

如需用关键词生成身份设定，先在「管理 → 系统模型」配置独立的代填模型、密钥和每日上限。默认只允许平台管理员使用。选择向租户开放时，各租户管理员共享这套连接的额度。群聊服务单独配置。[完整设置步骤和数据范围](settings.md)

1. 在「租户管理」新建租户。保存租户访问密钥，在「模型服务」给该租户添加兼容 Responses 的连接，并设置租户「请求上限」。上限按 UTC 日统计，0 表示不限。一次 Codex 轮次可能调用模型多次，预览也计数。
2. 在「机器人接入」填写 WorkTool 企微版的 Robot ID 和实际机器人昵称。保存一次性回调链接，按[消息回调文档](https://worktool.apifox.cn/doc-861677)配置 JSON POST，并打开接收新消息。确认机器人会推送普通群消息。不要将回调链接发到群内。
3. 在「群会话」绑定对应机器人、外部群或内部群、完整群名、群备注、模板和节点。群名与备注必须匹配回调，缺少备注时留空。相同机器人下群名和发送目标各自要求唯一。搜索命中同名联系人或其他群仍有错发风险，务必在设备上确认。
4. 在「Agent 模板」设置身份和发言习惯，选择模型、服务速度和推理强度。可从「Skill 库」安装文本技能，再勾选绑定。启用会话后，观察不带 @ 的发言、沉默、发送预览和运行状态。不要把凭据或私人信息写进 Skill。
5. 如需真发，先在配置中将 `ENABLE_LIVE_SEND` 改成 1，重新加载环境，按第 2 节的启动方式加 `--replace` 重建 Center。再由平台管理员对一个已核验的测试群选择「授权实发」，输入发送目标确认。新授权仅覆盖启用且授权后收到的新消息。更换模板会撤销群授权。

WorkTool 按[文本发送接口](https://doc.worktool.ymdyes.cn/api-23520034)提交，按[执行记录](https://doc.worktool.ymdyes.cn/api-43575628)查询。发送目标优先使用备注，缺少备注才用群名。状态 `accepted` 表示命令已受理，`succeeded` 表示查到成功执行记录，均无法证明群成员已读。对于 `unknown` 不自动重发，应先在设备上核实。

## 5. 停用、恢复与升级

首次加入 iLink 时，同步升级 Center 和 Runtime，运行时镜像中需带上 `weixin-direct`。启动时 Center 会更新原有数据库结构，原有机器人继续使用 WorkTool。每个数据库只运行一个 Center。iLink 的暂停、断开和重新扫码见[连接管理](ilink.md#暂停断开和重连)。

- 如需切换同机引擎，先暂停群会话，在旧引擎上确认相关容器和网络已回收，再停止 Node。保留相同的节点凭据和 `ROOM_DATA`，在新引擎导入镜像，更新 `node.env` 后重启 Node。先在预览中验证原 thread。不要让两个调度进程同时管理同一组数据。迁移 Center 时还需保留原数据库与加密密钥，避免同时运行两个 Center。

- 暂停群会话后继续收件，节点回收容器，保留历史和工作目录。可先切回预览再处理故障。已经交给 WorkTool 的消息无法撤回。若需要彻底停止收集，请同时关闭机器人回调。
- 遇到请求上限、租约过期或恢复失败，请先核实用量、节点连通和对应目录，再在会话中重试。已有 thread 的群不能直接换节点。丢失工作目录时系统会报告恢复失败，不会悄悄新建空对话。
- 群消息、回复和会话上下文可能以明文保存在 PostgreSQL 及节点卷。按使用场景设置访问控制、保留周期、加密备份和删除流程。本版本没有自动清理历史。
- 从单密钥版本升级时，Center 启动会迁移原有的加密密钥到各租户的默认 OpenAI 连接，随后清空原字段。已有模板保留明确指定的模型，清空模板中的模型 ID 才会跟随连接的默认模型。回滚至旧版本需要恢复匹配的数据库备份。
- 切换服务前请确认原有上下文可发送至新地址。修改模板、群设定或绑定的 Skill 等会让关联群回到预览，复核后由平台管理员恢复实发。[保存设置的影响](settings.md#保存后会发生什么)
- 升级前暂停受影响的会话并备份 PostgreSQL、`CENTER_KEY`、节点配置和各群数据目录。为新镜像选择新的版本标签，先在测试环境验证。Center 的 `--replace` 仅替换带本项目 Center 标签的同名容器，失败时需手动回滚。修改 `RUNTIME_IMAGE` 后重启 Node，核对 thread 和预览，再恢复实发。
