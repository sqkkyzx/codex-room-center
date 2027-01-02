import {
  ActionIcon,
  Alert,
  Button,
  Drawer,
  Empty,
  Segmented,
  Table,
  Tag,
} from "@lobehub/ui";
import {
  Clock3,
  FileClock,
  MessageSquareDashed,
  NotebookPen,
  Pause,
  Play,
  RefreshCw,
  Settings2,
  X,
} from "lucide-react";
import { useEffect, useState } from "react";
import {
  errorText,
  effective,
  speedNames,
  effortNames,
  findName,
  connectionLabel,
  needsScan,
  fmt,
  time,
  translate,
  type Client,
  type Controls,
  type History,
  type Room,
} from "./domain";
import { RoomState } from "./pages";

function Messages({ history, direct }: { history: History; direct: boolean }) {
  const items = [
    ...history.messages.map((m) => ({ ...m, id: "in-" + m.seq, state: "" })),
    ...history.replies.map((m) => ({
      id: "out-" + m.id,
      received: m.created,
      sender: "Codex",
      kind: "outbound",
      body: m.body,
      state: m.state,
      mentioned: false,
      mention: m.mention,
      reply_to: m.reply_to,
    })),
  ]
    .reverse()
    .sort((a, b) => b.received - a.received);
  if (!items.length)
    return <Empty icon={MessageSquareDashed} title="暂无消息" />;
  return (
    <div className="messages">
      {items.map((item) => (
        <article key={item.id} className={"message " + item.kind}>
          <div className="message-heading">
            <strong className="truncate">{item.sender}</strong>
            {item.mentioned && (
              <Tag color="blue" size="small">
                @ 我
              </Tag>
            )}
            {"mention" in item && item.mention && (
              <Tag size="small" color="blue">
                @ {item.mention}
              </Tag>
            )}
            {"reply_to" in item && item.reply_to && !item.mention && (
              <small>
                接{" "}
                {history.messages.find((m) => m.seq === item.reply_to)
                  ?.sender || "较早消息"}
              </small>
            )}
            {item.state && (
              <Tag
                size="small"
                color={
                  item.state === "succeeded"
                    ? "success"
                    : ["unknown", "failed"].includes(item.state)
                      ? "error"
                      : "blue"
                }
              >
                {direct && item.state === "accepted"
                  ? "接口已受理"
                  : translate(item.state)}
              </Tag>
            )}
            {["note", "reminder"].includes(item.kind) && (
              <Tag size="small" color="warning">
                {item.kind === "reminder" ? "定时提醒" : "内部指令"}
              </Tag>
            )}
            <small>{time(item.received, true)}</small>
          </div>
          <div className="bubble">{item.body}</div>
        </article>
      ))}
    </div>
  );
}

function Runs({ history }: { history: History }) {
  if (!history.runs.length)
    return <Empty icon={FileClock} title="尚无执行记录" />;
  return (
    <Table
      rowKey="id"
      variant="borderless"
      pagination={false}
      dataSource={history.runs}
      mobileView="list"
      columns={[
        {
          key: "started",
          title: "开始时间",
          render: (_, r) => time(r.started, true),
          listSlot: "title",
        },
        {
          key: "state",
          title: "状态",
          render: (_, r) => (
            <Tag
              color={
                r.state === "completed"
                  ? "success"
                  : r.state === "running"
                    ? "blue"
                    : "warning"
              }
            >
              {translate(r.state)}
            </Tag>
          ),
          listSlot: "value",
        },
        {
          key: "tokens",
          title: "Token",
          render: (_, r) => fmt(r.tokens) + " tokens",
          listSlot: "meta",
        },
        {
          key: "duration",
          title: "耗时",
          render: (_, r) => (r.finished ? r.finished - r.started + " 秒" : "—"),
          listSlot: "meta",
        },
      ]}
    />
  );
}

