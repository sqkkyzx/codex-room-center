import { AssistantAccess } from "./Assistant";
import { Choice, ProfileFields, ProviderFields, RoomFields } from "./Settings";
import { SkillDialog } from "./SkillDialog";
import { ILinkLogin } from "./ILinkLogin";
import {
  Alert,
  Button,
  Input,
  InputPassword,
  Modal,
  Segmented,
  TextArea,
  toast,
} from "@lobehub/ui";
import { Check, Copy } from "lucide-react";
import { useRef, useState, type FormEvent, type ReactNode } from "react";
import {
  errorText,
  titles,
  type Client,
  type DialogAction,
  type Result,
  type Snapshot,
} from "./domain";

type Props = {
  request: DialogAction;
  state: Snapshot;
  api: Client;
  onClose: () => void;
  onSaved: () => void;
  onOpenRoom: (id: string) => void;
};
const modes = [
  { id: "adaptive", name: "按需运行" },
  { id: "always", name: "常驻" },
];
const passwordLabels = { show: "显示密钥", hide: "隐藏密钥" };

function OneTime({ result, onClose }: { result: Result; onClose: () => void }) {
  const title = result.callback ? "WorkTool 回调地址" : "访问密钥";
  const [copied, setCopied] = useState("");
  const value = result.callback || result.token!;
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied("已复制");
    } catch {
      (document.querySelector("#onetime") as HTMLTextAreaElement)?.select();
      setCopied("已选中，请手动复制");
    }
  }
  return (
    <Modal
      title={title}
      open
      footer={null}
      closable={false}
      maskClosable={false}
      width={460}
    >
      <div id="modal" className="fields">
        <Alert
          title="仅显示一次"
          description="请立即复制并妥善保管，勿粘贴到群聊或日志。"
          type="warning"
        />
        <TextArea
          id="onetime"
          aria-label={title}
          value={value}
          readOnly
          rows={3}
          spellCheck={false}
        />
        <div className="form-buttons">
          <Button icon={copied ? Check : Copy} onClick={copy}>
            {copied || "复制"}
          </Button>
          <Button variant="primary" onClick={onClose}>
            已保存
          </Button>
        </div>
      </div>
    </Modal>
  );
}

