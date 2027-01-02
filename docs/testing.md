# 测试与验收

所有自动测试都用合成群消息和私信、临时凭据和本地模拟服务。Codex 的模型响应由测试脚本通过 SSE 返回，可稳定触发发言、沉默和提醒。验证的是实际接入、调度和状态，无法据此评价真实模型的决策质量。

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
| 微信 iLink | 本人扫码、验证数字、过期、异地连接地址、重绑与断开，长轮询去重、私信归属、预览和实发边界、超时不重发、不同租户并发发送 |
| 更新与恢复 | 从原有群聊表结构升级、重启后续收、断开和关停竞态、已提交回复的旧轮次重领时单独处理后续消息 |
| 租户与权限 | 跨租户隔离、轮换凭据、限制节点权限、每日模型请求并发计数 |
| 调度 | 单群同一时刻只领取一轮，租约过期、暂停、提醒、预览积压与全局关闭实发后再启动 |
| Codex | 启动真实 app-server，验证 Skill 输入、MCP 工具、进程复用、恢复 thread 及更改设定后沿用历史 |
| 身份和技能 | 选择较早的接话对象、@ 和文字摘引、成员偏好的保存与清除、文本和 ZIP 安装、按模板绑定资料 |
| 模型服务 | 单密钥迁移、切换默认和指定连接、获取模型、服务地址校验、Fast 与推理参数、密钥不回传 |
| AI 代填 | 平台与租户权限、系统模型独立计量、限额并发、关键词和单栏优化、JSON 和 SSE、拒绝无效回复、离线预览 |
| 部署 | 限制配置文件权限、拒绝覆盖、只绑定回环端口、验证 Docker 版本协商、拒绝未选择的引擎、限制容器替换范围 |

公开仓库的 Verify 工作流仅供仓库所有者从 main 手动运行，使用自托管 runner。它还会校验 Lobe UI 控制台的 TypeScript 类型、Prettier 格式，构建并验证两个镜像归档。该作业不访问引擎套接字，不执行下面的浏览器和主机容器测试。不要把有主机管理权限的环境交给外部 PR。

## 2. 浏览器验收

需要 Node.js 22+ 和 npm。首次运行会执行 `npm ci --ignore-scripts` 构建前端，也可用 `python -m scripts.frontend` 强制重新安装和构建。npm 可能提示 Lobe UI 间接引入的 `@emoji-mart/react` 声明仅支持 React 16.8 至 18。该控制台未使用表情选择器。

```bash
uv sync --frozen --group webtest
.venv/bin/python -m playwright install chromium
.venv/bin/python -m tests.browser
.venv/bin/python -m tests.browser_ilink
```

