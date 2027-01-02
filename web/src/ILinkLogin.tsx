import { Alert, Button, Input, Modal, toast } from "@lobehub/ui";
import { CheckCircle2, QrCode, ScanLine } from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import {
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import { Choice } from "./Settings";
import {
  ApiError,
  errorText,
  time,
  type Channel,
  type Client,
  type Snapshot,
} from "./domain";

type Login = {
  id: string;
  status:
    | "wait"
    | "scanned"
    | "need_verifycode"
    | "confirmed"
    | "expired"
    | "blocked"
    | "failed";
  expires_at: number;
  error?: string;
  room_id: string | null;
};

type Props = {
  channel?: Channel;
  api: Client;
  state: Snapshot;
  tenant: string;
  onTenant: (id: string) => void;
  picker: ReactNode;
  onSaved: () => void;
  onOpenRoom: (id: string) => void;
  onClose: () => void;
};

const loginPath = "/api/ilink/logins";
const ended = {
  expired: "二维码已过期",
  blocked: "微信已停止本次验证",
  failed: "未能完成微信绑定",
};

export function ILinkLogin({
  api,
  state,
  channel,
  tenant,
  onTenant,
  picker,
  onClose,
  onSaved,
  onOpenRoom,
}: Props) {
  const [login, setLogin] = useState<Login>();
  const [qr, setQr] = useState("");
  const [error, setError] = useState("");
  const [pollError, setPollError] = useState(false);
  const [busy, setBusy] = useState(false);
  const working = useRef(false);
  const fields = useRef<Record<string, string>>({});
  const poll = useRef<AbortController | null>(null);
  const profiles = state.profiles.filter((p) => p.tenant_id === tenant);
  const pending =
    login && ["wait", "scanned", "need_verifycode"].includes(login.status);
  const verify = login?.status === "need_verifycode";
  const connected = login?.status === "confirmed";
  const path = loginPath + "/" + encodeURIComponent(login?.id ?? "");

  function update(next: Login) {
    setLogin(next);
    if (next.status !== "wait") setQr("");
    if (next.status !== login?.status) setError("");
    if (next.status === "confirmed") onSaved();
  }

  useEffect(() => {
    if (!login || !pending || busy || pollError) return;
    // Poll serially. Verifying or cancelling invalidates any older response.
    const controller = new AbortController();
    poll.current = controller;
    const timer = setTimeout(async () => {
      try {
        const next = await api<Login>(
          path,
          "GET",
          undefined,
          AbortSignal.any([controller.signal, AbortSignal.timeout(12000)]),
        );
        if (!controller.signal.aborted) update(next);
      } catch (e) {
        if (controller.signal.aborted) return;
        if (e instanceof ApiError && e.status === 404)
          update({ ...login, status: "expired", error: "" });
        else setPollError(true);
      }
    }, 2000);
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [api, login, path, pending, busy, pollError]);

  async function perform(task: () => Promise<void>) {
    if (working.current) return;
    working.current = true;
    poll.current?.abort();
    setBusy(true);
    setError("");
    try {
      await task();
    } catch (e) {
      setError(errorText(e));
    } finally {
      working.current = false;
      setBusy(false);
    }
  }

  function cancel() {
    if (working.current) return;
    if (!pending) return onClose();
    void perform(async () => {
      try {
        await api(path, "DELETE", {}, AbortSignal.timeout(12000));
      } catch (e) {
        if (e instanceof ApiError && e.status === 409)
          toast.warning("已完成绑定，可在机器人接入中断开。");
        else if (!(e instanceof ApiError && e.status === 404))
          toast.warning(
            "无法确认扫码是否已取消。请勿在微信继续确认，稍后刷新查看连接状态。",
          );
      }
      onSaved();
      onClose();
    });
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!state.ilink_allowed || connected || working.current || pollError)
      return;
    const data = new FormData(event.currentTarget);
    if (verify) {
      const code = String(data.get("code") ?? "");
      if (!/^[0-9]{1,32}$/.test(code))
        return setError("请输入微信显示的数字验证码。");
      event.currentTarget.reset();
      void perform(async () => {
        update(
          await api<Login>(
            path + "/verify",
            "POST",
            { code },
            AbortSignal.timeout(12000),
          ),
        );
      });
      return;
    }
    if (pending) return;
    if (!login) {
      fields.current = channel
        ? { tenant_id: channel.tenant_id, channel_id: channel.id }
        : Object.fromEntries([...data].map(([k, v]) => [k, String(v)]));
      if (fields.current.node_id === "later") delete fields.current.node_id;
    }
    void perform(async () => {
      const { qr_url, ...next } = await api<Login & { qr_url: string }>(
        loginPath,
        "POST",
        fields.current,
        AbortSignal.timeout(25000),
      );
      if (!qr_url || new TextEncoder().encode(qr_url).length > 2048) {
        await api(
          loginPath + "/" + encodeURIComponent(next.id),
          "DELETE",
          {},
          AbortSignal.timeout(12000),
        );
        throw new Error("二维码内容异常，请重试。");
      }
      setQr(qr_url);
      update(next);
    });
  }

  const name = channel?.name ?? fields.current.name;
  const roomId = login?.room_id;
  return (
    <Modal
      open
      title={channel ? "重新扫码" : login ? "微信 iLink" : "接入机器人"}
      width={486}
      maskClosable={false}
      footer={null}
      onCancel={cancel}
      closable={!busy}
    >
      <form
        className="fields"
        id="modal"
        autoComplete="off"
        onSubmit={submit}
        inert={busy}
      >
        {!channel && !login && picker}
        {!state.ilink_allowed ? (
          <Alert
            type="info"
            title="当前环境未启用微信 iLink"
            description="离线预览不提供扫码登录。请在已启用 iLink 的后台接入。"
          />
        ) : !login ? (
          <>
            {channel ? (
              <>
                <strong className="subject">{channel.name}</strong>
                <p>
                  请使用原微信重新扫码。若微信仍显示已绑定，请按微信端提示解除。重新绑定可能影响已有的
                  ClawBot 连接。原会话和设置会保留。
                </p>
              </>
            ) : (
              <>
                <p className="form-tip">
                  仅本人扫码，连接你与微信 ClawBot
                  的私聊。支持文字回复，图片等媒体仅作提示。不接收群聊，不能群发。重新绑定可能影响已有的
                  ClawBot 连接。
                </p>
                <Choice
                  name="tenant_id"
                  label="租户"
                  options={state.tenants}
                  initial={tenant}
                  onChange={onTenant}
                />
                <Input
                  name="name"
                  label="私聊名称"
                  placeholder="例如，我的微信助手"
                  maxLength={256}
                  required
                />
                <Input
                  name="bot_name"
                  label="机器人昵称"
                  placeholder="用于会话中的身份设定"
                  maxLength={256}
                  required
                />
                <div className={state.admin ? "field-pair" : ""}>
                  <Choice
                    key={tenant}
                    name="profile_id"
                    label="Agent 模板"
                    options={profiles}
                  />
                  {state.admin && (
                    <Choice
                      name="node_id"
                      label="计算节点"
                      options={[
                        { id: "later", name: "稍后分配" },
                        ...state.nodes,
                      ]}
                    />
                  )}
                </div>
              </>
            )}
            <small>
              绑定后即开始接收并保存私信。会话默认暂停、仅预览，暂停时不调用模型。启用后会处理积压消息，但不会补发回复。要停止收信，请断开连接。
            </small>
          </>
        ) : (
          <>
            <strong className="subject">{name}</strong>
            {login.status === "wait" && (
              <div className="ilink-qr">
                <QRCodeSVG
                  value={qr}
                  size={208}
                  marginSize={4}
                  level="M"
                  title="微信 iLink 登录二维码"
                />
                <strong role="status">用本人微信扫一扫</strong>
                <small>
                  有效至 {time(login.expires_at, true)}，请勿转发二维码。
                </small>
              </div>
            )}
            {login.status === "scanned" && (
              <div className="ilink-progress" role="status">
                <ScanLine size={32} />
                <strong>已扫码，请在微信上确认</strong>
              </div>
            )}
            {verify && (
              <>
                <p className="form-tip">
                  请核对手机上的绑定请求，仅输入本次扫码后微信显示的数字。勿将验证码发送给他人。
                </p>
                <Input
                  inputMode="numeric"
                  name="code"
                  autoComplete="off"
                  required
                  label="微信验证码"
                  maxLength={32}
                  pattern="[0-9]{1,32}"
                  placeholder="输入微信显示的数字"
                />
              </>
            )}
            {connected && (
              <Alert
                type="success"
                title="微信私聊已绑定"
                icon={CheckCircle2}
                description="私信已开始接收并保存。会话已暂停，默认仅预览。请确认计算节点和模型设置，启用会话后用绑定的微信发送一条消息。"
              />
            )}
            {(login.status === "expired" ||
              login.status === "blocked" ||
              login.status === "failed") && (
              <Alert
                type="warning"
                title={ended[login.status]}
                description={
                  login.error && login.error !== ended[login.status]
                    ? login.error
                    : "可重新生成二维码，再用本人微信扫码。"
                }
              />
            )}
            {pending && login.error && !error && (
              <Alert type="warning" title={login.error} />
            )}
          </>
        )}
        {error && (
          <div role="alert">
            <Alert type="error" title={error} />
          </div>
        )}
        {pollError && (
          <Alert
            type="warning"
            title="暂时无法查询扫码进度，请检查网络连接。"
          />
        )}
        <div className="form-buttons">
          <Button disabled={busy} onClick={cancel}>
            {connected ? "完成" : pending ? "取消扫码" : "取消"}
          </Button>
          {connected ? (
            roomId && (
              <Button
                variant="primary"
                onClick={() => {
                  onClose();
                  onOpenRoom(roomId);
                }}
              >
                查看私聊
              </Button>
            )
          ) : pollError ? (
            <Button
              variant="primary"
              disabled={busy}
              onClick={() => setPollError(false)}
            >
              重新查询
            </Button>
          ) : (
            state.ilink_allowed &&
            (!pending || verify) && (
              <Button
                htmlType="submit"
                variant="primary"
                icon={!verify ? QrCode : undefined}
                loading={busy}
                disabled={!channel && !profiles.length}
              >
                {verify
                  ? "提交验证码"
                  : login
                    ? "重新生成二维码"
                    : "生成二维码"}
              </Button>
            )
          )}
        </div>
      </form>
    </Modal>
  );
}
