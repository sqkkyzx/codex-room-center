"use strict";
const $ = (sel, root = document) => root.querySelector(sel);
const el = (id) => document.getElementById(id);
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (x) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        x
      ],
  );
const icons = {
  home: "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z",
  rooms:
    "M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H10l-5 4v-4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2Z M8 10h.1m3.9 0h.1m3.9 0h.1",
  channels:
    "M9 15l6-6 M10 6l1-1a5 5 0 0 1 8 8l-2 2 M14 18l-1 1a5 5 0 0 1-8-8l2-2",
  profiles: "M12 2v4M4 7h16v13H4z M2 12v4m20-4v4M9 12v2m6-2v2M10 17h4",
  tenants: "M4 21V4h11v17 M15 10h5v11M2 21h20M8 8h3m-3 4h3m-3 4h3",
  nodes: "M3 4h18v6H3z M3 14h18v6H3z M7 7h.5M7 17h.5",
  audit: "M5 3h11l3 3v15H5z M9 9h6m-6 4h6m-6 4h4",
  logout: "M10 4H4v16h6m-1-8h12m-4-4 4 4-4 4",
  refresh: "M20 4v6h-6M4 20v-6h6M20 10a8 8 0 0 0-14-3M4 14a8 8 0 0 0 14 3",
  plus: "M12 5v14M5 12h14",
  close: "M6 6l12 12M18 6 6 18",
  right: "M9 6l6 6-6 6",
  menu: "M4 6h16M4 12h16M4 18h16",
  expand: "M5 12h14M14 7l5 5-5 5",
  inbox: "M3 13l4-9h10l4 9v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1zM3 13h5l2 3h4l2-3h5",
  send: "M3 11 21 3l-7 18-3-7-8-3M11 14 21 3",
  token: "M12 2 3 7v10l9 5 9-5V7zM3 7l9 5 9-5M12 12v10",
  settings:
    "M6 3v10M6 17v4M12 3v3m0 4v11m6-18v9m0 4v5M3 13h6v4H3zM9 6h6v4H9zM15 12h6v4h-6z",
  empty: "M4 5h16v14H4z M8 9h8M8 13h4",
};
const icon = (name) =>
  `<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="${icons[name]}"/></svg>`;
const pages = {
  home: "会话总览",
  rooms: "群会话",
  channels: "机器人接入",
  profiles: "Agent 模板",
  tenants: "租户管理",
  nodes: "计算节点",
  audit: "操作记录",
};
const titles = {
  rooms: "绑定会话",
  channels: "接入机器人",
  profiles: "新建模板",
  tenants: "新建租户",
  nodes: "注册节点",
};
const labels = {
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
};
const actionNames = {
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
};
let secret = "",
  data,
  page = "home",
  scope = "",
  search = "",
  filter = "",
  viewed = "",
  tab = "messages",
  toastId,
  snapshot = 0;
const panel = el("panel"),
  modal = el("modal");
const fmt = (number) => Number(number).toLocaleString("zh-CN");
const time = (ts, full = false) =>
  ts
    ? new Date(ts * 1000).toLocaleString("zh-CN", {
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        ...(full ? { second: "2-digit" } : {}),
      })
    : "暂无";
function since(ts) {
  if (!ts) return "暂无";
  const ago = Math.max(0, data.server_time - ts);
  return ago < 60
    ? "刚刚"
    : ago < 3600
      ? Math.floor(ago / 60) + " 分钟前"
      : ago < 86400
        ? Math.floor(ago / 3600) + " 小时前"
        : time(ts);
}
const item = (key, id) => data[key].find((r) => r.id === id);
const lookup = (key, id) => esc(item(key, id)?.name || "未分配");
const btn = (action, title, id = "", type = "", symbol = "") =>
  `<button type="button" class="${type}" data-action="${action}" data-id="${esc(id)}">${symbol ? icon(symbol) : ""}${esc(title)}</button>`;
const ibtn = (action, symbol, title, id = "") =>
  `<button type="button" class="icon" data-action="${action}" data-id="${esc(id)}" title="${esc(title)}" aria-label="${esc(title)}">${icon(symbol)}</button>`;
const pill = (text, color = "", dot = false) =>
  `<span class="${dot ? "status" : "pill"} ${color}">${esc(text)}</span>`;
const avatar = (name, index = 0) =>
  `<div class="avatar t${index % 4}">${esc(Array.from(name)[0])}</div>`;
const empty = (text, action = "") =>
  `<div class="empty">${icon("empty")}${esc(text)}<br>${action}</div>`;