type Props = Pick<Controls, "open" | "state"> & {
  api: Client;
  room: Room;
  revision: number;
  onRefresh: () => void;
  onClose: () => void;
};
export function RoomPanel({
  room: r,
  state,
  open,
  api,
  revision,
  onRefresh,
  onClose,
}: Props) {
  const [history, setHistory] = useState<History>();
  const [error, setError] = useState("");
  const [tab, setTab] = useState("messages");
  useEffect(() => {
    const controller = new AbortController();
    setError("");
    api<History>(
      "/api/rooms/" + r.id + "/history",
      "GET",
      undefined,
      controller.signal,
    )
      .then((h) => {
        if (!controller.signal.aborted) setHistory(h);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(errorText(e));
      });
    return () => controller.abort();
  }, [api, r.id, revision]);
  const live = state.live_allowed && r.live;
  const direct = r.room_type === 2;
  const channel = state.channels.find((c) => c.id === r.channel_id);
  const offline = direct && (!channel || needsScan(channel));
  const profile = state.profiles.find((p) => p.id === r.profile_id);
  const tuning = profile && effective(state, profile);
  return (
    <Drawer
      open
      title={<div className="truncate">{r.group_name}</div>}
      width="min(580px,100vw)"
      closable={false}
      placement="right"
      onClose={onClose}
      extra={
        <div className="toolbar">
          <ActionIcon
            icon={RefreshCw}
            title="刷新详情"
            aria-label="刷新详情"
            onClick={onRefresh}
          />
          <ActionIcon
            title="关闭"
            aria-label="关闭"
            icon={X}
            onClick={onClose}
          />
        </div>
      }
    >
      <section id="panel" className="room-panel">
        <div className="tags">
          <RoomState room={r} state={state} />
          <Tag color={live ? "warning" : "blue"}>
            {live ? "实际发送" : "仅预览"}
          </Tag>
          <Tag>
            {direct ? "微信私聊" : r.room_type === 1 ? "外部群" : "内部群"}
          </Tag>
        </div>
        <div className="toolbar-actions">
          {r.fault || !r.enabled ? (
            <Button
              variant="primary"
              icon={Play}
              disabled={offline}
              onClick={() => open({ kind: "enable", room: r })}
            >
              {r.fault ? "重试" : "启用会话"}
            </Button>
          ) : null}
          {r.enabled && (
            <Button
              icon={Pause}
              onClick={() => open({ kind: "disable", room: r })}
            >
              暂停会话
            </Button>
          )}
          <Button
            icon={Settings2}
            onClick={() => open({ kind: "config", room: r })}
          >
            配置
          </Button>
          <Button
            icon={NotebookPen}
            onClick={() => open({ kind: "note", room: r })}
          >
            追加指令
          </Button>
          {state.admin && (state.live_allowed || r.live) && (
            <Button
              disabled={offline && !r.live}
              onClick={() => open({ kind: "live", room: r })}
            >
              {r.live ? "切回预览" : "授权实发"}
            </Button>
          )}
        </div>
        {direct &&
          (offline ? (
            <Alert
              type="warning"
              title="微信连接不可用，请在「机器人接入」中重新扫码。"
            />
          ) : (
            <small>
              平台只允许回复本人最近 30
              分钟发来的有效私聊消息。接口受理不代表消息已送达，提醒和内部指令不能单独触发实发。
            </small>
          ))}
        {r.fault && <Alert type="error" title={translate(r.fault)} />}
        {r.wake_at && (
          <Alert
            type="info"
            icon={Clock3}
            title={"下次提醒 · " + time(r.wake_at, true)}
          />
        )}
        <dl className="details room-facts">
          <dt>所属租户</dt>
          <dd>{findName(state.tenants, r.tenant_id)}</dd>
          <dt>机器人</dt>
          <dd>
            {direct
              ? channel?.bot_name
              : findName(state.channels, r.channel_id)}
          </dd>
          {direct && channel && (
            <>
              <dt>微信 iLink</dt>
              <dd>{connectionLabel[channel.status]}</dd>
            </>
          )}
          <dt>发送目标</dt>
          <dd>{r.target}</dd>
          <dt>Agent 模板</dt>
          <dd>{findName(state.profiles, r.profile_id)}</dd>
          {state.admin && (
            <>
              <dt>计算节点</dt>
              <dd>{findName(state.nodes, r.node_id)}</dd>
            </>
          )}
          {tuning && (
            <>
              <dt>模型服务</dt>
              <dd>
                {tuning.name} · {tuning.model}
              </dd>
              <dt>速度与推理</dt>
              <dd>
                {speedNames[tuning.speed]} · {effortNames[tuning.effort]}
              </dd>
            </>
          )}
          {r.identity_text && (
            <>
              <dt>{direct ? "私聊设定" : "本群设定"}</dt>
              <dd>{r.identity_text}</dd>
            </>
          )}
          <dt>运行方式</dt>
          <dd>{r.mode === "always" ? "常驻" : "按需运行"}</dd>
          <dt>待处理</dt>
          <dd>{fmt(r.pending)} 条</dd>
          <dt>Thread ID</dt>
          <dd>
            {r.thread_id ? <code>{r.thread_id}</code> : "首次处理消息时创建"}
          </dd>
        </dl>
        <Segmented
          block
          value={tab}
          onChange={setTab}
          options={[
            { label: "最近消息", value: "messages" },
            { label: "执行记录", value: "runs" },
            ...(r.remember ? [{ label: "偏好", value: "preferences" }] : []),
          ]}
        />
        {error ? (
          <Alert type="error" title={error} />
        ) : !history ? (
          <p role="status">正在加载…</p>
        ) : tab === "preferences" && r.remember ? (
          <div className="fields">
            <small>
              {direct
                ? "摘录仅用于此私聊，保留 30 天。"
                : "只按当前群的昵称关联，同名成员可能混淆。摘录保留 30 天。"}
            </small>
            {history.preferences.length === 0 && <Empty title="暂无偏好" />}
            {history.preferences.map((m) => (
              <div className="spread" key={m.sender}>
                <div className="grow">
                  <strong className="truncate">{m.sender}</strong>
                  <p className="instructions">{m.note}</p>
                  <small>{time(m.changed)}</small>
                </div>
                <Button
                  size="small"
                  onClick={() =>
                    open({ kind: "forget", room: r, sender: m.sender })
                  }
                >
                  删除
                </Button>
              </div>
            ))}
          </div>
        ) : tab !== "runs" ? (
          <Messages history={history} direct={direct} />
        ) : (
          <Runs history={history} />
        )}
      </section>
    </Drawer>
  );
}