export function Editor({
  request: r,
  state,
  api,
  onClose,
  onSaved,
  onOpenRoom,
}: Props) {
  const preselected =
    r.kind === "rooms"
      ? (r.channel?.tenant_id ??
        state.channels.find((c) => c.kind === "worktool")?.tenant_id)
      : r.kind === "profiles"
        ? r.source?.tenant_id
        : r.kind === "providers"
          ? (r.source?.tenant_id ?? r.tenantId)
          : undefined;
  const [tenant, setTenant] = useState(preselected ?? state.tenants[0]?.id);
  const [result, setResult] = useState<Result>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [drafting, setDrafting] = useState(false);
  const [channelKind, setChannelKind] = useState("worktool");
  const lock = useRef(false);
  if (r.kind === "skills")
    return (
      <SkillDialog
        source={r.source}
        inspect={r.inspect}
        state={state}
        api={api}
        onSaved={onSaved}
        onClose={onClose}
      />
    );
  if (result) return <OneTime result={result} onClose={onClose} />;
  const scoped = (
    <Choice
      name="tenant_id"
      label="租户"
      options={state.tenants}
      initial={tenant}
      onChange={setTenant}
    />
  );
  const tenantLabel = (
    <small>租户 · {state.tenants.find((t) => t.id === tenant)?.name}</small>
  );
  const channels = state.channels.filter(
    (c) => c.tenant_id === tenant && c.kind === "worktool",
  );
  const channelPicker = (
    <Segmented
      block
      disabled={busy}
      value={channelKind}
      onChange={setChannelKind}
      options={[
        { value: "worktool", label: "WorkTool 群聊" },
        { value: "ilink", label: "微信 iLink" },
      ]}
    />
  );
  const mode = (initial = "adaptive") => (
    <Choice name="mode" label="运行方式" options={modes} initial={initial} />
  );
  const profile = (id: string, pid?: string) => (
    <Choice
      key={"profile-" + id}
      name="profile_id"
      label="Agent 模板"
      options={state.profiles.filter((p) => p.tenant_id === id)}
      initial={pid}
    />
  );
  if (
    r.kind === "reconnect" ||
    (r.kind === "channels" && channelKind === "ilink")
  ) {
    return (
      <ILinkLogin
        channel={r.kind === "reconnect" ? r.channel : undefined}
        state={state}
        api={api}
        onClose={onClose}
        onSaved={onSaved}
        onOpenRoom={onOpenRoom}
        picker={channelPicker}
        tenant={tenant}
        onTenant={setTenant}
      />
    );
  }
  let title: string;
  let fields: ReactNode = null;
  let note = "";
  let action = "保存";
  let danger = false;
  switch (r.kind) {
    case "tenants":
      title = titles.tenants;
      fields = (
        <>
          <Input
            required
            label="租户名称"
            name="name"
            maxLength={256}
            placeholder="例如，青苔阅读室"
          />
          <InputPassword
            name="model_key"
            label="OpenAI API Key（选填）"
            placeholder="可以稍后配置"
            autoComplete="off"
            visibilityToggleLabels={passwordLabels}
          />
        </>
      );
      note =
        "填写 OpenAI 密钥可创建默认服务。使用自定义地址时请留空，稍后在模型服务中添加。";
      break;
    case "nodes":
      title = titles.nodes;
      fields = (
        <>
          <Input
            required
            label="节点名称"
            name="name"
            placeholder="例如，docker-east"
          />
          <Input
            type="number"
            required
            min={1}
            max={500}
            name="capacity"
            label="最多运行容器数"
            defaultValue="16"
          />
        </>
      );
      note = "节点密钥只显示一次，请在受信任的 Docker 或 Kiri 主机上配置。";
      break;
    case "channels":
      title = titles.channels;
      fields = (
        <>
          {channelPicker}
          {scoped}
          <Input
            required
            name="name"
            label="机器人名称"
            placeholder="用于控制台识别"
          />
          <Input
            required
            name="bot_name"
            label="企业微信中的机器人昵称"
            placeholder="用于过滤自身消息"
          />
          <InputPassword
            required
            name="robot_id"
            label="WorkTool Robot ID"
            placeholder="机器人接入凭据"
            autoComplete="off"
            visibilityToggleLabels={passwordLabels}
          />
        </>
      );
      note = "保存后请在 WorkTool 填入专属回调地址，开启接收新消息。";
      break;
    case "disconnect":
      title = "断开微信 iLink";
      action = "确认断开";
      danger = true;
      fields = <strong className="subject">{r.channel.name}</strong>;
      note =
        "将停止本地收发、暂停私聊并切回预览。历史记录和设置会保留。若微信仍显示已绑定，请按微信端提示解除。恢复连接时需使用原微信重新扫码。";
      break;
    case "profiles":
      title = r.edit ? "编辑模板" : r.source ? "复制为新模板" : titles.profiles;
      fields = (
        <>
          {r.source ? tenantLabel : scoped}
          <Input
            required
            name="name"
            label="模板名称"
            defaultValue={
              r.source ? r.source.name + (r.edit ? "" : " 副本") : ""
            }
            maxLength={256}
            placeholder="例如，摄影群友"
          />
          <ProfileFields
            onBusy={setDrafting}
            api={api}
            key={tenant}
            tenant={tenant}
            state={state}
            source={r.source}
          />
        </>
      );
      if (r.edit) {
        const used = state.rooms.filter(
          (room) => room.profile_id === r.source?.id,
        ).length;
        if (used)
          note =
            "将更新 " + used + " 个会话，保留历史，终止当前轮次并切回预览。";
      }
      break;
    case "system":
      title = state.system_model ? "编辑系统模型" : "配置系统模型";
      fields = (
        <>
          <ProviderFields
            tenant=""
            api={api}
            source={
              state.system_model
                ? {
                    ...state.system_model,
                    ready: true,
                    id: "system",
                    tenant_id: "",
                    is_default: true,
                  }
                : undefined
            }
            listing={state.model_listing}
          />
          <AssistantAccess model={state.system_model} />
        </>
      );
      note =
        "仅供代填使用。请使用支持 Responses 和结构化输出的模型。配置完成后，点击代填才会产生模型请求。";
      break;
    case "removeSystem":
      title = "移除系统模型";
      action = "确认移除";
      danger = true;
      note =
        "删除平台代填密钥并停用 AI 代填。会话使用的模型服务和已有模板会保留。";
      break;
    case "providers":
      title = r.copy
        ? "复制模型服务"
        : r.source
          ? "编辑模型服务"
          : titles.providers;
      fields = (
        <>
          {r.source || r.tenantId ? tenantLabel : scoped}
          <ProviderFields
            key={tenant}
            tenant={tenant}
            api={api}
            source={r.source}
            copy={r.copy}
            listing={state.model_listing}
          />
        </>
      );
      note =
        r.source && !r.copy
          ? "更改地址、模型、速度或推理强度会让关联会话切回预览。只轮换密钥不会中断会话。"
          : "仅支持 Responses 流式接口。首条连接会成为该租户的默认服务。";
      break;
    case "activate":
      title = "切换默认服务";
      action = "确认切换";
      fields = (
        <strong className="subject">
          {r.source.name} · {r.source.model}
        </strong>
      );
      note =
        "跟随默认服务的会话将结束当前轮次并切回预览，保留聊天历史。新服务会收到后续请求和历史上下文，固定到其他服务的模板不受影响。";
      break;
    case "removeSkill":
    case "removeProvider":
      title = r.kind === "removeSkill" ? "卸载 Skill" : "删除模型服务";
      action = r.kind === "removeSkill" ? "确认卸载" : "确认删除";
      fields = <strong className="subject">{r.source.name}</strong>;
      note = "此操作无法撤销。正在使用的配置需要先解除绑定。";
      danger = true;
      break;
    case "forget":
      title = "删除偏好";
      action = "确认删除";
      danger = true;
      note =
        "将删除「" +
        r.sender +
        "」在此会话中的偏好摘录。原有消息和 Codex 会话历史会保留。";
      break;
    case "rooms":
      title = titles.rooms;
      fields = (
        <>
          {scoped}
          <Choice
            key={tenant}
            name="channel_id"
            label="机器人"
            options={channels}
            initial={r.channel?.tenant_id === tenant ? r.channel.id : undefined}
          />
          <Input
            required
            name="group_name"
            label="群名称"
            placeholder="与回调 groupName 完全一致"
            maxLength={256}
          />
          <Input
            name="remark"
            label="群备注（选填）"
            placeholder="与 groupRemark 完全一致"
            maxLength={256}
          />
          <div className="field-pair">
            <Choice
              name="room_type"
              label="群类型"
              options={[
                { id: "1", name: "外部群" },
                { id: "3", name: "内部群" },
              ]}
            />
            {profile(tenant)}
          </div>
          <div className={state.admin ? "field-pair" : ""}>
            {state.admin && (
              <Choice
                name="node_id"
                label="计算节点"
                options={[{ id: "later", name: "稍后分配" }, ...state.nodes]}
              />
            )}
            {mode()}
          </div>
          <RoomFields api={api} state={state} onBusy={setDrafting} />
        </>
      );
      note = channels.length
        ? "绑定后保持暂停，仍然收件。请核对群名、备注和节点后再启用。"
        : "微信私聊在扫码后自动创建。请先为该租户接入 WorkTool 再绑定群。";
      break;
    case "config":
      title = "会话配置";
      fields = (
        <>
          {profile(r.room.tenant_id, r.room.profile_id)}
          {state.admin && (
            <Choice
              name="node_id"
              label="计算节点"
              options={
                r.room.node_id
                  ? state.nodes
                  : [{ id: "later", name: "稍后分配" }, ...state.nodes]
              }
              disabled={!!r.room.thread_id}
              initial={r.room.node_id}
            />
          )}
          {mode(r.room.mode)}
          <RoomFields
            api={api}
            state={state}
            onBusy={setDrafting}
            room={r.room}
          />
        </>
      );
      note =
        "保存后重建运行环境并保留原会话。当前轮次将中止，更换模板、身份或记忆开关后需要重新授权实发。";
      break;
    case "quota":
      title = "租户请求上限";
      fields = (
        <Input
          required
          name="request_limit"
          label="每个 UTC 日的模型请求次数"
          type="number"
          min={0}
          max={10000000}
          defaultValue={String(r.tenant.request_limit)}
        />
      );
      note =
        "0 表示不限。一次对话可能包含多次模型请求。达到上限后暂停处理，解除后请在会话内重试。";
      break;
    case "rotate":
      title = r.resource === "channels" ? "重置回调地址" : "轮换密钥";
      action = "确认轮换";
      danger = true;
      note =
        "「" + r.target.name + "」的旧凭据会立即失效。请及时更新对应的配置。";
      break;
    case "note":
      title = "追加内部指令";
      action = "加入收件箱";
      fields = (
        <TextArea
          name="text"
          label={
            r.room.room_type === 2
              ? "给私聊 Codex 的指令"
              : "给本群 Codex 的指令"
          }
          required
          rows={5}
          maxLength={4000}
          placeholder="补充背景，或说明希望 Codex 何时跟进"
        />
      );
      note =
        r.room.room_type === 2
          ? "指令仅供 Codex 参考，不能单独触发微信实发。"
          : "指令不会直接转发到群。已获实发授权的会话可能根据指令主动发言。";
      break;
    case "enable":
      action = title = r.room.fault ? "重试会话" : "启用会话";
      danger = r.room.live && state.live_allowed;
      note =
        "将处理待收件 " +
        r.room.pending +
        " 条。" +
        (danger
          ? "历史消息仅预览，授权后新消息允许实际发送。"
          : "当前仅生成预览。使用真实模型可能产生费用。");
      break;
    case "disable":
      action = title = "暂停会话";
      note =
        "会话和工作目录会保留。通道在线时继续收件，已提交到" +
        (r.room.room_type === 2 ? "微信" : " WorkTool ") +
        "的消息无法撤回。";
      break;
    case "live":
      danger = !r.room.live;
      action = title = danger ? "授权实发" : "切回预览";
      note =
        r.room.room_type === 2
          ? danger
            ? "发送目标是本人扫码绑定的微信。会话启用并授权后，平台只允许回复新收到的、未超过 30 分钟且上下文有效的私聊消息。内部指令和提醒不能单独触发实发。"
            : "已提交到微信的消息无法撤回。"
          : danger
            ? "请确认机器人不会命中同名对象。仅启用且授权后收到的新消息允许实发。"
            : "已提交到 WorkTool 的消息无法撤回。";
      if (danger)
        fields = (
          <Input
            label={"输入发送目标「" + r.room.target + "」确认"}
            name="target"
            required
            autoComplete="off"
          />
        );
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (lock.current || drafting) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      const data: Record<string, string | number | boolean | string[]> =
        Object.fromEntries(
          [...new FormData(event.currentTarget)].map(([k, v]) => [
            k,
            String(v),
          ]),
        );
      for (const name of ["capacity", "request_limit", "room_type"])
        if (name in data) data[name] = Number(data[name]);
      if (data.node_id === "later") delete data.node_id;
      if (data.provider_id === "inherit") data.provider_id = "";
      if (typeof data.skill_ids === "string")
        data.skill_ids = JSON.parse(data.skill_ids);
      for (const k of ["remember", "enabled", "tenant_access"])
        if (k in data) data[k] = data[k] === "true";
      let response: Result;
      if (r.kind === "system")
        response = await api("/api/system-model", "POST", data);
      else if (r.kind === "disconnect")
        response = await api(
          "/api/ilink/channels/" + r.channel.id + "/disconnect",
          "POST",
          {},
        );
      else if (r.kind === "removeSystem")
        response = await api("/api/system-model", "DELETE");
      else if (r.kind === "activate")
        response = await api(
          "/api/providers/" + r.source.id + "/default",
          "POST",
          {},
        );
      else if (r.kind === "removeProvider" || r.kind === "removeSkill")
        response = await api(
          "/api/" +
            (r.kind === "removeProvider" ? "providers" : "skills") +
            "/" +
            r.source.id,
          "DELETE",
        );
      else if (
        (r.kind === "profiles" || r.kind === "providers") &&
        r.source &&
        (r.kind === "profiles" ? r.edit : !r.copy)
      )
        response = await api(
          "/api/" + r.kind + "/" + r.source.id,
          "PATCH",
          data,
        );
      else if ("room" in r) {
        const path = "/api/rooms/" + r.room.id;
        if (r.kind === "live" && !r.room.live && data.target !== r.room.target)
          throw Error("发送目标不匹配");
        if (r.kind === "forget")
          response = await api(path + "/forget", "POST", { sender: r.sender });
        else if (r.kind === "note")
          response = await api(path + "/note", "POST", data);
        else
          response = await api(
            path,
            "PATCH",
            r.kind === "config"
              ? data
              : r.kind === "live"
                ? { live: !r.room.live }
                : { enabled: r.kind === "enable" },
          );
      } else if (r.kind === "rotate") {
        response = await api(
          "/api/rotate/" + r.resource + "/" + r.target.id,
          "POST",
          {},
        );
      } else if ("tenant" in r) {
        response = await api(
          "/api/tenants/" + r.tenant.id + "/" + "limit",
          "POST",
          data,
        );
      } else {
        if (r.kind === "providers" || r.kind === "profiles")
          data.tenant_id = tenant;
        response = await api("/api/" + r.kind, "POST", data);
      }
      if (response.token || response.callback) setResult(response);
      else {
        onClose();
        toast.success("操作已保存");
      }
      onSaved();
    } catch (e) {
      setError(errorText(e));
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  const subject =
    "room" in r ? r.room.group_name : "tenant" in r ? r.tenant.name : "";
  return (
    <Modal
      title={title}
      open
      width={
        r.kind === "profiles"
          ? 620
          : r.kind === "providers" || r.kind === "system"
            ? 560
            : 486
      }
      maskClosable={false}
      footer={null}
      closable={!busy}
      onCancel={() => {
        if (!busy) onClose();
      }}
    >
      <form className="fields" id="modal" onSubmit={submit} autoComplete="off">
        {subject && <strong className="subject">{subject}</strong>}
        {fields}
        {note &&
          (danger ? (
            <Alert type="warning" title={note} />
          ) : (
            <p className="form-tip">{note}</p>
          ))}
        {error && (
          <div role="alert">
            <Alert type="error" title={error} />
          </div>
        )}
        <div className="form-buttons">
          <Button disabled={busy} onClick={onClose}>
            取消
          </Button>
          <Button
            htmlType="submit"
            variant={danger ? "destructive" : "primary"}
            loading={busy}
            disabled={drafting || (r.kind === "rooms" && !channels.length)}
          >
            {action}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