const col = (head, rows, cls = "") =>
  `<div class="tablewrap"><table class="${cls}"><thead><tr>${head.map((x) => `<th class="${x.startsWith("_") ? "wide" : ""}">${esc(x.replace(/^_/, ""))}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table></div>`;
const opt = (value, title, selected = "") =>
  `<option value="${esc(value)}" ${selected === value ? "selected" : ""}>${esc(title)}</option>`;
function notify(text) {
  const t = el("toast");
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toastId);
  toastId = setTimeout(() => (t.hidden = true), 3500);
}
async function api(path, method = "GET", args) {
  const res = await fetch(path, {
    method,
    redirect: "error",
    cache: "no-store",
    headers: {
      Authorization: "Bearer " + secret,
      "Content-Type": "application/json",
    },
    body: args ? JSON.stringify(args) : undefined,
  });
  if (!res.ok) {
    if (res.status === 401 && data) logout();
    throw Error((await res.text()).slice(0, 140) || "请求失败");
  }
  return res.json();
}
function logout() {
  secret = "";
  data = null;
  tenantList = [];
  scope = "";
  page = "home";
  search = "";
  filter = "";
  viewed = "";
  snapshot++;
  panel.close();
  modal.close();
  document.body.classList.remove("menu");
  for (const id of ["panel", "modal", "main", "identity", "top", "nav"])
    el(id).replaceChildren();
  el("shell").hidden = true;
  el("landing").hidden = false;
  el("login").reset();
}
el("login").onsubmit = async (event) => {
  event.preventDefault();
  secret = event.currentTarget.elements.token.value.trim();
  el("login-error").textContent = "";
  try {
    await refresh();
    el("landing").hidden = true;
    el("shell").hidden = false;
    el("login").reset();
  } catch (e) {
    secret = "";
    el("login-error").textContent = e.message;
  }
};
async function refresh() {
  const rev = ++snapshot;
  const state = await api(
    "/api/state" + (scope ? "?tenant_id=" + encodeURIComponent(scope) : ""),
  );
  if (rev !== snapshot) return;
  data = state;
  render();
}
function nav() {
  const links = (keys) =>
    keys
      .map(
        (k) =>
          `<button data-action="nav" data-id="${k}" ${page === k ? 'aria-current="page"' : ""}>${icon(k)}${pages[k]}</button>`,
      )
      .join("");
  el("nav").innerHTML =
    `<p>工作区</p>${links(["home", "rooms", "channels", "profiles"])}<p>管理</p>${links(data.admin ? ["tenants", "nodes", "audit"] : ["tenants", "audit"])}`;
  el("identity").innerHTML =
    avatar(data.admin ? "管" : "租") +
    `<div>${data.admin ? "平台管理员" : "租户管理员"}<small class="ellipsis">${data.admin ? "全局访问" : "独立工作区"}</small></div>` +
    ibtn("logout", "logout", "退出登录");
  el("top").innerHTML =
    `<div id="menu">${ibtn("menu", "menu", "导航菜单")}</div>${icon("tenants")}<select id="scope" aria-label="切换租户" ${data.admin ? "" : "disabled"}>${data.admin ? opt("", "全部租户", scope) : ""}${tenantList.map((t) => opt(t.id, t.name, scope)).join("")}</select>
    <div class="spacer"></div>${pill(data.live_allowed ? "实发按群授权" : "全局预览", data.live_allowed ? "warn" : "ok", true)}
    <div class="divider"></div><small class="wide">更新于 ${time(data.server_time, true).split(" ").at(-1)}</small>${ibtn("refresh", "refresh", "刷新数据")}`;
  el("scope").onchange = async (e) => {
    scope = e.target.value;
    search = "";
    filter = "";
    await refresh().catch((err) => notify(err.message));
  };
}
let tenantList = [];
function status(r) {
  if (!r.enabled) return ["暂停", "", "paused"];
  if (r.fault || r.node_state === "failed") return ["异常", "bad", "error"];
  const node = item("nodes", r.node_id);
  if (node && data.server_time - node.seen > 35)
    return ["节点离线", "warn", "error"];
  if (r.active_run) return ["思考中", "blue", "active"];
  if (r.agent_seen > data.server_time - 30 && r.node_state === "running")
    return ["在线", "ok", "active"];
  if (r.pending || r.mode === "always" || r.node_state === "starting")
    return ["等待启动", "warn", "waiting"];
  return ["休眠", "", "sleep"];
}
function roomTable(rooms) {
  if (!rooms.length)
    return empty(
      !data.rooms.length ? "暂无会话，绑定群后即可开始收件" : "没有匹配的会话",
    );
  const result = rooms
    .map((r, i) => {
      const [title, color] = status(r);
      return `<tr data-action="open" data-id="${r.id}">
     <td><div class="who">${avatar(r.group_name, i)}<div><b class="ellipsis">${esc(r.group_name)}</b><small class="ellipsis">${lookup("channels", r.channel_id)}</small></div></div></td>
     <td class="wide">${lookup("tenants", r.tenant_id)}</td><td class="wide">${lookup("profiles", r.profile_id)}</td>
     <td>${pill(title, color, true)}</td><td class="wide">${r.live && data.live_allowed ? pill("实发", "warn") : pill("预览")}</td>
     <td class="wide">${fmt(r.pending)}</td><td class="wide">${since(r.last_event)}</td>
     <td>${ibtn("open", "right", "查看 " + r.group_name, r.id)}</td></tr>`;
    })
    .join("");
  return col(
    ["群名称", "_租户", "_Agent", "状态", "_发送", "_待处理", "_最近消息", ""],
    result,
    "roomtable",
  );
}
function metric(iconName, title, value, detail, accent) {
  return `<section class="card metric"><div class="row"><span>${title}</span><div class="badge ${accent}">${icon(iconName)}</div></div><strong>${fmt(value)}</strong><small>${detail}</small></section>`;
}
function chart() {
  const points = Array.from(
    { length: 24 },
    (_, bucket) =>
      data.activity.find((t) => t.bucket === bucket) || {
        inbound: 0,
        outbound: 0,
      },
  );
  const max = Math.max(
    4,
    Math.ceil(Math.max(...points.flatMap((p) => [p.inbound, p.outbound])) / 4) *
      4,
  );
  const series = (key) =>
    points
      .map((p, i) => [(600 * i) / 23, 170 - (170 * p[key]) / max].join(","))
      .join(" ");
  const labels = Array.from({ length: 5 }, (_, i) =>
    i === 4
      ? "现在"
      : new Date((data.server_time - (24 - 6 * i) * 3600) * 1000)
          .toTimeString()
          .slice(0, 5),
  );
  return `<section class="card"><div class="row cardhead"><h2>消息趋势<small>过去 24 小时</small></h2><div class="legend"><span><i></i>群消息</span><span><i></i>回复含预览</span></div></div>
    <div class="plot"><svg role="img" aria-label="过去24小时消息与回复趋势" viewBox="0 -6 600 182" preserveAspectRatio="none">
    <defs><linearGradient x1="0" x2="0" y1="0" y2="1" id="gradient"><stop stop-color="#15b68b" stop-opacity=".22"/><stop offset="1" stop-color="#15b68b" stop-opacity=".015"/></linearGradient></defs>
    ${[0, 1, 2, 3, 4].map((i) => `<path d="M0 ${42.5 * i}h600" stroke="#dfe8ec" stroke-dasharray="4 5"/>`).join("")}
    <polygon points="0,170 ${series("inbound")} 600,170" fill="url(#gradient)"/>
    <polyline points="${series("inbound")}" stroke="#079879" stroke-width="2.5" stroke-linejoin="round" vector-effect="non-scaling-stroke" fill="none"/>
    <polyline points="${series("outbound")}" stroke="#5687ee" stroke-width="2.2" vector-effect="non-scaling-stroke" stroke-linejoin="round" fill="none"/>
    ${points.map((p, i) => `<rect fill="transparent" x="${(i * 600) / 23 - 12}" y="0" width="25" height="170"><title>${time(data.server_time - (23 - i) * 3600)} 前一小时 · 消息 ${p.inbound} · 回复 ${p.outbound}</title></rect>`).join("")}
    </svg><div class="xaxis">${labels.map((l) => `<span>${l}</span>`).join("")}</div><div class="yaxis">${[4, 3, 2, 1, 0].map((l) => `<span>${(max * l) / 4}</span>`).join("")}</div></div></section>`;
}
function nodeRow(n) {
  const online = data.server_time - n.seen < 35;
  return `<div class="node"><div class="row"><b class="ellipsis">${esc(n.name)}</b>${pill(!online ? "离线" : n.error ? "异常" : "在线", !online ? "" : n.error ? "bad" : "ok", true)}</div>
    <div class="row"><small>运行容器</small><small>${n.online_count} / ${n.capacity}</small></div>
    <progress max="${n.capacity}" value="${n.online_count}" aria-label="运行容器数"></progress></div>`;
}
function overview() {
  const rooms = data.rooms;
  const sum = (key) => rooms.reduce((s, r) => s + r[key], 0);
  const active = rooms.filter((r) => status(r)[2] === "active").length;
  let next = "";
  if (!data.tenants.length) next = "tenants";
  else if (!data.channels.length) next = "channels";
  else if (!data.nodes.length && data.admin) next = "nodes";
  else if (!rooms.length) next = "rooms";
  const steps = next
    ? `<div class="card pad row pagehead"><div><h2>接入第一个群会话</h2><p>新建租户，接入机器人，再把群绑定到指定节点。默认仅预览。</p></div>${btn("new", titles[next], next, "primary", "plus")}</div>`
    : "";
  const nodes = data.admin
    ? `<section class="card"><div class="row cardhead"><h2>节点负载</h2>${btn("nav", "管理节点", "nodes", "link")}</div><div class="nodes">${data.nodes.map(nodeRow).join("") || empty("暂无计算节点")}</div></section>`
    : `<section class="card"><div class="row cardhead"><h2>机器人接入</h2>${btn("nav", "查看", "channels", "link")}</div><div class="nodes">${data.channels.map((c) => `<div class="node"><b>${esc(c.name)}</b><p>最近收件 · ${since(c.last_event)}</p></div>`).join("") || empty("暂无机器人")}</div></section>`;
  return (
    steps +
    `<div class="metrics">${metric("rooms", "群会话", rooms.length, active + " 个在线 · " + sum("pending") + " 条待处理", "ok")}
  ${metric("inbox", "收到消息", sum("received"), "过去 24 小时", "blue")}
  ${metric("send", "Agent 回复", sum("replied"), "过去 24 小时 · 含预览", "")}
  ${metric("token", "Token 用量", sum("tokens"), "过去 24 小时", "")}</div>
  <div class="split">${chart()}${nodes}</div>
  <section class="card"><div class="row cardhead"><h2>近期会话</h2>${btn("nav", "全部会话", "rooms", "link", "expand")}</div>${roomTable(rooms.slice(0, 6))}</section>`
  );
}

function filteredRooms() {
  const match = data.rooms.filter(
    (r) =>
      (!filter || status(r)[2] === filter) &&
      [r.group_name, r.remark, item("channels", r.channel_id).name]
        .join(" ")
        .toLowerCase()
        .includes(search.toLowerCase()),
  );
  return roomTable(match);
}
function listPage() {
  if (page === "rooms")
    return `<section class="card"><div class="row cardhead"><h2>全部会话<small>${data.rooms.length} 个</small></h2>
    <div class="filter"><input id="search" aria-label="搜索会话" placeholder="搜索群名、备注或机器人" value="${esc(search)}"><select id="filter" aria-label="筛选会话状态">${Object.entries(
      {
        "": "全部状态",
        active: "在线",
        paused: "暂停",
        error: "异常",
        sleep: "休眠",
        waiting: "等待启动",
      },
    )
      .map(([k, v]) => opt(k, v, filter))
      .join(
        "",
      )}</select></div></div><div id="matches">${filteredRooms()}</div></section>`;
  if (page === "audit") {
    const entries = data.audit
      .map(
        (a) =>
          `<tr><td>${time(a.created, true)}</td><td>${a.tenant_id ? lookup("tenants", a.tenant_id) : "平台"}</td><td>${a.actor === "admin" ? "管理员" : "租户"}</td><td>${esc(actionNames[a.action] || a.action)}</td><td>${esc(a.subject.slice(-12))}</td></tr>`,
      )
      .join("");
    return `<section class="card"><div class="cardhead"><h2>近期操作<small>最多展示最近 50 条</small></h2></div>${entries ? col(["操作时间", "租户", "操作者", "操作", "资源编号"], entries) : empty("暂无操作")}</section>`;
  }
  const entities = data[page]
    .map((obj, i) => {
      const isTenant = page === "tenants";
      let head = `<div class="who">${avatar(obj.name, i)}<div><b class="ellipsis">${esc(obj.name)}</b><small>${isTenant ? "创建于 " + time(obj.created) : lookup("tenants", obj.tenant_id)}</small></div></div>`;
      let text = "",
        actions = "",
        badge = "";
      if (isTenant) {
        badge = pill(
          obj.model_ready ? "已配置模型" : "待配置模型",
          obj.model_ready ? "ok" : "warn",
        );
        text = `<p class="desc">${data.channels.filter((x) => x.tenant_id === obj.id).length} 台机器人　·　${data.rooms.filter((x) => x.tenant_id === obj.id).length} 个会话</p>`;
        text +=
          '<p class="smallprint">今日模型请求　' +
          fmt(obj.requests) +
          " / " +
          (obj.request_limit ? fmt(obj.request_limit) : "不限") +
          "　UTC</p>";
        actions = btn("model", "模型密钥", obj.id, "link");
        if (data.admin) actions += btn("quota", "请求上限", obj.id, "link");
        if (data.admin)
          actions += btn("rotate", "轮换访问密钥", obj.id, "link");
      } else if (page === "nodes") {
        head = nodeRow(obj);
        text = `<small>最近心跳 · ${since(obj.seen)}</small>`;
        actions = btn("rotate", "轮换节点密钥", obj.id, "link");
      } else if (page === "channels") {
        badge = pill("WorkTool", "ok");
        text = `<div class="desc"><p>机器人昵称　${esc(obj.bot_name)}</p><p>绑定会话　　${data.rooms.filter((r) => r.channel_id === obj.id).length} 个</p><p>最近收件　　${since(obj.last_event)}</p></div>`;
        actions =
          btn("bind", "绑定会话", obj.id, "link") +
          btn("rotate", "重置回调地址", obj.id, "link");
      } else if (page === "profiles") {
        text = `<p class="desc">${esc(obj.instructions)}</p><div class="actions">${pill(obj.model, "blue")}${pill("room-chat")}${obj.skill ? pill("room-guide") : ""}</div>`;
        actions = btn("clone", "复制为新模板", obj.id, "link");
      }
      return `<div class="card pad entity">${page === "nodes" ? head : `<div class="row">${head}${badge}</div>`}${text}<div class="actions">${actions}</div></div>`;
    })
    .join("");
  return `<div class="grid">${entities || `<div class="card">${empty("暂无记录")}</div>`}</div>`;
}
function render() {
  if (!scope) tenantList = data.tenants;
  nav();
  const descriptions = {
    home: "查看群消息、Agent 活动和计算资源。",
    rooms: "每个群使用独立的工作目录和 Codex 会话。",
    tenants: "管理租户访问权限及独立的 OpenAI API 凭据。",
    nodes: "每个节点对接本机 Kiri 引擎，按容量运行独立的群容器。",
    channels: "接收已绑定群的所有回调，包含未 @ 机器人的消息。",
    profiles: "将行为说明和业务 Skill 分配给不同群。复制模板可保留原版本。",
    audit: "查看配置变更和会话授权记录。",
  };
  const canCreate = titles[page] && (page !== "tenants" || data.admin);
  const right =
    page === "home"
      ? data.tenants.length
        ? btn("new", "接入机器人", "channels", "", "channels") +
          btn("new", "绑定会话", "rooms", "primary", "plus")
        : ""
      : canCreate
        ? btn("new", titles[page], page, "primary", "plus")
        : "";
  el("main").innerHTML =
    `<div class="row pagehead"><div><h1>${pages[page]}</h1><p>${descriptions[page]}</p></div><div class="actions">${right}</div></div>` +
    (page === "home" ? overview() : listPage());
  if (page === "rooms") {
    el("search").oninput = (e) => {
      search = e.target.value;
      el("matches").innerHTML = filteredRooms();
    };
    el("filter").onchange = (e) => {
      filter = e.target.value;
      el("matches").innerHTML = filteredRooms();
    };
  }
}
const input = (
  label,
  key,
  placeholder = "",
  type = "text",
  required = true,
  value = "",
) =>
  `<label>${label}<input name="${key}" type="${type}" placeholder="${esc(placeholder)}" value="${esc(value)}" autocomplete="off" ${required ? "required" : ""}></label>`;
const select = (label, key, options) =>
  `<label>${label}<select name="${key}" required>${options}</select></label>`;
const area = (label, key, placeholder, value = "", required = true) =>
  `<label>${label}<textarea name="${key}" placeholder="${esc(placeholder)}" rows="4" ${required ? "required" : ""}>${esc(value)}</textarea></label>`;
const options = (items, selected = "") =>
  items.map((o) => opt(o.id, o.name, selected)).join("");
const tenantSelect = (tid) =>
  select("租户", "tenant_id", options(data.tenants, tid || scope));
const modes = (selected) =>
  select(
    "运行模式",
    "mode",
    opt("adaptive", "按需启动，空闲后休眠", selected) +
      opt("always", "常驻运行", selected),
  );
const note = (text) => `<div class="note">${esc(text)}</div>`;
const head = (title) =>
  `<div class="dialogtop row"><h2>${esc(title)}</h2>${ibtn("close", "close", "关闭")}</div>`;
function promptForm(title, html, handler, button = "保存", danger = false) {
  modal.innerHTML =
    head(title) +
    `<form><div class="dialogbody">${html}<small class="error" role="alert"></small></div>
      <div class="dialogbottom">${btn("close", "取消")}<button class="${danger ? "danger" : "primary"}" type="submit">${esc(button)}</button></div></form>`;
  if (!modal.open) modal.showModal();
  const form = $("form", modal);
  form.onsubmit = async (event) => {
    event.preventDefault();
    const submit = $("button[type=submit]", form);
    submit.disabled = true;
    try {
      const result = await handler(Object.fromEntries(new FormData(form)));
      modal.close();
      if (result?.token || result?.callback) showSecret(result);
      else notify("操作已保存");
      await refresh();
      if (panel.open) await openRoom(viewed, tab);
    } catch (error) {
      if (form.isConnected && modal.open)
        $(".error", form).textContent = error.message;
      else notify(error.message);
    } finally {
      submit.disabled = false;
    }
  };
  return form.elements;
}
function showSecret(result) {
  const title = result.callback ? "WorkTool 回调地址" : "访问密钥";
  modal.innerHTML =
    head(title) +
    `<div class="dialogbody">${note("仅显示一次，请立即复制并妥善保管。不要粘贴到群聊或日志。")}
    <textarea readonly id="onetime" aria-label="${title}" rows="3">${esc(result.callback || result.token)}</textarea></div>
    <div class="dialogbottom">${btn("copy", "复制") + btn("close", "已保存", "", "primary")}</div>`;
  modal.showModal();
}
function create(kind, prefill = {}) {
  if (!["tenants", "nodes"].includes(kind) && !data.tenants.length) {
    if (data.admin) return create("tenants");
    throw Error("请先创建租户");
  }
  const tid = prefill.tenant_id || scope || data.tenants[0]?.id;
  let fields;
  switch (kind) {
    case "tenants":
      fields =
        input("租户名称", "name", "例如，星云教育") +
        input(
          "OpenAI API Key（可稍后配置）",
          "model_key",
          "仅用于该租户的 Codex 调用",
          "password",
          false,
        ) +
        note("保存后将生成租户访问密钥和默认 Agent 模板。");
      break;
    case "nodes":
      fields =
        input("节点名称", "name", "例如，kiri-east-01") +
        input("最多运行容器数", "capacity", "", "number", true, "16") +
        note("保存后会显示一次节点密钥，在受信任的主机上启动 Node 即可连接。");
      break;
    case "channels":
      fields =
        tenantSelect(tid) +
        input("机器人名称", "name", "用于在控制台中识别") +
        input("企业微信中的机器人昵称", "bot_name", "用于过滤自身消息") +
        input("WorkTool Robot ID", "robot_id", "机器人接入凭据", "password") +
        note(
          "保存后将生成专属回调地址。请在 WorkTool 配置消息回调，并开启接收新消息。",
        );
      break;
    case "profiles":
      fields =
        tenantSelect(tid) +
        input(
          "模板名称",
          "name",
          "例如，教务小助手",
          "text",
          true,
          prefill.name ? prefill.name + " 副本" : "",
        ) +
        input("模型", "model", "", "text", true, prefill.model || "gpt-5.4") +
        area(
          "行为说明",
          "instructions",
          "如何称呼自己、什么时候插话",
          prefill.instructions,
        ) +
        area(
          "业务 Skill（选填）",
          "skill",
          "提供本群可公开的资料，勿包含密钥或个人隐私",
          prefill.skill,
          false,
        );
      break;
    case "rooms":
      if (!data.channels.length) return create("channels");
      fields =
        tenantSelect(tid) +
        select("机器人", "channel_id", "") +
        input("群名称", "group_name", "与回调 groupName 完全一致") +
        input(
          "群备注（没有则留空）",
          "remark",
          "与 groupRemark 完全一致",
          "text",
          false,
        ) +
        select("群类型", "room_type", opt(1, "外部群") + opt(3, "内部群")) +
        select("Agent 模板", "profile_id", "") +
        (data.admin
          ? select(
              "计算节点",
              "node_id",
              opt("later", "稍后分配") + options(data.nodes),
            )
          : "") +
        modes("adaptive") +
        note("绑定后先收件，保持暂停。确认群名、群备注及节点后再启用。");
      break;
    default:
      return;
  }
  const fieldsUI = promptForm(titles[kind], fields, (d) => {
    if (d.capacity) d.capacity = Number(d.capacity);
    if (d.room_type) d.room_type = Number(d.room_type);
    if (d.node_id === "later") delete d.node_id;
    return api("/api/" + kind, "POST", d);
  });
  if (kind === "rooms") {
    const update = () => {
      const tid = fieldsUI.tenant_id.value;
      fieldsUI.channel_id.innerHTML =
        options(
          data.channels.filter((c) => c.tenant_id === tid),
          prefill.id,
        ) || '<option value="">该租户尚未接入机器人</option>';
      fieldsUI.profile_id.innerHTML = options(
        data.profiles.filter((a) => a.tenant_id === tid),
      );
    };
    fieldsUI.tenant_id.onchange = update;
    update();
  }
}
function settings(id) {
  const r = item("rooms", id);
  const profiles = data.profiles.filter((p) => p.tenant_id === r.tenant_id);
  const node = data.admin
    ? select(
        "计算节点",
        "node_id",
        options(data.nodes, r.node_id) ||
          '<option value="">请先注册节点</option>',
      )
    : "";
  const form = promptForm(
    "会话配置",
    select("Agent 模板", "profile_id", options(profiles, r.profile_id)) +
      node +
      modes(r.mode) +
      note(
        "保存后会重建运行环境，保留原会话和工作目录。正在处理的轮次将中止。更换模板后需要重新授权实发。",
      ),
    (d) => api("/api/rooms/" + id, "PATCH", d),
  );
  if (form.node_id && r.thread_id) form.node_id.disabled = true;
}
function showChat(history) {
  if (tab === "runs") {
    const trs = history.runs
      .map(
        (r) =>
          `<tr><td>${time(r.started, true)}</td><td>${pill(labels[r.state] || r.state, r.state === "completed" ? "ok" : "")}</td><td>${fmt(r.tokens)}</td><td>${r.finished ? r.finished - r.started + " 秒" : "—"}</td></tr>`,
      )
      .join("");
    return trs
      ? col(["开始时间", "状态", "Token", "耗时"], trs)
      : empty("尚无执行记录");
  }
  const msgs = [
    ...history.messages,
    ...history.replies.map((m) => ({
      ...m,
      kind: "outbound",
      sender: "Codex",
      received: m.created,
    })),
  ].sort((a, b) => b.received - a.received);
  return (
    msgs
      .map(
        (m) => `<div class="msg ${m.state ? "out" : ""}"><div class="row">
      <b class="ellipsis">${esc(m.sender)}</b>${m.mentioned ? pill("@ 我", "blue") : ""}${m.state ? pill(labels[m.state] || m.state, m.state === "succeeded" ? "ok" : m.state === "unknown" || m.state === "failed" ? "bad" : "blue") : ""}${["note", "reminder"].includes(m.kind) ? pill("内部", "warn") : ""}
      <small>${time(m.received, true)}</small></div><div class="bubble">${esc(m.body)}</div></div>`,
      )
      .join("") || empty("暂无消息")
  );
}
async function openRoom(id, which = "messages") {
  viewed = id;
  tab = which;
  const r = item("rooms", id),
    history = await api("/api/rooms/" + id + "/history");
  if (viewed !== id || tab !== which) return;
  const [title, color] = status(r);
  let toggles = btn(
    "enable",
    r.fault ? "重试" : r.enabled ? "暂停会话" : "启用会话",
    id,
    r.enabled && !r.fault ? "" : "primary",
  );
  if (r.fault) toggles += btn("disable", "暂停", id);
  if (data.admin && (data.live_allowed || r.live))
    toggles += btn("live", r.live ? "切回预览" : "授权实发", id);
  const details = [
    [
      "会话状态",
      pill(title, color, true) +
        " " +
        pill(
          r.live && data.live_allowed ? "实际发送" : "仅预览",
          r.live && data.live_allowed ? "warn" : "blue",
        ),
    ],
    ["机器人", lookup("channels", r.channel_id)],
    ["发送目标", esc(r.target)],
    ["Agent", lookup("profiles", r.profile_id)],
    ["运行方式", r.mode === "always" ? "常驻" : "按需"],
    ["待处理", fmt(r.pending) + " 条"],
    ["Thread ID", esc(r.thread_id || "首次处理消息时创建")],
  ];
  if (data.admin)
    details.splice(4, 0, ["计算节点", lookup("nodes", r.node_id)]);
  if (r.fault) details.push(["异常", pill(labels[r.fault] || r.fault, "bad")]);
  if (r.wake_at) details.push(["下次提醒", time(r.wake_at, true)]);
  panel.innerHTML =
    head(r.group_name) +
    `<div class="panelbody">
    <div class="actions">${toggles}${btn("config", "配置", id, "", "settings")}${btn("note", "追加指令", id)}${ibtn("reload", "refresh", "刷新详情")}</div>
    <div class="details">${details.map((d) => `<span>${d[0]}</span><span>${d[1]}</span>`).join("")}</div>
    <div class="tabs">${btn("tab", "最近消息", "messages", tab === "messages" ? "current" : "")}${btn("tab", "执行记录", "runs", tab === "runs" ? "current" : "")}</div>
    ${showChat(history)}</div>`;
  if (!panel.open) panel.showModal();
}
panel.addEventListener("close", () => {
  viewed = "";
  panel.replaceChildren();
});
modal.addEventListener("close", () => {
  if (!modal.open) modal.replaceChildren();
});
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-action]");
  if (!b) return;
  const { action, id } = b.dataset;
  try {
    if (action === "nav") {
      page = id;
      search = "";
      filter = "";
      document.body.classList.remove("menu");
      render();
      window.scrollTo(0, 0);
    }
    if (action === "menu") document.body.classList.toggle("menu");
    if (action === "logout") logout();
    if (action === "refresh") {
      await refresh();
      notify("数据已更新");
    }
    if (action === "reload") {
      await refresh();
      await openRoom(viewed, tab);
    }
    if (action === "open") await openRoom(id);
    if (action === "tab") await openRoom(viewed, id);
    if (action === "close") b.closest("dialog").close();
    if (action === "new") create(id);
    if (action === "bind") create("rooms", item("channels", id));
    if (action === "clone") create("profiles", item("profiles", id));
    if (action === "copy") {
      el("onetime").select();
      try {
        await navigator.clipboard.writeText(el("onetime").value);
        b.textContent = "已复制";
      } catch {
        b.textContent = "已选中，请手动复制";
      }
    }
    if (action === "config") settings(id);
    if (action === "rotate") {
      const resource = page;
      promptForm(
        "确认轮换",
        note("旧凭据将立即失效。请及时更新对应的配置。"),
        () => api("/api/rotate/" + resource + "/" + id, "POST", {}),
        "确认轮换",
        true,
      );
    }
    if (action === "quota")
      promptForm(
        "租户请求上限",
        input(
          "每个 UTC 日的模型请求次数",
          "request_limit",
          "",
          "number",
          true,
          item("tenants", id).request_limit,
        ) +
          note(
            "0 表示不限。一次对话可能包含多次模型请求。达到上限时会暂停处理，解除后在会话内重试。",
          ),
        (d) =>
          api("/api/tenants/" + id + "/limit", "POST", {
            request_limit: Number(d.request_limit),
          }),
      );
    if (action === "model")
      promptForm(
        "配置模型凭据",
        input("OpenAI API Key", "model_key", "输入新的 API Key", "password") +
          note("替换后下一次模型请求生效。"),
        (d) => api("/api/tenants/" + id + "/model", "POST", d),
      );
    if (action === "note")
      promptForm(
        "追加内部指令",
        area(
          "给本群 Codex 的指令",
          "text",
          "例如，请在下次有人问到时补充说明",
        ) +
          note(
            "指令不会直接发到群里。启用实发的会话可能根据这条指令主动发言。",
          ),
        (d) => api("/api/rooms/" + id + "/note", "POST", d),
        "加入收件箱",
      );
    if (action === "enable" || action === "disable") {
      const r = item("rooms", id),
        enable = action === "enable" && (!r.enabled || r.fault !== "");
      const title = enable ? "启用会话" : "暂停会话";
      promptForm(
        title,
        note(
          enable
            ? `将处理待收件 ${r.pending} 条。${r.live && data.live_allowed ? "此前积压的消息仅预览，新消息允许实际发送。" : "当前仅生成预览。"}`
            : "将停用容器并保留群会话。已交给 WorkTool 的指令无法撤回。新消息继续进入收件箱。",
        ),
        () => api("/api/rooms/" + id, "PATCH", { enabled: enable }),
        title,
        enable && r.live,
      );
    }
    if (action === "live") {
      const r = item("rooms", id);
      const label = r.live ? "切回预览" : "授权实发";
      const html = r.live
        ? note("已提交到 WorkTool 的消息无法撤回。")
        : note(
            "请核对群名和备注，确保机器人搜索不会命中同名对象。只有授权并启用后收到的新消息允许实发。",
          ) + input("输入发送目标 " + esc(r.target) + " 确认", "target");
      promptForm(
        label,
        html,
        (d) => {
          if (!r.live && d.target !== r.target) throw Error("发送目标不匹配");
          return api("/api/rooms/" + id, "PATCH", { live: !r.live });
        },
        label,
        !r.live,
      );
    }
  } catch (error) {
    const warn = $(".error", modal);
    if (modal.open && warn) warn.textContent = error.message;
    else notify(error.message);
  }
});
setInterval(async () => {
  if (
    !data ||
    modal.open ||
    panel.open ||
    document.hidden ||
    ["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement.tagName)
  )
    return;
  try {
    await refresh();
  } catch {
    if (data) notify("刷新失败，当前显示上次的数据");
  }
}, 15000);
