# Docker 和 Kiri 跑 10 个群要多少内存

**已有 Docker 就直接用 Docker。** 从空机只选一个引擎，Kiri 在本次 10 群在线测试里合计少用约 138 MiB，约 12%。如果机器原有的 Docker 仍需服务其他应用，另起 Kiri 节省不了这笔常驻开销。两边相对各自空引擎新增的内存都在 950 MiB 左右。

## 短会话三轮对照

下表单位均为 MiB，按进程 PSS 计算，四舍五入到整数。合计包含专用引擎及辅助进程、Center、PostgreSQL 和群容器。群容器列只统计群内的工作进程、Codex 和 MCP。10 个群在同一时刻到达各个处理阶段。

| 阶段 | Docker 合计 | Kiri 合计 | Docker 群容器 | Kiri 群容器 |
| --- | ---: | ---: | ---: | ---: |
| 引擎已加载镜像，无容器 | 157 | 19 | 0 | 0 |
| 启动 Center 和数据库 | 276 | 118 | 0 | 0 |
| 10 群已启动，未收消息 | 571 | 371 | 261 | 262 |
| 10 群同时等待第一个模型响应 | 1,053 | 919 | 734 | 805 |
| MCP 查完历史，再次等待模型 | 1,096 | 960 | 770 | 835 |
| 每群输入 4,160 字符 | 1,115 | 980 | 784 | 849 |
| **各聊完 3 轮，保持在线** | **1,107** | **969** | **776** | **838** |
| **按需回收所有群容器** | **293** | **142** | **0** | **0** |

- 在线空闲时三轮合计范围为 Docker 1,104 至 1,136 MiB，Kiri 925 至 985 MiB。此时引擎及辅助进程约为 219 和 19 MiB。群进程摊到每群约 78 和 84 MiB，未观察到 Kiri 能降低 Codex 进程本身的开销。
- 用每轮在线空闲值减去本轮空引擎再取中位数，Docker 增加 949.94 MiB，Kiri 增加 949.42 MiB。若 Center 和数据库已启动，仅增加 10 个聊过天的群，分别约增加 828 和 851 MiB。这些差值是本次测量结果，不能按每群固定比例外推。
- 基准测试由测试程序直接调用调度逻辑。独立的 [Compose 节点](docker.md)在另一次端到端测试中测得约 31 MiB，需要单独计入预算。

## 同一个群连续聊 50 轮

在两种引擎上另做了一次较长的对照，每种引擎各开 10 个群。前三轮与上表相同，后续每群再发 47 条约 110 字符的合成消息。每群沿用原 thread。每个引擎共处理 500 条消息、510 次本地模拟模型请求。表中第 3、50 轮均在处理完成 22 秒后采样。第 10、25 轮在等待响应时采样。

| 同一组会话 | Docker 合计 | Kiri 合计 | Docker 群容器 | Kiri 群容器 |
| --- | ---: | ---: | ---: | ---: |
| 第 3 轮后 | 1,079 | 901 | 769 | 769 |
| 第 10 轮中 | 1,129 | 948 | 812 | 811 |
| 第 25 轮中 | 1,180 | 996 | 850 | 849 |
| 第 50 轮中 | 1,234 | 1,046 | 894 | 892 |
| 第 50 轮后 | 1,196 | 1,006 | 858 | 855 |
| 回收后 | 307 | 157 | 0 | 0 |

从第 3 轮到第 50 轮结束，Docker 的 10 个群进程合计增加约 90 MiB，Kiri 增加约 86 MiB。两者都需要为会话增长留余量。这里只做了一次 50 轮对照，不宜据此推算数月后的占用或认定内存泄漏。[50 轮数据 CSV](memory-long.csv)

## 10 个群怎么配

