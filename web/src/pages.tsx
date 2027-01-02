import {
  ActionIcon,
  Avatar,
  Badge,
  Button,
  Empty,
  Progress,
  SearchBar,
  Select,
  Table,
  Tag,
  type TableColumnType,
} from "@lobehub/ui";
import { MetricStrip, PageToolbar, Surface } from "@lobehub/ui/dashboard";
import {
  ArrowRight,
  Pencil,
  Sparkles,
  Star,
  Trash2,
  BookOpen,
  RefreshCw,
  Bot,
  Building,
  ChevronRight,
  Copy,
  Cpu,
  FileClock,
  Inbox,
  KeyRound,
  Link2Off,
  MessagesSquare,
  Plug,
  Plus,
  QrCode,
  RotateCw,
  Send,
  Server,
  SlidersHorizontal,
} from "lucide-react";
import { useState } from "react";
import {
  filterOptions,
  effective,
  speedNames,
  effortNames,
  selectedProvider,
  findName,
  connectionLabel,
  needsScan,
  fmt,
  since,
  status,
  time,
  titles,
  translate,
  type Compute,
  type Controls,
  type Page,
  type Resource,
  type Room,
  type Snapshot,
} from "./domain";
import { Trend } from "./Trend";

function Face({ name }: { name: string }) {
  const palette = ["jade", "indigo", "amber", "iris", "rose"];
  const color =
    palette[
      Array.from(name).reduce((sum, ch) => sum + (ch.codePointAt(0) ?? 0), 0) %
        palette.length
    ];
  return (
    <Avatar
      avatar={<strong>{Array.from(name)[0]}</strong>}
      size={34}
      className={"face " + color}
    />
  );
}
export function RoomState({ room, state }: { room: Room; state: Snapshot }) {
  const { label, tone } = status(room, state);
  return <Badge status={tone} text={label} />;
}
function NodeMeter({ node, now }: { node: Compute; now: number }) {
  const online = !!node.seen && now - node.seen < 35;
  return (
    <div className="meter">
      <div className="spread">
        <strong className="inline-name">
          <Server size={16} />
          <span className="truncate">{node.name}</span>
        </strong>
        <Badge
          status={!online ? "default" : node.error ? "error" : "success"}
          text={!online ? "离线" : node.error ? "异常" : "在线"}
        />
      </div>
      <div className="spread">
        <small>运行容器</small>
        <small>
          {node.online_count} / {node.capacity}
        </small>
      </div>
      <Progress
        percent={(100 * node.online_count) / node.capacity}
        showInfo={false}
        strokeColor="var(--inbound)"
        strokeWidth={6}
      />
    </div>
  );
}
function RoomList({
  state,
  showRoom,
  rooms,
}: {
  state: Snapshot;
  showRoom: Controls["showRoom"];
  rooms: Room[];
}) {
  if (!rooms.length)
    return (
      <Empty
        icon={MessagesSquare}
        title={state.rooms.length ? "没有匹配的会话" : "尚未绑定群会话"}
      />
    );
  const name = (room: Room) => (
    <div className="identity">
      <Face name={room.group_name} />
      <div className="grow">
        <strong className="truncate">{room.group_name}</strong>
        <small className="truncate">
          {room.room_type === 2
            ? "微信私聊 · iLink"
            : findName(state.channels, room.channel_id)}
        </small>
      </div>
    </div>
  );
  const details = (room: Room) => (
    <ActionIcon
      aria-label={"查看 " + room.group_name}
      icon={ChevronRight}
      size="small"
      onClick={(e) => {
        e.stopPropagation();
        showRoom(room);
      }}
    />
  );
  const columns: TableColumnType<Room>[] = [
    { title: "会话名称", key: "name", width: "25%", render: (_, r) => name(r) },
    {
      title: "租户",
      key: "tenant",
      responsive: ["lg"],
      ellipsis: true,
      render: (_, r) => findName(state.tenants, r.tenant_id),
    },
    {
      title: "Agent",
      key: "agent",
      responsive: ["xl"],
      ellipsis: true,
      render: (_, r) => findName(state.profiles, r.profile_id),
    },
    {
      title: "状态",
      key: "status",
      width: 108,
      render: (_, r) => <RoomState room={r} state={state} />,
    },
    {
      title: "发送",
      key: "live",
      width: 84,
      render: (_, r) =>
        r.live && state.live_allowed ? (
          <Tag color="warning">实发</Tag>
        ) : (
          <Tag>预览</Tag>
        ),
    },
    {
      title: "待处理",
      key: "pending",
      width: 80,
      responsive: ["md"],
      render: (_, r) => fmt(r.pending),
    },
    {
      title: "最近消息",
      key: "last",
      width: 134,
      render: (_, r) => (
        <span className="muted">{since(r.last_event, state.server_time)}</span>
      ),
    },
    { title: "", key: "open", width: 48, render: (_, r) => details(r) },
  ];
  return (
    <Table<Room>
      rowKey="id"
      columns={columns}
      dataSource={rooms}
      variant="borderless"
      className="roomtable"
      pagination={false}
      tableLayout="fixed"
      mobileView="list"
      onRow={(r) => ({ onClick: () => showRoom(r) })}
      renderListItem={(r) => (
        <div className="mobile-room">
          {name(r)}
          <RoomState room={r} state={state} />
          {details(r)}
        </div>
      )}
    />
  );
}

