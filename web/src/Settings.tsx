import { DraftBar } from "./Assistant";
import {
  Alert,
  Button,
  Checkbox,
  Input,
  InputPassword,
  Select,
  Segmented,
  TextArea,
} from "@lobehub/ui";
import { ListFilter, Zap } from "lucide-react";
import { useState } from "react";
import {
  effortNames,
  speedNames,
  errorText,
  type Profile,
  type Room,
  type Client,
  type Snapshot,
  type Provider,
  type Named,
} from "./domain";

export function Choice({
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

const openAI = "https://api.openai.com/v1";
const tuningChoices = (labels: Record<string, string>, inherit: boolean) =>
  Object.entries(labels)
    .filter(([id]) => inherit || id !== "inherit")
    .map(([id, name]) => ({ id, name }));

function TuningFields({
  source,
  inherit = false,
}: {
  source?: Provider | Profile;
  inherit?: boolean;
}) {
  const start = inherit ? "inherit" : "auto";
  const [speed, setSpeed] = useState(source?.speed ?? start);
  return (
    <>
      <div className="field-pair settings-tuning">
        <Choice
          name="effort"
          label="推理强度"
          initial={source?.effort ?? start}
          options={tuningChoices(effortNames, inherit)}
        />
        {inherit ? (
          <Choice
            name="speed"
            label="服务速度"
            initial={speed}
            options={tuningChoices(speedNames, true)}
            onChange={setSpeed}
          />
        ) : (
          <div className="speed-field">
            <span>服务速度</span>
            <input type="hidden" name="speed" value={speed} />
            <Segmented
              block
              value={speed}
              onChange={setSpeed}
              options={[
                { label: "自动", value: "auto" },
                { label: "标准", value: "default" },
                { label: "Fast", value: "fast", icon: <Zap size={13} /> },
              ]}
            />
          </div>
        )}
      </div>
      {speed === "fast" ? (
        <Alert
          type="warning"
          title="Fast 可能产生额外费用。请确认模型服务支持该档位。"
        />
      ) : (
        !inherit && (
          <small>
            自动沿用服务端速度，标准会明确关闭 Fast。推理强度可独立设置。
          </small>
        )
      )}
    </>
  );
}

export function ProviderFields({
  source,
  copy,
  tenant,
  api,
  listing,
}: {
  source?: Provider;
  copy?: boolean;
  tenant: string;
  api: Client;
  listing: boolean;
}) {
  const [base, setBase] = useState(source?.base_url ?? openAI);
  const saved = source?.ready && !copy;
  const changed = saved && source.base_url !== base.trim().replace(/\/+$/, "");
  const [revision, setRevision] = useState(0);
  return (
    <>
      <Input
        label="服务名称"
        placeholder="例如，工作室网关"
        name="name"
        required
        maxLength={256}
        defaultValue={
          source
            ? source.name + (copy ? " 副本" : "")
            : tenant
              ? ""
              : "平台代填"
        }
      />
      <Input
        label="Base URL"
        name="base_url"
        type="url"
        required
        autoComplete="off"
        spellCheck={false}
        maxLength={512}
        value={base}
        placeholder={openAI}
        onChange={(e) => {
          setBase(e.target.value);
          setRevision((v) => v + 1);
        }}
      />
      <InputPassword
        name="api_key"
        required={!saved || !!changed}
        label="API Key"
        autoComplete="off"
        maxLength={2048}
        placeholder={
          changed
            ? "地址已更改，请重新填写密钥"
            : saved
              ? "已保存，留空保持不变"
              : "输入此服务的密钥"
        }
        onChange={() => setRevision((v) => v + 1)}
        visibilityToggleLabels={{ show: "显示密钥", hide: "隐藏密钥" }}
      />
      <ModelEntry
        api={api}
        tenant={tenant}
        listing={listing}
        source={copy ? undefined : source}
        initial={source?.model ?? "gpt-5.4"}
        base={base}
        revision={revision}
      />
      <TuningFields source={source} />
    </>
  );
}

function ModelEntry({
  api,
  tenant,
  source,
  base,
  listing,
  override = false,
  initial,
  revision = 0,
}: {
  api: Client;
  tenant: string;
  source?: Provider;
  base?: string;
  listing: boolean;
  override?: boolean;
  initial: string;
  revision?: number;
}) {
  const [model, setModel] = useState(initial);
  const [items, setItems] = useState<string[]>([]);
  const [loadedFor, setLoadedFor] = useState("");
  const requestId = JSON.stringify([source?.id, revision]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const saved = source?.ready;
  const changed =
    saved && base && source.base_url !== base.trim().replace(/\/+$/, "");
  async function load(form: HTMLFormElement | null) {
    if (!form || loading) return;
    setLoadedFor(requestId);
    setLoading(true);
    setItems([]);
    setError("");
    try {
      const key = String(new FormData(form).get("api_key") ?? "").trim();
      if (!key && (!saved || changed))
        throw Error("请填写这条连接的 API Key。");
      const res = await api<{ models: string[] }>(
        tenant ? "/api/providers/models" : "/api/system-model/models",
        "POST",
        {
          tenant_id: tenant,
          id: source?.id,
          base_url: base,
          api_key: key,
        },
      );
      setItems(res.models);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoading(false);
    }
  }
  return (
    <>
      <div className="model-entry">
        <Input
          label={override ? "覆盖模型 ID（选填）" : "模型 ID"}
          name="model"
          required={!override}
          maxLength={160}
          value={model}
          autoComplete="off"
          onChange={(e) => setModel(e.target.value)}
          placeholder={override ? "留空跟随服务" : "手动输入或从列表选择"}
        />
        <Button
          icon={ListFilter}
          loading={loading}
          disabled={!listing || (override && !source?.ready)}
          onClick={(e) => void load(e.currentTarget.closest("form"))}
        >
          获取模型
        </Button>
      </div>
      {!listing && <small>临时预览不连接外部服务，可手动填写模型 ID。</small>}
      {error && loadedFor === requestId && (
        <div role="alert">
          <Alert type="warning" title={error} />
        </div>
      )}
      {!!items.length && loadedFor === requestId && (
        <div className="choice">
          <Select
            label={"可用模型 · " + items.length}
            placeholder="选择模型"
            options={items.map((value) => ({ value, label: value }))}
            value={items.includes(model) ? model : null}
            onChange={(v) => {
              if (typeof v === "string") setModel(v);
            }}
          />
        </div>
      )}
    </>
  );
}

const presets = [
  {
    name: "安静旁听",
    identity:
      "你是话少但细心的 AI 群友。喜欢捕捉大家容易错过的细节，语气平和，偶尔有点冷幽默。",
    style: "有人在认真聊时先听。有明确想法时接其中一句，没什么想说的就潜水。",
  },
  {
    name: "爱接梗",
    identity:
      "你是随和的 AI 群友阿禾。对摄影、电影和日常趣事感兴趣，喜欢轻松的双关和短句。",
    style:
      "听懂梗再接。几个话题同时进行时，挑喜欢的一个就好。遇到认真的问题收起玩笑，别人正在聊得开心时别抢话。",
  },
  {
    name: "项目搭档",
    identity:
      "你是群里的 AI 项目搭档，熟悉开发协作。直率、好奇，喜欢把复杂问题讲简单。",
    style:
      "能补上决定性的细节再插话。事情已经说清楚就不用重复。不替别人做承诺。",
  },
];
export function ProfileFields({
  onBusy,
  api,
  source,
  state,
  tenant,
}: {
  source?: Profile;
  onBusy: (value: boolean) => void;
  api: Client;
  state: Snapshot;
  tenant: string;
}) {
  const [tab, setTab] = useState("identity");
  const [identity, setIdentity] = useState(source?.identity_text ?? "");
  const [style, setStyle] = useState(
    source?.instructions ??
      "按群里的上下文挑选想接的话题，可以主动插话，也可以安静旁听。",
  );
  const [provider, setProvider] = useState(source?.provider_id ?? "inherit");
  const [skills, setSkills] = useState<string[]>(source?.skill_ids ?? []);
  const library = state.skills.filter((item) => item.tenant_id === tenant);
  const services = state.providers.filter((item) => item.tenant_id === tenant);
  const current = services.find((p) =>
    provider === "inherit" ? p.is_default : p.id === provider,
  );
  return (
    <>
      <Segmented
        block
        value={tab}
        onChange={(v) => {
          if (style.trim() || v === "identity") setTab(v);
        }}
        options={[
          { label: "身份与发言", value: "identity" },
          { label: "模型与速度", value: "model" },
          { label: "Skills", value: "skills" },
        ]}
      />
      <section className="fields" hidden={tab !== "identity"}>
        <div className="preset-line">
          <small>填入示例</small>
          {presets.map((p) => (
            <Button
              key={p.name}
              size="small"
              onClick={() => {
                setIdentity(p.identity);
                setStyle(p.style);
              }}
            >
              {p.name}
            </Button>
          ))}
        </div>
        <DraftBar
          api={api}
          state={state}
          onBusy={onBusy}
          values={{ identity_text: identity, instructions: style }}
          onApply={(v) => {
            if (v.identity_text !== undefined) setIdentity(v.identity_text);
            if (v.instructions !== undefined) setStyle(v.instructions);
          }}
        />
        <TextArea
          label="身份设定"
          name="identity_text"
          rows={4}
          maxLength={4000}
          value={identity}
          onChange={(e) => setIdentity(e.target.value)}
          placeholder="怎么称呼你？你对什么感兴趣？说话有什么习惯？"
        />
        <TextArea
          required
          name="instructions"
          label="行为说明"
          value={style}
          onChange={(e) => setStyle(e.target.value)}
          rows={4}
          maxLength={8000}
          placeholder="什么时候接话，什么时候潜水"
        />
        {!style.trim() && (
          <small>
            {state.draft_enabled
              ? "可以先在身份设定里写几个词，再点「AI 代填」补全行为。"
              : "请填写行为说明后再继续。"}
          </small>
        )}
        <small>
          一个模板可以给多个会话使用。在会话配置里还能单独补充身份。
        </small>
      </section>
      <section className="fields" hidden={tab !== "model"}>
        <Choice
          name="provider_id"
          label="模型服务"
          initial={provider}
          options={[{ id: "inherit", name: "跟随租户默认服务" }, ...services]}
          onChange={setProvider}
        />
        {current ? (
          <div className="settings-meta">
            <strong>{current.name}</strong>
            <p>
              {current.model} · {speedNames[current.speed]} · 推理强度{" "}
              {effortNames[current.effort]}
            </p>
          </div>
        ) : (
          <Alert type="info" title="请在启用会话前添加模型服务。" />
        )}
        <ModelEntry
          api={api}
          source={current}
          tenant={tenant}
          listing={state.model_listing}
          override
          initial={source?.model ?? ""}
        />
        <TuningFields source={source} inherit />
      </section>
      <section className="fields" hidden={tab !== "skills"}>
        <div className="spread">
          <strong>room-chat</strong>
          <small>内置 · 始终开启</small>
        </div>
        <strong>已安装的 Skill · 已选 {skills.length} / 8</strong>
        <input type="hidden" name="skill_ids" value={JSON.stringify(skills)} />
        {library.length ? (
          <div className="skill-checks">
            {library.map((item) => (
              <div key={item.id}>
                <Checkbox
                  checked={skills.includes(item.id)}
                  disabled={skills.length >= 8 && !skills.includes(item.id)}
                  onChange={(v) =>
                    setSkills((prev) =>
                      v
                        ? [...prev, item.id]
                        : prev.filter((t) => t !== item.id),
                    )
                  }
                >
                  {item.name}
                </Checkbox>
                <small>{item.description}</small>
              </div>
            ))}
          </div>
        ) : (
          <small>
            当前租户还没有安装 Skill。可先在 Skill
            库导入文件，也可以在下方直接填写。
          </small>
        )}
        <TextArea
          name="skill"
          label="业务 Skill（选填）"
          defaultValue={source?.skill}
          placeholder="仅作用于这个模板的补充资料和发言规则。不要填密钥。"
          rows={4}
          maxLength={16000}
        />
        <small>
          选中的 Skill
          会随每轮消息加载，参考资料按需读取。移除后不会清除既有聊天历史。
        </small>
      </section>
    </>
  );
}

export function RoomFields({
  room,
  api,
  state,
  onBusy,
}: {
  room?: Room;
  api: Client;
  state: Snapshot;
  onBusy: (value: boolean) => void;
}) {
  const [note, setNote] = useState(room?.identity_text ?? "");
  const [remember, setRemember] = useState(room?.remember ?? false);
  const direct = room?.room_type === 2;
  return (
    <>
      <TextArea
        label={direct ? "私聊补充设定（选填）" : "本群补充设定（选填）"}
        name="identity_text"
        value={note}
        onChange={(e) => setNote(e.target.value)}
        rows={3}
        maxLength={4000}
        placeholder={
          direct
            ? "例如，叫我小满，谈到摄影时多举实例。"
            : "例如，在本群叫阿南，大家聊到摄影时可以主动接话。"
        }
      />
      <DraftBar
        api={api}
        state={state}
        onBusy={onBusy}
        values={{ room_identity: note }}
        direct={direct}
        onApply={(v) => setNote(v.room_identity ?? "")}
      />
      <div className="memory-field">
        <Checkbox checked={remember} onChange={setRemember}>
          {direct ? "记住我的称呼和兴趣" : "记住本群成员的称呼和兴趣"}
        </Checkbox>
        <input type="hidden" name="remember" value={String(remember)} />
        <small>
          {direct ? "只在此私聊中使用。" : "仅按本群昵称匹配，可能重名。"}
          原文摘录保留 30 天。关闭会删除偏好，不影响历史消息。
        </small>
      </div>
    </>
  );
}
