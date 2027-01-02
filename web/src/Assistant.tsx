import { Alert, Button, Checkbox, Input } from "@lobehub/ui";
import { Sparkles, Undo2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import {
  errorText,
  type Client,
  type Snapshot,
  type SystemModel,
} from "./domain";

type Field = "identity_text" | "instructions" | "room_identity";
type Draft = Partial<Record<Field, string>>;
type Target = Field | "both";
export function DraftBar({
  state,
  direct = false,
  api,
  values,
  onApply,
  onBusy,
}: {
  state: Snapshot;
  direct?: boolean;
  api: Client;
  values: Draft;
  onApply: (data: Draft) => void;
  onBusy: (value: boolean) => void;
}) {
  const [pending, setPending] = useState<Target>();
  const [error, setError] = useState("");
  const [undo, setUndo] = useState<{ before: Draft; after: Draft }>();
  const active = useRef<AbortController | undefined>(undefined);
  const current = useRef(values);
  const room = "room_identity" in values;
  useEffect(() => {
    current.current = values;
  }, [values]);
  useEffect(
    () => () => {
      active.current?.abort();
      onBusy(false);
    },
    [onBusy],
  );
  if (!state.draft_enabled) {
    if (!state.admin) return null;
    return (
      <div className="ai-disabled">
        <Sparkles size={14} />
        <small>
          {!state.model_listing
            ? "离线预览未启用 AI 代填。"
            : "在「管理 → 系统模型」启用 AI 代填后，可直接用关键词生成设定。"}
        </small>
      </div>
    );
  }
  function matches(a: Draft, b: Draft) {
    return (Object.keys(a) as Field[]).every((k) => a[k] === b[k]);
  }
  function cancel() {
    active.current?.abort();
    active.current = undefined;
    setPending(undefined);
    onBusy(false);
  }
  async function fill(target: Target) {
    if (active.current) return;
    if (!Object.values(values).some((v) => v?.trim())) {
      setError("请先写几个关键词。");
      return;
    }
    const request = new AbortController();
    active.current = request;
    onBusy(true);
    setPending(target);
    setError("");
    try {
      const { draft } = await api<{ draft: Draft }>(
        "/api/assistant/fill",
        "POST",
        {
          ...values,
          target:
            direct && target === "room_identity" ? "direct_identity" : target,
        },
        request.signal,
      );
      if (request.signal.aborted) return;
      if (!matches(values, current.current)) {
        setError("你刚刚修改了文字，已保留最新输入。");
        return;
      }
      const before: Draft = {};
      for (const k of Object.keys(draft) as Field[]) before[k] = values[k];
      setUndo({ before, after: draft });
      onApply(draft);
    } catch (e) {
      if (!request.signal.aborted) setError(errorText(e));
    } finally {
      if (active.current === request) {
        active.current = undefined;
        setPending(undefined);
        onBusy(false);
      }
    }
  }
  return (
    <div className="ai-controls" data-ai-busy={!!pending}>
      <div className="preset-line">
        <Button
          size="small"
          icon={Sparkles}
          loading={pending === (room ? "room_identity" : "both")}
          disabled={!!pending}
          onClick={() => void fill(room ? "room_identity" : "both")}
        >
          {room ? (direct ? "AI 优化私聊设定" : "AI 优化本群设定") : "AI 代填"}
        </Button>
        {!room && (
          <>
            <Button
              size="small"
              variant="ghost"
              disabled={!!pending}
              loading={pending === "identity_text"}
              onClick={() => void fill("identity_text")}
            >
              只优化身份
            </Button>
            <Button
              size="small"
              variant="ghost"
              disabled={!!pending}
              loading={pending === "instructions"}
              onClick={() => void fill("instructions")}
            >
              只优化行为
            </Button>
          </>
        )}
        {pending ? (
          <Button size="small" onClick={cancel}>
            停止代填
          </Button>
        ) : (
          undo &&
          matches(undo.after, values) && (
            <Button
              size="small"
              icon={Undo2}
              variant="ghost"
              onClick={() => {
                onApply(undo.before);
                setUndo(undefined);
                setError("");
              }}
            >
              撤销代填
            </Button>
          )
        )}
      </div>
      <small role="status">
        {pending
          ? "正在生成，继续编辑会保留你的新文字。"
          : undo && matches(undo.after, values)
            ? "已填入草稿，保存后生效。"
            : room
              ? direct
                ? "只将私聊补充设定发送给系统模型。"
                : "只将本群补充设定发送给系统模型。"
              : "在下方写几个词即可。只将两栏文字发送给系统模型。"}
      </small>
      {error && (
        <div role="alert">
          <Alert type="warning" title={error} />
        </div>
      )}
    </div>
  );
}

export function AssistantAccess({ model }: { model?: SystemModel | null }) {
  const [enabled, setEnabled] = useState(model?.enabled ?? true);
  const [tenants, setTenants] = useState(model?.tenant_access ?? false);
  return (
    <>
      <Input
        label="每日代填请求上限（UTC，0 不限）"
        name="request_limit"
        type="number"
        min={0}
        max={10000000}
        required
        defaultValue={String(model?.request_limit ?? 0)}
      />
      <div className="preset-line">
        <Checkbox checked={enabled} onChange={setEnabled}>
          启用 AI 代填
        </Checkbox>
        <Checkbox checked={tenants} onChange={setTenants}>
          允许租户管理员使用
        </Checkbox>
      </div>
      <input type="hidden" name="enabled" value={String(enabled)} />
      <input type="hidden" name="tenant_access" value={String(tenants)} />
      {tenants && (
        <Alert
          type="warning"
          title="所有租户管理员将共享系统模型的代填额度和费用。"
        />
      )}
    </>
  );
}
