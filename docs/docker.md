# 单机 Docker Compose 部署

一台已有 Docker 的 Linux x86_64 主机即可。后台和 PostgreSQL 先启动，在后台注册节点后，再启用 `node`。每个群由节点动态管理，不必给每个群单写一个 Compose 服务。使用外部数据库、多机部署或 Kiri 时，参考[独立节点部署](deployment.md)。

## 1. 加载镜像

需要本机 Docker Engine、Docker Compose 插件和系统 Python 3。建议 Docker 28 或更新版本。验证环境是 Debian 13、Docker Engine 29.10.2 和 Compose 5.8.1。使用标准 Linux Docker 引擎，默认 UID 映射。Docker Desktop、rootless 和用户命名空间映射未验证。

下面以安装目录 `/opt/codex-room-center` 为例。请使用有本机 Docker 管理权限的管理员账号，从可信来源取得项目和镜像。在交付包中已包含 `dist/`。从 Git 仓库开始时，先按[构建步骤](deployment.md#1-准备程序和镜像)生成两个 tar 文件。

```bash
cd /opt/codex-room-center
docker version
docker compose version
(cd dist && sha256sum -c SHA256SUMS)
docker load --input dist/room-center.tar
docker load --input dist/room-runtime.tar
```

默认标签是 `localhost/room-center:dev` 和 `localhost/room-runtime:dev`。两份应用镜像均从本地加载。数据库默认使用 `postgres:17-alpine`。离线主机需预先导入 PostgreSQL 镜像，使用其他本地标签时将 `ROOM_POSTGRES_IMAGE` 写进配置文件。

## 2. 初始化后台

先把示例地址换成真实 HTTPS 根地址，配置反向代理指向主机的 `127.0.0.1:8080`。需要节点和群容器均可解析并访问此域名。将管理接口限制到受信网络。按[路径访问表](deployment.md#2-启动-center)单独放行 WorkTool 回调、节点同步和群运行时。对 `/runtime/v1/responses` 关闭代理缓冲，设足够长的流式读取超时。

```bash
install -d -m 0700 /etc/room-center /var/lib/room-node
python3 -m scripts.new_config /etc/room-center/compose.env --compose --url https://rooms.example.org
docker compose --env-file /etc/room-center/compose.env -f deploy/compose.yaml up -d --wait
curl -fsS http://127.0.0.1:8080/healthz
```

生成器使用 Python 标准库，在权限为 0600 的文件中写入随机管理员密钥、数据库密码和加密密钥，拒绝覆盖已有文件。请妥善备份该文件，避免在公开终端或日志中打印配置。数据库只连内部网络，后台只将端口发布到回环地址。此时未启用调度节点。

## 3. 注册并启动节点

1. 在受信任的编辑器里查看 `compose.env` 中的 `ADMIN_TOKEN`，用它登录后台。
2. 打开「管理 → 计算节点」，注册节点，设置同时运行的群容器数量。容量可小于群总数，建议先用按需模式。[10 群内存对照](memory.md)
3. 把后台只显示一次的节点密钥写入 `compose.env` 的 `ROOM_NODE_TOKEN`。留空无法注册。配置文件中的 `ROOM_DATA` 必须是本机已创建、管理员独占的绝对路径，默认 `/var/lib/room-node`。节点和宿主机看到的路径必须一致。
4. 确认镜像和配置均可信，再开启 `node` 服务。

```bash
docker compose --env-file /etc/room-center/compose.env -f deploy/compose.yaml --profile node up -d --wait
docker compose --env-file /etc/room-center/compose.env -f deploy/compose.yaml --profile node ps
```

后台应在几秒后显示节点心跳。之后添加[模型、身份和 Skill](settings.md)，选择[扫码接入微信 iLink 私聊](ilink.md)或[绑定 WorkTool 测试群](deployment.md#4-先在测试群预览)。单用 iLink 时无需开放 WorkTool 回调。默认 `ENABLE_LIVE_SEND=0`。要实发时需在配置中修改总开关，重新执行带 `--profile node` 的启动命令，再由平台管理员逐个会话确认。预览也会消耗外部模型额度。

只有 Node 进程需要访问引擎。启用 `node` 会将本机 Docker socket 挂到该容器，视同授予主机管理员权限。该容器只接收节点凭据和运行参数。Center、PostgreSQL、各群容器均不挂载引擎 socket。不要向租户开放修改 Compose 文件、运行镜像或挂载路径的权限。[Docker 守护进程访问控制](https://docs.docker.com/engine/security/) · [Compose profiles](https://docs.docker.com/compose/how-tos/profiles/)

## 4. 运维

| 配置 | 用途 |
| --- | --- |
| `ROOM_CENTER_PORT` | 后台回环端口，默认 8080 |
| `ROOM_IMAGE_TAG` | 两个应用镜像的共同标签。升级时使用新标签，以便识别版本变化 |
| `DOCKER_SOCKET` | 可选的本机 socket 路径，默认 `/var/run/docker.sock`。请确保 Compose CLI 与 Node 操作同一个本地引擎 |
| `MEMORY_MIB` / `CPU_MILLIS` | 单群上限，默认 640 MiB 和 1000 毫核。不要把全部主机内存分配给群容器 |
| `IDLE_SECONDS` | 按需群空闲回收时间，默认 600 秒。消息较少可尝试 120 至 300 秒 |
| `MODEL_BASE_URLS` | 允许的完整模型服务地址，见[内网网关](settings.md#内网网关) |

群容器由 Node 创建，独立于 Compose 的服务清单。关停或升级前先在控制台暂停相关群并等待回收，备份 PostgreSQL、`compose.env` 和 `ROOM_DATA`。勿用 `down -v` 关停生产项目，删除数据卷会丢失数据库。不要与 systemd 版 Node 同时管理同一节点。自定义宿主机路径时仅使用专门的空目录，避免覆盖现有应用数据。
