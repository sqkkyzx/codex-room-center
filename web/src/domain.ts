export type Page =
  "home" | "rooms" | "channels" | "profiles" | "tenants" | "nodes" | "audit";
export type Resource = Exclude<Page, "home" | "audit">;
export type Named = { id: string; name: string };
export type Tenant = Named & {
  model_ready: boolean;
  created: number;
  request_limit: number;
  requests: number;
};
export type Channel = Named & {
  tenant_id: string;
  bot_name: string;
  last_event: number;
};
export type Profile = Named & {
  tenant_id: string;
  model: string;
  instructions: string;
  skill: string;
};
export type Compute = Named & {
  capacity: number;
  online_count: number;
  seen: number;
  error: string;
};
export type Room = {
  id: string;
  group_name: string;
  remark: string;
  target: string;
  room_type: number;
  tenant_id: string;
  channel_id: string;
  profile_id: string;
  node_id: string | null;
  mode: "always" | "adaptive";
  enabled: boolean;
  live: boolean;
  thread_id: string | null;
  active_run: string | null;
  last_event: number;
  fault: string;
  wake_at: number | null;
  agent_seen: number;
  node_state: string;
  pending: number;
  received: number;
  replied: number;
  tokens: number;
};
export type Snapshot = {
  admin: boolean;
  live_allowed: boolean;
  server_time: number;
  tenants: Tenant[];
  channels: Channel[];
  profiles: Profile[];
  nodes: Compute[];
  rooms: Room[];
  audit: {
    tenant_id: string | null;
    actor: string;
    action: string;
    subject: string;
    created: number;
  }[];
  activity: { bucket: number; inbound: number; outbound: number }[];
};
export type History = {
  messages: {
    seq: number;
    kind: string;
    sender: string;
    body: string;
    mentioned: boolean;
    received: number;
  }[];
  replies: {
    id: string;
    body: string;
    anchor: number;
    state: string;
    created: number;
  }[];
  runs: {
    id: string;
    state: string;
    started: number;
    finished: number | null;
    tokens: number;
  }[];
};
export type DialogAction =
  | { kind: "tenants" | "nodes" | "channels" }
  | { kind: "rooms"; channel?: Channel }
  | { kind: "profiles"; source?: Profile }
  | { kind: "quota" | "model"; tenant: Tenant }
  | {
      kind: "rotate";
      resource: "tenants" | "channels" | "nodes";
      target: Named;
    }
  | { kind: "note" | "config" | "live" | "enable" | "disable"; room: Room };

export type Result = { id: string; token?: string; callback?: string };
export type Client = <T>(
  path: string,
  method?: "GET" | "POST" | "PATCH",
  body?: object,
  signal?: AbortSignal,
) => Promise<T>;
export type Controls = {
  state: Snapshot;
  open: (request: DialogAction) => void;
  navigate: (page: Page) => void;
  showRoom: (room: Room) => void;
};
export const titles: Record<Resource, string> = {
  tenants: "新建租户",
  nodes: "注册节点",
  rooms: "绑定会话",
  channels: "接入机器人",
  profiles: "新建模板",
};
export const pages: Record<Page, string> = {
  home: "会话总览",
  rooms: "群会话",
  channels: "机器人接入",
  profiles: "Agent 模板",
  tenants: "租户管理",
  nodes: "计算节点",
  audit: "操作记录",
};
export const descriptions: Record<Page, string> = {
  home: "近 24 小时的群消息、Agent 回复和资源用量",
  rooms: "每个群保留独立的 Codex 会话和工作目录。",
  channels: "接收已绑定群的消息，包含没有 @ 机器人的发言。",
  profiles: "设置模型、行为说明与业务 Skill，复制模板可以保留原版本。",
  tenants: "管理各租户的访问权限、模型密钥和每日请求上限。",
  nodes: "查看 Kiri 节点的心跳和容器容量。",
  audit: "最近 50 条配置变更与会话授权记录",
};
const labels: Record<string, string> = {
  quota_exceeded: "已达请求上限",
  completed: "已完成",
  running: "处理中",
  cancelled: "已取消",
  expired: "已过期",
  queued: "待提交",
  preview: "预览",
  sending: "提交中",
  accepted: "已受理",
  succeeded: "执行成功",
  unknown: "结果未知",
  failed: "失败",
  timed_out: "超时",
  resume_failed: "恢复失败",
  codex_failed: "执行异常",
  lease_expired: "租约到期",
  transport_failed: "连接异常",
  "room.live": "开启实发",
  "room.preview": "启用预览",
  "room.paused": "暂停会话",
  "room.note": "追加指令",
  "tenant.limit": "调整请求上限",
  "model.changed": "更新模型凭据",
  "profile.created": "创建模板",
  "node.created": "注册节点",
  "channel.created": "接入机器人",
  "tenant.created": "新建租户",
  "room.bound": "绑定会话",
  "channels.rotated": "更新回调地址",
  "tenants.rotated": "轮换租户密钥",
  "nodes.rotated": "轮换节点密钥",
  admin: "管理员",
  tenant: "租户",
  center: "系统",
};
export const translate = (value: string) => labels[value] ?? value;
export const fmt = (v: number) => v.toLocaleString("zh-CN");
export const clock = (ts: number) =>
  new Date(ts * 1000).toLocaleTimeString("zh-CN", { hour12: false });