第二条浏览器测试使用本地模拟的微信接口，访问实际的 Center、PostgreSQL 和控制台。覆盖二维码过期和取消、数字验证、私聊 AI 代填与撤销、授权实发、接口受理、断开、同账号重绑、跨账号拒绝和手机尺寸。示例二维码没有登录能力。原生 Codex 私聊测试见 [test_ilink_codex.py](../tests/test_ilink_codex.py)，同样不向微信或付费模型发请求。真实手机接收需按[私聊验收步骤](ilink.md#先预览再实发)单独确认。

无头 Chromium 以 1440 × 1000、390 × 844 和 360 × 820 视口运行。验收包含登录、侧栏折叠、深浅色与跟随系统、租户筛选、机器人接入、请求上限、节点注册、群搜索筛选、绑定与暂停、回调文本转义、内部指令、模板和操作记录。移动端检查两列指标卡、抽屉、弹窗、菜单和横向溢出。实发确认在禁用发信任务的测试服务上运行，同时覆盖目标不匹配与切回预览。

浏览器还会在创建租户前配置系统模型，验证关键词代填两栏、撤销、只优化行为、等待生成时修改输入、不保存退出及群补充设定。模型列表和代填响应均由本地服务提供。随后检查模型切换、Skill 预览和安装、模板绑定与按群设置。

测试会检查控制台错误、跨源资源请求和密钥持久化。需要生成截图时设置 `UI_CAPTURE` 为本机的非公开目录，公开前逐张审阅。升级 Lobe UI 或 Base UI 后若固定的焦点环或滚动条样式发生变化，需核对源码并更新 `roomcenter/server.py` 中对应的 CSP 摘要。

## 3. 在独立 Docker 或 Kiri 引擎上验收

只在**专用、无业务容器、与外部网络隔离**的测试引擎执行。脚本要求空引擎，使用测试宿主上的 18877、18878 端口。请预先导入可信的 PostgreSQL 17 Alpine 镜像和本项目两个 `dev` 镜像，安装含 dev 依赖的环境。测试本身需要能管理容器并把新建的群目录分配给 UID 10001。

```bash
export ROOM_ENGINE=docker
export DOCKER_SOCKET=/path/to/disposable/docker.sock
export ROOM_TEST_HOST=192.0.2.1
export ROOM_TEST_PG_IMAGE=localhost/postgres:17-alpine
export IMAGE_TAG=dev
export ROOM_TEST_ROOT="$(mktemp -d)/rooms"
.venv/bin/python -m tests.engine_smoke
```

Kiri 使用 `ROOM_ENGINE=kiri` 和 `KIRI_SOCKET`，原有 `tests.kiri_smoke` 入口也可继续使用。示例地址只作占位。替换成隔离环境中已绑定且从每个群网络可达的主机 IPv4，镜像名改成实际导入的标签。测试不会创建 VM。结束后确认测试容器已回收，清理专门创建的临时数据目录。

1. 使用默认入口启动 Center 和真实 PostgreSQL，验证回环端口上的健康检查、页面、Lobe UI 脚本与样式的 gzip 传输、依赖声明和管理员接口。
2. 测试进程把模型与 WorkTool 地址切到隔离环境中的本地模拟接口。先用独立的系统模型代填两栏，确认没有调用群聊连接和 WorkTool。再投递两次同一条非 @ 消息，断言只产生一条指向发言人的 WorkTool 指令，并查到模拟成功回执。
3. 停用会话，变更身份、Skill、模型服务、Fast 和推理强度后重新启用。验证容器重建后保留 thread 和上下文，新配置随请求生效。对方致谢时不再发言。
4. 第二个租户使用相同群名、备注和上游消息 ID。验证两个 thread、私有数据目录、网络和输入分别独立，并检查用户、只读根目录、能力和资源限制。
5. Codex 通过 MCP 设置 60 秒提醒。测试环境把空闲回收期缩短到 20 秒。没有新入站消息时，检查两个容器均被回收，只有到期群重新启动，沿用原 thread 并生成一次预览。

## 4. 验证 Compose 和测量内存

使用上述专用环境。每次重新设置 `ROOM_TEST_ROOT` 为新的未创建路径，确保目录在引擎与测试进程的挂载命名空间中指向同一处。

- `.venv/bin/python -m tests.compose_smoke` 在空的 Docker 测试引擎上生成临时配置并启动 Compose。校验初次启动、注册节点、容器权限、真实 Codex 处理和回收。测试使用 18877、18881 和 18882 端口，通过临时覆盖文件连接私有 HTTP 测试服务，结束时删除本次测试项目及其数据卷。
- `ROOM_TEST_MEMORY=1` 时，`tests.engine_smoke` 改为运行 [10 群内存对照](memory.md)。需用 Linux cgroup v2、独立的 systemd 服务和 `ROOM_TEST_ENGINE_PID`。测试进程需能读取该服务内进程的内存统计。
- 清理前先确认旧的测试容器和网络已退出。不要在业务引擎上运行上述脚本。

## 5. 接真实群前

仅在知情授权的测试群操作。上线前依次确认设备会推送非 @ 消息、机器人昵称与群备注完全匹配、预览能保持沉默、发信目标在设备上唯一、暂停和权限切换生效。明确允许实发后再验证一次申请、执行回执和微信侧实际收到的文本。确认实际效果需要 WorkTool 账号、在线企微设备和有效的模型凭据。
