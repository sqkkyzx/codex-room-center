import {
  Alert,
  Button,
  Input,
  InputPassword,
  Modal,
  Select,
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
  type Named,
  type Result,
  type Snapshot,
} from "./domain";

type Props = {
  request: DialogAction;
  state: Snapshot;
  api: Client;
  onClose: () => void;
  onSaved: () => void;
};
const modes = [
  { id: "adaptive", name: "按需运行" },
  { id: "always", name: "常驻" },
];
const passwordLabels = { show: "显示密钥", hide: "隐藏密钥" };

function Choice({
  name,
  label,
  options,
  initial,
  disabled = false,
  onChange,
}: {
  name: string;
  label: string;
  options: Named[];
  initial?: string | null;
  disabled?: boolean;
  onChange?: (id: string) => void;
}) {
  const [value, setValue] = useState(initial ?? options[0]?.id ?? "");
  return (
    <div className="choice" data-choice={name}>
      <Select
        label={label}
        value={value || null}
        placeholder="暂无可用选项"
        disabled={disabled || !options.length}
        options={options.map((o) => ({ label: o.name, value: o.id }))}
        onChange={(v) => {
          if (typeof v === "string") {
            setValue(v);
            onChange?.(v);
          }
        }}
      />
      {!disabled && value && <input type="hidden" name={name} value={value} />}
    </div>
  );
}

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

export function Editor({ request: r, state, api, onClose, onSaved }: Props) {
  const preselected =
    r.kind === "rooms"
      ? r.channel?.tenant_id
      : r.kind === "profiles"
        ? r.source?.tenant_id
        : undefined;
  const [tenant, setTenant] = useState(preselected ?? state.tenants[0]?.id);
  const [result, setResult] = useState<Result>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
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
  const channels = state.channels.filter((c) => c.tenant_id === tenant);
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
      note = "创建后生成租户访问密钥和默认 Agent 模板。";
      break;
    case "nodes":
      title = titles.nodes;
      fields = (
        <>
          <Input
            required
            label="节点名称"
            name="name"
            placeholder="例如，kiri-east"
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
      note = "节点密钥只显示一次，请在受信任的 Kiri 主机上配置。";
      break;
    case "channels":
      title = titles.channels;
      fields = (
        <>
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
    case "profiles":
      title = r.source ? "复制为新模板" : titles.profiles;
      fields = (
        <>
          {scoped}
          <Input
            required
            name="name"
            label="模板名称"
            defaultValue={r.source ? r.source.name + " 副本" : ""}
            placeholder="例如，活动助理"
          />
          <Input
            required
            name="model"
            label="模型"
            defaultValue={r.source?.model ?? "gpt-5.4"}
            maxLength={80}
          />
          <TextArea
            required
            name="instructions"
            label="行为说明"
            defaultValue={r.source?.instructions}
            placeholder="如何称呼自己、什么时候插话"
            rows={3}
            maxLength={8000}
          />
          <TextArea
            name="skill"
            label="业务 Skill（选填）"
            defaultValue={r.source?.skill}
            placeholder="本群可公开的资料，请勿填写密钥或个人隐私"
            rows={4}
            maxLength={16000}
          />
        </>
      );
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
        </>
      );
      note = channels.length
        ? "绑定后保持暂停，仍然收件。请核对群名、备注和节点后再启用。"
        : "请先为该租户接入机器人。";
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
        </>
      );
      note =
        "保存后重建运行环境并保留原会话。当前轮次将中止，更换模板后需要重新授权实发。";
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
    case "model":
      title = "配置模型凭据";
      fields = (
        <InputPassword
          required
          name="model_key"
          label="OpenAI API Key"
          autoComplete="off"
          placeholder="输入新的 API Key"
          visibilityToggleLabels={passwordLabels}
        />
      );
      note = "替换后从下一次模型请求开始生效。";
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
          label="给本群 Codex 的指令"
          required
          rows={5}
          maxLength={4000}
          placeholder="补充背景，或说明希望 Codex 何时跟进"
        />
      );
      note = "指令不会直接转发到群。已获实发授权的会话可能根据指令主动发言。";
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
        "会话和工作目录会保留。新消息继续进入收件箱，已提交到 WorkTool 的消息无法撤回。";
      break;
    case "live":
      danger = !r.room.live;
      action = title = danger ? "授权实发" : "切回预览";
      note = danger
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
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      const data: Record<string, string | number> = Object.fromEntries(
        [...new FormData(event.currentTarget)].map(([k, v]) => [k, String(v)]),
      );
      for (const name of ["capacity", "request_limit", "room_type"])
        if (name in data) data[name] = Number(data[name]);
      if (data.node_id === "later") delete data.node_id;
      let response: Result;
      if ("room" in r) {
        const path = "/api/rooms/" + r.room.id;
        if (r.kind === "live" && !r.room.live && data.target !== r.room.target)
          throw Error("发送目标不匹配");
        if (r.kind === "note")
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
          "/api/tenants/" +
            r.tenant.id +
            "/" +
            (r.kind === "quota" ? "limit" : "model"),
          "POST",
          data,
        );
      } else response = await api("/api/" + r.kind, "POST", data);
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
      width={486}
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
            disabled={r.kind === "rooms" && !channels.length}
          >
            {action}
          </Button>
        </div>
      </form>
    </Modal>
  );
}