- 已有 Docker 的主机可用 [Docker Compose](docker.md)。先为本项目留 **2 至 3 GiB 可用内存**做小规模试运行，观察业务高峰、会话增长和回收后的实际占用。模型由外部接口推理。本机运行模型时，权重和推理缓存需要另算。
- 10 个群需要同时在线时，将节点容量设为 10 或更高。低频群可用按需模式，先试容量 3 至 5，`IDLE_SECONDS=120` 至 `300`，默认 600 秒。容量不足时，其他群已入库的消息要排队。回收群容器保留数据目录和 thread，下次消息或到期提醒会唤醒原会话。
- `MEMORY_MIB=640` 是每个群容器的默认硬上限，10 份相加是 6.25 GiB，创建时不会预占这些内存。若要容纳 10 个群同时接近上限，需要额外为系统、引擎、Center、PostgreSQL 和节点留空间。遇到高并发、长会话或额外工具，请根据实测峰值调整容量和限额。[Docker 资源限制](https://docs.docker.com/engine/containers/resource_constraints/)

## 如何复测

在专用测试环境中使用相同的应用镜像、PostgreSQL 17.12 Alpine、相同的输入和配置。测试机为 Debian 13 x86_64，使用 cgroup v2、Docker Engine 29.10.2 或 Kiri Lite 0.3.4。每轮创建新的数据库、群目录和 10 个独立的原生 Codex CLI 0.177.4 会话。两种引擎均使用真实容器，WorkTool 和模型 Responses 接口用本地模拟服务代替，不需要真实群、API Key 或模型额度。

每群先收一句普通消息，再调用一次 `room_history` 并提交结果，最后接收一条 4,160 字符的重复文本。共 30 条群消息、40 次模拟模型请求。并发采样时让全部 10 个会话一起等待响应。空闲采样在第三轮结束 22 秒后开始。最后切换为按需模式，测试中将空闲阈值临时缩短为 20 秒，确认 10 个容器都已回收，且 thread ID 全部保留。另有功能验收覆盖回收后重新启动和定时唤醒。

1. 先按[引擎验收步骤](testing.md#3-在独立-docker-或-kiri-引擎上验收)准备好专用空引擎、镜像、测试网络和环境变量。把守护进程及其辅助进程放入独立的 systemd 服务，采集进程应能读取同一宿主机的 `/proc` 和 cgroup。请勿使用业务引擎。
2. 把下方服务名改为该测试引擎的独立服务。每种引擎执行三轮，每轮使用新的数据目录，结束后清理测试目录。

```bash
TEST_SERVICE=room-test-engine.service
export ROOM_TEST_ENGINE_PID="$(systemctl show -p MainPID --value "$TEST_SERVICE")"
for trial in 1 2 3; do
  export ROOM_TEST_ROOT="$(mktemp -d)/rooms"
  ROOM_TEST_MEMORY=1 .venv/bin/python -m tests.engine_smoke || exit 1
done
```

要复测 50 轮，另用新的数据目录，将循环体中的运行命令改为 `ROOM_TEST_MEMORY=1 ROOM_TEST_LONG=1 .venv/bin/python -m tests.engine_smoke` 并运行一次。

[测量代码](../tests/engine_memory.py)读取 `smaps_rollup` 的 PSS，按共享比例分摊驻留内存。引擎统计为专用服务内除应用进程树以外的进程，包括它管理的辅助进程。每个阶段间隔 0.5 秒采样 5 次，每个指标取中位数，表格再取三轮的中位数，分项相加可能与总数略有差异。[Linux 进程内存定义](https://docs.kernel.org/filesystems/proc.html)

[三轮数据 CSV](memory.csv)中 `containers` 只统计群容器，`rooms` 和 `total` 分别是全部群进程和整体进程的 PSS。`rooms_cgroup_working` 单列每个群 cgroup 的 `memory.current - inactive_file` 之和，仅供对照。cgroup 的页缓存与共享页计账方式和 PSS 不同，不能把这两列相加。线上可用 `docker stats --no-stream` 查看当前容器用量。[cgroup v2 计账](https://docs.kernel.org/admin-guide/cgroup-v2.html) · [Docker stats](https://docs.docker.com/reference/cli/docker/container/stats/)

这是可复现的阶段测量，范围仅为上述进程。另需给操作系统、文件缓存和其他服务留空间。测试程序和模拟模型服务均未计入。样本不代表全天峰值，未覆盖超长上下文、复杂 Skill 或额外 MCP 子进程。