export const time = (ts: number, full = false) =>
  ts
    ? new Date(ts * 1000).toLocaleString("zh-CN", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        ...(full ? { second: "2-digit" as const } : {}),
      })
    : "暂无";
export const since = (ts: number, now: number) => {
  if (!ts) return "暂无";
  const diff = Math.max(0, now - ts);
  return diff < 60
    ? "刚刚"
    : diff < 3600
      ? Math.floor(diff / 60) + " 分钟前"
      : diff < 86400
        ? Math.floor(diff / 3600) + " 小时前"
        : time(ts);
};
export const findName = (records: Named[], id: string | null) =>
  records.find((r) => r.id === id)?.name ?? "未分配";
export const filterOptions = {
  all: "全部状态",
  active: "在线",
  paused: "暂停",
  error: "异常",
  sleep: "休眠",
  waiting: "等待启动",
};
type Status = {
  key: Exclude<keyof typeof filterOptions, "all">;
  label: string;
  tone: "default" | "success" | "error" | "warning" | "processing";
};
export function status(r: Room, data: Snapshot): Status {
  if (!r.enabled) return { key: "paused", label: "暂停", tone: "default" };
  if (r.fault || r.node_state === "failed")
    return { key: "error", label: "异常", tone: "error" };
  const node = data.nodes.find((n) => n.id === r.node_id);
  if (node && data.server_time - node.seen > 35)
    return { key: "error", label: "节点离线", tone: "warning" };
  if (r.active_run)
    return { key: "active", label: "思考中", tone: "processing" };
  if (r.agent_seen > data.server_time - 30 && r.node_state === "running")
    return { key: "active", label: "在线", tone: "success" };
  if (r.pending || r.mode === "always" || r.node_state === "starting")
    return { key: "waiting", label: "等待启动", tone: "warning" };
  return { key: "sleep", label: "休眠", tone: "default" };
}

export const errorText = (e: unknown) =>
  e instanceof Error && e.name !== "TypeError"
    ? e.message
    : "请求失败，请检查网络连接。";

export function createClient(key: string, expire: () => void): Client {
  return async <T>(
    path: string,
    method = "GET",
    body?: object,
    signal?: AbortSignal,
  ) => {
    const result = await fetch(path, {
      method,
      signal,
      cache: "no-store",
      redirect: "error",
      credentials: "omit",
      mode: "same-origin",
      headers: {
        Authorization: "Bearer " + key,
        "Content-Type": "application/json",
      },
      body: body ? JSON.stringify(body) : undefined,
    });
    if (result.status === 401) {
      expire();
      throw new Error("访问密钥无效或已过期");
    }
    if (!result.ok)
      throw new Error((await result.text()).slice(0, 140) || "请求失败");
    return (await result.json()) as T;
  };
}