export function Dashboard({ state, navigate, open, showRoom }: Controls) {
  const sum = (k: "pending" | "received" | "tokens" | "replied") =>
    state.rooms.reduce((s, r) => s + r[k], 0);
  const online = state.rooms.filter(
    (r) => status(r, state).key === "active",
  ).length;
  const quick: Resource | undefined = !state.tenants.length
    ? "tenants"
    : !state.channels.length
      ? "channels"
      : !state.nodes.length && state.admin
        ? "nodes"
        : !state.rooms.length
          ? "rooms"
          : undefined;
  const primaryCTA = quick === "tenants" || quick === "nodes";
  return (
    <>
      {quick && (
        <Surface className="connect-card" padded>
          <div className="spread">
            <div className="identity">
              <span className="start-icon">
                <Plug size={20} />
              </span>
              <div className="grow">
                <strong>接入第一个会话</strong>
                <p>
                  {quick === "tenants"
                    ? "先创建租户，再接入群聊或微信私聊。"
                    : quick === "channels"
                      ? "选择 WorkTool 接收群消息，或用本人微信扫码接入私聊。"
                      : quick === "nodes"
                        ? "注册 Docker 或 Kiri 节点，为会话分配运行环境。"
                        : "绑定群，确认收到消息后再启用预览。"}
                </p>
              </div>
            </div>
            {primaryCTA && (
              <Button
                icon={Plus}
                variant="primary"
                onClick={() => open({ kind: quick })}
              >
                {titles[quick]}
              </Button>
            )}
          </div>
        </Surface>
      )}
      <MetricStrip
        className="metrics"
        variant="split"
        items={[
          {
            label: "会话总数",
            mark: MessagesSquare,
            value: fmt(state.rooms.length),
            hint: online + " 在线 · " + fmt(sum("pending")) + " 待处理",
            onClick: () => navigate("rooms"),
          },
          {
            label: "收到消息",
            mark: Inbox,
            value: fmt(sum("received")),
            hint: "过去 24 小时",
          },
          {
            label: "Agent 回复",
            mark: Send,
            value: fmt(sum("replied")),
            hint: "含预览和已受理",
          },
          {
            label: "Token 用量",
            mark: Cpu,
            value: fmt(sum("tokens")),
            hint: "过去 24 小时",
          },
        ]}
      />
      <div className="split">
        <Trend state={state} />
        <Surface
          className="resources"
          title={state.admin ? "节点负载" : "机器人接入"}
          extra={
            <Button
              size="small"
              variant="ghost"
              onClick={() => navigate(state.admin ? "nodes" : "channels")}
            >
              {state.admin ? "管理节点" : "查看机器人"}
              <ArrowRight size={14} />
            </Button>
          }
        >
          <div className="meters">
            {state.admin ? (
              state.nodes.length ? (
                state.nodes.map((n) => (
                  <NodeMeter key={n.id} node={n} now={state.server_time} />
                ))
              ) : (
                <Empty icon={Server} title="暂无计算节点" />
              )
            ) : state.channels.length ? (
              state.channels.map((c) => (
                <div className="identity" key={c.id}>
                  <Face name={c.name} />
                  <div className="grow">
                    <strong className="truncate">{c.name}</strong>
                    <small>
                      最近收件 · {since(c.last_event, state.server_time)}
                    </small>
                  </div>
                </div>
              ))
            ) : (
              <Empty icon={Bot} title="暂无机器人" />
            )}
          </div>
        </Surface>
      </div>
      <Surface
        title="近期会话"
        extra={
          <Button
            size="small"
            variant="ghost"
            onClick={() => navigate("rooms")}
          >
            全部会话
            <ArrowRight size={14} />
          </Button>
        }
      >
        <RoomList
          rooms={state.rooms.slice(0, 6)}
          state={state}
          showRoom={showRoom}
        />
      </Surface>
    </>
  );
}

