# 测试与验收

所有自动测试都用合成群消息、临时凭据和本地模拟服务。Codex 的模型响应由测试脚本通过 SSE 返回，可稳定触发发言、沉默和提醒。验证的是实际接入、调度和状态，无法据此评价真实模型的决策质量。

## 1. 应用与原生 Codex

在普通用户下运行，需要 uv、Python 3.12 和 PATH 中的 Codex CLI。Linux x86_64 可先运行 `scripts/bootstrap-linux.sh`，再执行 `export PATH="$PWD/.local/bin:$PATH"`。测试使用自己的临时 CODEX_HOME 和 PostgreSQL，数据库不复用生产配置。

```bash
uv sync --frozen
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/python -m pytest -q
```

| 验收范围 | 测试场景 |
| --- | --- |
| WorkTool | 内外部群、@ 与非 @、未知群、私聊和回音过滤，原始文本、附件占位、重复回调和发送回执 |
| 租户与权限 | 跨租户隔离、轮换凭据、限制节点权限、每日模型请求并发计数 |
| 调度 | 单群同一时刻只领取一轮，租约过期、暂停、提醒、预览积压与全局关闭实发后再启动 |
| Codex | 启动真实 app-server，确认两个 Skill 进入输入、三个 MCP 工具可用，复用进程并在进程退出后恢复 thread |
| 部署 | 限制配置文件权限、拒绝覆盖、只绑定回环端口、拒绝非 Kiri 引擎、限制容器替换范围 |

公开仓库的 Verify 工作流仅供仓库所有者从 main 手动运行，使用自托管 runner。它还构建并校验两个镜像归档。该作业不访问引擎套接字，不执行下面的浏览器和主机容器测试。不要把有主机管理权限的环境交给外部 PR。

## 2. 浏览器验收

```bash
uv sync --frozen --group webtest
.venv/bin/python -m playwright install chromium
.venv/bin/python -m tests.browser
```

使用无头 Chromium，先以平台管理员创建租户、接入机器人、设置请求上限、注册节点、绑定并启用群。向测试回调 POST 一条含 HTML 的普通消息，检查展示转义和内部指令，执行暂停、复制模板等操作。再以 390 × 844 视口检查侧栏、详情面板和横向溢出，切换租户身份核对管理权限。需要生成截图时设置 `UI_CAPTURE` 为本机的非公开目录。

## 3. 独立 Kiri 引擎上的完整流程

只在**专用、无业务容器、与外部网络隔离**的 Kiri 测试环境执行。脚本要求空引擎，使用测试宿主上的 18877、18878 端口。请预先导入可信的 PostgreSQL 17 Alpine 镜像和本项目两个 `dev` 镜像，安装含 dev 依赖的环境。Kiri 测试本身需要能管理容器并把新建的群目录分配给 UID 10001。

```bash
export KIRI_SOCKET=/run/kiri/docker.sock
export KIRI_TEST_HOST=192.0.2.1
export KIRI_TEST_PG_IMAGE=localhost/postgres:17-alpine
export IMAGE_TAG=dev
export KIRI_TEST_ROOT="$(mktemp -d)/rooms"
.venv/bin/python -m tests.kiri_smoke
```

示例地址只作占位。替换成隔离环境中已绑定且从每个群网络可达的主机 IPv4，镜像名改成实际导入的标签。测试不会创建 VM。结束后确认测试容器已回收，清理专门创建的临时数据目录。

1. 使用默认入口启动 Center 和真实 PostgreSQL，验证回环端口上的健康检查、页面、前端脚本和管理员接口。
2. 测试进程把模型与 WorkTool 地址切到隔离环境中的本地模拟接口。投递两次同一条非 @ 消息，断言只产生一条 WorkTool 指令，并查到模拟成功回执。
3. 停用并重新启用会话，验证容器重建后保留 thread 和上下文。对方致谢时不再发言。
4. 第二个租户使用相同群名、备注和上游消息 ID。验证两个 thread、私有数据目录、网络和输入分别独立，并检查用户、只读根目录、能力和资源限制。
5. Codex 通过 MCP 设置 60 秒提醒。测试环境把空闲回收期缩短到 20 秒。没有新入站消息时，检查两个容器均被回收，只有到期群重新启动，沿用原 thread 并生成一次预览。

## 4. 接真实群前

仅在知情授权的测试群操作。上线前依次确认设备会推送非 @ 消息、机器人昵称与群备注完全匹配、预览能保持沉默、发信目标在设备上唯一、暂停和权限切换生效。明确允许实发后再验证一次申请、执行回执和微信侧实际收到的文本。确认实际效果需要 WorkTool 账号、在线企微设备和有效的模型凭据。
