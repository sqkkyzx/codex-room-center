export type Page =
  | "home"
  | "rooms"
  | "channels"
  | "profiles"
  | "providers"
  | "system"
  | "skills"
  | "tenants"
  | "nodes"
  | "audit";
export type Resource = Exclude<Page, "home" | "audit">;
export type Named = { id: string; name: string };
export type Tenant = Named & {
  model_ready: boolean;
  created: number;
  request_limit: number;
  requests: number;
};
export type Channel = Named & {
  kind: "worktool" | "ilink";
  status:
    "ready" | "connecting" | "online" | "retrying" | "expired" | "disconnected";
  last_sync: number;
  room_id: string | null;
  error: string;
  tenant_id: string;
  bot_name: string;
  last_event: number;
};
export type Tuning = { model: string; speed: string; effort: string };
export type Provider = Named &
  Tuning & {
    tenant_id: string;
    base_url: string;
    is_default: boolean;
    ready: boolean;
  };
export type SystemModel = Tuning & {
  name: string;
  base_url: string;
  enabled: boolean;
  tenant_access: boolean;
  request_limit: number;
  requests: number;
};
export type Skill = Named & {
  tenant_id: string;
  description: string;
  documents: string[];
};
export type Profile = Named &
  Tuning & {
    identity_text: string;
    provider_id: string | null;
    skill_ids: string[];
    tenant_id: string;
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
  identity_text: string;
  remember: boolean;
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
  ilink_allowed: boolean;
  server_time: number;
  tenants: Tenant[];
  channels: Channel[];
  profiles: Profile[];
  providers: Provider[];
  skills: Skill[];
  model_listing: boolean;
  draft_enabled: boolean;
  system_model: SystemModel | null;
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
  preferences: { sender: string; note: string; changed: number }[];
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
    reply_to: number | null;
    mention: string | null;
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
  | { kind: "reconnect" | "disconnect"; channel: Channel }
  | { kind: "rooms"; channel?: Channel }
  | { kind: "profiles"; source?: Profile; edit?: boolean }
  | { kind: "system" | "removeSystem" }
  | { kind: "providers"; source?: Provider; tenantId?: string; copy?: boolean }
  | { kind: "skills"; source?: Skill; inspect?: boolean }
  | { kind: "activate" | "removeProvider"; source: Provider }
  | { kind: "removeSkill"; source: Skill }
  | { kind: "forget"; room: Room; sender: string }
  | { kind: "quota"; tenant: Tenant }
  | {
      kind: "rotate";
      resource: "tenants" | "channels" | "nodes";
      target: Named;
    }
  | { kind: "note" | "config" | "live" | "enable" | "disable"; room: Room };

export type Result = { id: string; token?: string; callback?: string };
export type Client = <T>(
  path: string,
  method?: "GET" | "POST" | "PATCH" | "DELETE",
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
  skills: "安装 Skill",
  providers: "添加服务",
  system: "配置系统模型",
};
export const pages: Record<Page, string> = {
  home: "会话总览",
  rooms: "群会话",
  channels: "机器人接入",
  profiles: "Agent 模板",
  skills: "Skill 库",
  providers: "模型服务",
  system: "系统模型",
  tenants: "租户管理",
  nodes: "计算节点",
  audit: "操作记录",
};
export const descriptions: Record<Page, string> = {
  home: "近 24 小时的消息、Agent 回复和资源用量",
  system:
    "供控制台 AI 代填使用。单独管理密钥和每日额度，不影响会话的模型选择。",
  rooms: "每个群和微信私聊都保留独立的 Codex 会话和工作目录。",
  channels: "用 WorkTool 接收群消息，或用微信 iLink 扫码接入本人的私聊。",
  profiles: "设置身份、发言习惯、模型和 Skill。每个会话还可以补充自己的设定。",
  skills: "安装到租户后，在 Agent 模板里勾选需要的 Skill。",
  providers:
    "每个租户可保存多套 Responses 连接。模板可以跟随默认服务，也可以单独指定。",
  tenants: "管理各租户的访问权限、模型密钥和每日请求上限。",
  nodes: "查看 Docker 和 Kiri 节点的心跳和容器容量。",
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
  "assistant.changed": "更新系统模型",
  "assistant.removed": "移除系统模型",
  "assistant.requested": "请求 AI 代填",
  "model.changed": "更新模型凭据",
  "provider.created": "添加模型服务",
  "provider.updated": "编辑模型服务",
  "provider.deleted": "移除模型服务",
  "provider.default": "切换默认服务",
  "profile.updated": "更新模板",
  "skill.installed": "安装 Skill",
  "skill.updated": "更新 Skill",
  "skill.removed": "移除 Skill",
  "room.forgot": "移除成员偏好",
  "profile.created": "创建模板",
  "node.created": "注册节点",
  "channel.created": "接入机器人",
  "ilink.bound": "绑定微信私聊",
  "ilink.reconnected": "重新绑定微信私聊",
  "ilink.disconnected": "断开微信私聊",
  "ilink.expired": "微信授权失效",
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
export const needsScan = (c: Channel) =>
  c.status === "expired" || c.status === "disconnected";
export const connectionLabel = {
  ready: "已绑定",
  connecting: "正在连接",
  online: "在线",
  retrying: "正在重连",
  expired: "授权已失效",
  disconnected: "已断开",
} satisfies Record<Channel["status"], string>;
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

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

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
      throw new ApiError(
        result.status,
        (await result.text()).slice(0, 140) || "请求失败",
      );
    return (await result.json()) as T;
  };
}

export const speedNames: Record<string, string> = {
  inherit: "跟随服务",
  auto: "自动",
  default: "标准",
  fast: "Fast",
};
export const effortNames: Record<string, string> = {
  inherit: "跟随服务",
  auto: "自动",
  none: "无",
  minimal: "最低",
  low: "低",
  medium: "中",
  high: "高",
  xhigh: "极高",
};
export function selectedProvider(state: Snapshot, profile: Profile) {
  return state.providers.find(
    (item) =>
      item.tenant_id === profile.tenant_id &&
      (profile.provider_id ? item.id === profile.provider_id : item.is_default),
  );
}
export function effective(state: Snapshot, profile: Profile) {
  const provider = selectedProvider(state, profile);
  return {
    name: provider?.name || "未配置",
    model: profile.model || provider?.model || "尚未选择",
    speed:
      profile.speed === "inherit" ? provider?.speed || "auto" : profile.speed,
    effort:
      profile.effort === "inherit"
        ? provider?.effort || "auto"
        : profile.effort,
  };
}