export function Directory({
  page,
  navigate,
  state,
  showRoom,
  open,
}: Controls & { page: Exclude<Page, "home"> }) {
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("all");
  if (page === "rooms") {
    const matches = state.rooms.filter(
      (r) =>
        (filter === "all" || status(r, state).key === filter) &&
        [
          r.group_name,
          r.remark,
          r.room_type === 2 ? "微信私聊 iLink" : "WorkTool",
          findName(state.channels, r.channel_id),
          findName(state.tenants, r.tenant_id),
        ]
          .join(" ")
          .toLowerCase()
          .includes(query.trim().toLowerCase()),
    );
    return (
      <>
        <PageToolbar>
          <div className="room-filter">
            <SearchBar
              aria-label="搜索会话"
              placeholder={
                state.channels.some((c) => c.kind === "ilink")
                  ? "搜索会话、备注或机器人"
                  : "搜索群名、备注或机器人"
              }
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              allowClear
            />
            <Select
              aria-label="筛选会话状态"
              value={filter}
              options={Object.entries(filterOptions).map(([value, label]) => ({
                value,
                label,
              }))}
              onChange={(next) => {
                if (typeof next === "string") setFilter(next);
              }}
            />
          </div>
        </PageToolbar>
        <Surface title={"全部会话 · " + matches.length}>
          <RoomList state={state} showRoom={showRoom} rooms={matches} />
        </Surface>
      </>
    );
  }
  if (page === "audit")
    return (
      <Surface>
        {!state.audit.length ? (
          <Empty icon={FileClock} title="暂无操作" />
        ) : (
          <Table
            rowKey="auditKey"
            pagination={false}
            mobileView="list"
            variant="borderless"
            dataSource={state.audit.map((r, i) => ({ ...r, auditKey: i }))}
            columns={[
              {
                title: "操作时间",
                key: "created",
                render: (_, r) => time(r.created, true),
                listSlot: "meta",
              },
              {
                title: "租户",
                key: "tenant",
                render: (_, r) =>
                  r.tenant_id ? findName(state.tenants, r.tenant_id) : "平台",
                listSlot: "meta",
              },
              {
                title: "操作者",
                key: "actor",
                render: (_, r) => translate(r.actor),
                listSlot: "meta",
              },
              {
                title: "操作",
                key: "action",
                render: (_, r) => <strong>{translate(r.action)}</strong>,
                listSlot: "title",
              },
              {
                title: "资源编号",
                key: "id",
                render: (_, r) => <code>{r.subject.slice(-12)}</code>,
                listSlot: false,
              },
            ]}
          />
        )}
      </Surface>
    );
  const who = (name: string, meta: string) => (
    <div className="identity">
      <Face name={name} />
      <div className="grow">
        <strong className="truncate">{name}</strong>
        <small className="truncate">{meta}</small>
      </div>
    </div>
  );
  if (page === "system") {
    const cfg = state.system_model;
    return (
      <div className="system-grid">
        <Surface title="AI 代填" padded>
          {cfg ? (
            <div className="fields">
              <div className="spread">
                {who(cfg.name, cfg.model)}
                <Tag color={cfg.enabled ? "success" : "default"}>
                  {cfg.enabled ? "已启用" : "已停用"}
                </Tag>
              </div>
              <code className="endpoint-label">{cfg.base_url}</code>
              <dl className="details">
                <dt>API Key</dt>
                <dd>已配置</dd>
                <dt>服务速度</dt>
                <dd>{speedNames[cfg.speed]}</dd>
                <dt>推理强度</dt>
                <dd>{effortNames[cfg.effort]}</dd>
                <dt>使用范围</dt>
                <dd>
                  {cfg.tenant_access ? "平台和租户管理员" : "仅平台管理员"}
                </dd>
                <dt>今日请求 · UTC</dt>
                <dd>
                  {fmt(cfg.requests)} /{" "}
                  {cfg.request_limit ? fmt(cfg.request_limit) : "不限"}
                </dd>
              </dl>
              <div className="actions">
                <Button
                  size="small"
                  icon={Trash2}
                  variant="ghost"
                  onClick={() => open({ kind: "removeSystem" })}
                >
                  移除系统模型
                </Button>
              </div>
            </div>
          ) : (
            <Empty
              icon={Sparkles}
              title="尚未配置系统模型"
              description="添加一套支持 Responses 的连接，即可用关键词生成角色设定。"
            />
          )}
        </Surface>
        <Surface title="写几个词，生成身份设定" padded>
          <div className="fields">
            <p>在「身份设定」或「行为说明」里直接写几个关键词。</p>
            <p className="settings-meta">
              阿禾，喜欢摄影和老电影，偶尔接梗，话少
            </p>
            <p>
              点「AI
              代填」同时完善两栏，或只优化其中一栏。生成结果可以撤销，保存后才会生效。
            </p>
            <small>
              只发送正在编辑的两栏文字或会话补充设定，不读取聊天记录。每次点击可能产生模型费用。
            </small>
            {!state.model_listing && (
              <small>
                当前为离线预览。使用 --allow-system-model
                启动临时预览后才可调用。
              </small>
            )}
            <Button icon={ArrowRight} onClick={() => navigate("profiles")}>
              前往 Agent 模板
            </Button>
          </div>
        </Surface>
      </div>
    );
  }
  if (!state[page].length)
    return (
      <Surface>
        <Empty
          icon={page === "nodes" ? Server : page === "tenants" ? Building : Bot}
          title={
            page === "providers"
              ? "添加第一套模型服务"
              : page === "skills"
                ? "安装第一个 Skill"
                : "暂无记录"
          }
          description={
            page === "skills"
              ? "可直接粘贴 SKILL.md，或上传含参考资料的 ZIP。"
              : page === "providers"
                ? "准备好 API Key 和 Base URL，即可设置模型、Fast 与推理强度。"
                : undefined
          }
        />
      </Surface>
    );
  const buttons = (
    label: string,
    id: string,
    resource: "tenants" | "channels" | "nodes",
    name: string,
  ) => (
    <Button
      variant="ghost"
      size="small"
      icon={RotateCw}
      onClick={() => open({ kind: "rotate", resource, target: { id, name } })}
    >
      {label}
    </Button>
  );
  return (
    <div className="cards">
      {page === "tenants" &&
        state.tenants.map((t) => (
          <Surface className="entity" key={t.id} padded>
            <div className="spread">
              {who(t.name, "创建于 " + time(t.created))}
              <Tag color={t.model_ready ? "success" : "warning"}>
                {t.model_ready ? "已配置模型" : "待配置模型"}
              </Tag>
            </div>
            <p>
              {state.channels.filter((c) => c.tenant_id === t.id).length}{" "}
              台机器人 ·{" "}
              {state.rooms.filter((r) => r.tenant_id === t.id).length} 个会话
            </p>
            <div className="spread">
              <span>
                今日模型请求 <small>UTC</small>
              </span>
              <strong>
                {fmt(t.requests)} /{" "}
                {t.request_limit ? fmt(t.request_limit) : "不限"}
              </strong>
            </div>
            {t.request_limit > 0 && (
              <Progress
                percent={Math.min(100, (t.requests * 100) / t.request_limit)}
                status={t.requests >= t.request_limit ? "exception" : "normal"}
                showInfo={false}
              />
            )}
            <div className="actions">
              <Button
                variant="ghost"
                size="small"
                icon={KeyRound}
                onClick={() =>
                  open({
                    kind: "providers",
                    tenantId: t.id,
                    source: state.providers.find(
                      (p) => p.tenant_id === t.id && p.is_default,
                    ),
                  })
                }
              >
                模型配置
              </Button>
              {state.admin && (
                <>
                  <Button
                    variant="ghost"
                    size="small"
                    icon={SlidersHorizontal}
                    onClick={() => open({ kind: "quota", tenant: t })}
                  >
                    请求上限
                  </Button>
                  {buttons("轮换访问密钥", t.id, "tenants", t.name)}
                </>
              )}
            </div>
          </Surface>
        ))}
      {page === "nodes" &&
        state.nodes.map((n) => (
          <Surface className="entity" padded key={n.id}>
            <NodeMeter node={n} now={state.server_time} />
            <p>最近心跳 · {since(n.seen, state.server_time)}</p>
            <div className="actions">
              {buttons("轮换节点密钥", n.id, "nodes", n.name)}
            </div>
          </Surface>
        ))}
      {page === "channels" &&
        state.channels.map((c) => {
          const room =
            c.kind === "ilink" &&
            state.rooms.find(
              (r) => r.id === c.room_id && r.channel_id === c.id,
            );
          return c.kind === "ilink" ? (
            <Surface className="entity" padded key={c.id}>
              <div className="spread">
                {who(c.name, findName(state.tenants, c.tenant_id))}
                <Tag color="success">微信 iLink</Tag>
              </div>
              <dl className="details">
                <dt>私聊机器人</dt>
                <dd>{c.bot_name}</dd>
                <dt>连接状态</dt>
                <dd>
                  <Badge
                    status={
                      c.status === "online"
                        ? "success"
                        : needsScan(c)
                          ? "warning"
                          : "processing"
                    }
                    text={connectionLabel[c.status]}
                  />
                </dd>
                <dt>最近同步</dt>
                <dd>{since(c.last_sync, state.server_time)}</dd>
                <dt>最近收件</dt>
                <dd>{since(c.last_event, state.server_time)}</dd>
              </dl>
              {(c.error || needsScan(c)) && (
                <p className="subject">
                  {c.error || "使用原微信重新扫码即可恢复连接。"}
                </p>
              )}
              <div className="actions">
                {room && (
                  <Button
                    icon={MessagesSquare}
                    variant="ghost"
                    size="small"
                    onClick={() => showRoom(room)}
                  >
                    查看私聊
                  </Button>
                )}
                {needsScan(c) ? (
                  <Button
                    icon={QrCode}
                    variant="ghost"
                    size="small"
                    disabled={!state.ilink_allowed}
                    onClick={() => open({ kind: "reconnect", channel: c })}
                  >
                    重新扫码
                  </Button>
                ) : (
                  <Button
                    icon={Link2Off}
                    variant="ghost"
                    size="small"
                    disabled={!state.ilink_allowed}
                    onClick={() => open({ kind: "disconnect", channel: c })}
                  >
                    断开连接
                  </Button>
                )}
              </div>
            </Surface>
          ) : (
            <Surface className="entity" padded key={c.id}>
              <div className="spread">
                {who(c.name, findName(state.tenants, c.tenant_id))}
                <Tag>WorkTool</Tag>
              </div>
              <dl className="details">
                <dt>机器人昵称</dt>
                <dd>{c.bot_name}</dd>
                <dt>消息范围</dt>
                <dd>已绑定的内部群和外部群</dd>
                <dt>绑定会话</dt>
                <dd>
                  {state.rooms.filter((r) => r.channel_id === c.id).length} 个
                </dd>
                <dt>最近收件</dt>
                <dd>{since(c.last_event, state.server_time)}</dd>
              </dl>
              <div className="actions">
                <Button
                  icon={Plus}
                  variant="ghost"
                  size="small"
                  onClick={() => open({ kind: "rooms", channel: c })}
                >
                  绑定会话
                </Button>
                {buttons("重置回调地址", c.id, "channels", c.name)}
              </div>
            </Surface>
          );
        })}
      {page === "providers" &&
        state.providers.map((p) => {
          const count = state.profiles.filter(
            (v) => selectedProvider(state, v)?.id === p.id,
          ).length;
          return (
            <Surface
              className={
                "entity provider" + (p.is_default ? " current-provider" : "")
              }
              key={p.id}
              padded
            >
              <div className="spread">
                {who(p.name, findName(state.tenants, p.tenant_id))}
                {p.is_default ? (
                  <Tag color="success">租户默认</Tag>
                ) : (
                  <Button
                    size="small"
                    icon={Star}
                    onClick={() => open({ kind: "activate", source: p })}
                  >
                    设为默认
                  </Button>
                )}
              </div>
              <code className="endpoint-label">{p.base_url}</code>
              <dl className="details">
                <dt>模型</dt>
                <dd>{p.model}</dd>
                <dt>服务速度</dt>
                <dd>
                  <Tag color={p.speed === "fast" ? "blue" : "default"}>
                    {speedNames[p.speed]}
                  </Tag>
                </dd>
                <dt>推理强度</dt>
                <dd>{effortNames[p.effort]}</dd>
                <dt>API Key</dt>
                <dd>
                  <Badge
                    status={p.ready ? "success" : "warning"}
                    text={p.ready ? "已配置" : "待配置"}
                  />
                </dd>
                <dt>使用中</dt>
                <dd>{count} 个模板</dd>
              </dl>
              <div className="actions">
                <Button
                  size="small"
                  variant="ghost"
                  icon={Pencil}
                  onClick={() => open({ kind: "providers", source: p })}
                >
                  编辑
                </Button>
                <Button
                  size="small"
                  variant="ghost"
                  icon={Copy}
                  onClick={() =>
                    open({ kind: "providers", source: p, copy: true })
                  }
                >
                  复制
                </Button>
                {!p.is_default && (
                  <Button
                    size="small"
                    variant="ghost"
                    icon={Trash2}
                    disabled={!!count}
                    onClick={() => open({ kind: "removeProvider", source: p })}
                  >
                    删除
                  </Button>
                )}
              </div>
            </Surface>
          );
        })}
      {page === "skills" &&
        state.skills.map((s) => {
          const used = state.profiles.filter((p) => p.skill_ids.includes(s.id));
          return (
            <Surface className="entity" key={s.id} padded>
              {who(s.name, findName(state.tenants, s.tenant_id))}
              <p className="instructions">{s.description}</p>
              <div className="tags">
                <Tag>{s.documents.length} 份资料</Tag>
                <Tag color={used.length ? "blue" : "default"}>
                  {used.length} 个模板
                </Tag>
              </div>
              {used.length > 0 && (
                <small className="truncate">
                  已绑定 · {used.map((p) => p.name).join("、")}
                </small>
              )}
              <div className="actions">
                <Button
                  icon={BookOpen}
                  size="small"
                  variant="ghost"
                  onClick={() =>
                    open({ kind: "skills", source: s, inspect: true })
                  }
                >
                  查看
                </Button>
                <Button
                  icon={RefreshCw}
                  size="small"
                  variant="ghost"
                  onClick={() => open({ kind: "skills", source: s })}
                >
                  更新
                </Button>
                <Button
                  icon={Trash2}
                  size="small"
                  variant="ghost"
                  disabled={!!used.length}
                  onClick={() => open({ kind: "removeSkill", source: s })}
                >
                  卸载
                </Button>
              </div>
            </Surface>
          );
        })}
      {page === "profiles" &&
        state.profiles.map((p) => {
          const tuning = effective(state, p);
          const count = state.rooms.filter((r) => r.profile_id === p.id).length;
          return (
            <Surface className="entity" padded key={p.id}>
              <div className="spread">
                {who(p.name, findName(state.tenants, p.tenant_id))}
                <Tag>{count} 个会话</Tag>
              </div>
              {p.identity_text && (
                <p className="instructions">{p.identity_text}</p>
              )}
              <p className="instructions habits">{p.instructions}</p>
              <dl className="details">
                <dt>模型服务</dt>
                <dd>
                  {tuning.name}
                  {!p.provider_id && " · 跟随默认"}
                </dd>
                <dt>模型</dt>
                <dd>{tuning.model}</dd>
                <dt>速度与推理</dt>
                <dd>
                  {speedNames[tuning.speed]} · {effortNames[tuning.effort]}
                </dd>
              </dl>
              <div className="tags">
                <Tag>room-chat</Tag>
                {p.skill && <Tag>room-guide</Tag>}
                {p.skill_ids.map((id) => (
                  <Tag color="blue" key={id}>
                    {findName(state.skills, id)}
                  </Tag>
                ))}
              </div>
              <div className="actions">
                <Button
                  icon={Pencil}
                  variant="ghost"
                  size="small"
                  onClick={() =>
                    open({ kind: "profiles", source: p, edit: true })
                  }
                >
                  编辑模板
                </Button>
                <Button
                  icon={Copy}
                  variant="ghost"
                  size="small"
                  onClick={() => open({ kind: "profiles", source: p })}
                >
                  复制为新模板
                </Button>
              </div>
            </Surface>
          );
        })}
    </div>
  );
}
