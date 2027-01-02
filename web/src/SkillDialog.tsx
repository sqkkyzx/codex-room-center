import { Alert, Button, Modal, TextArea, Upload, toast } from "@lobehub/ui";
import { FileUp, FileText } from "lucide-react";
import { useState, useEffect } from "react";
import { errorText, type Client, type Skill, type Snapshot } from "./domain";
import { Choice } from "./Settings";

type Source = { content: string } | { zip: string };
type Inspect = {
  name: string;
  description: string;
  content: string;
  docs: Record<string, string>;
};
const example = [
  "---",
  "name: photo-club",
  "description: 当群里聊到胶卷或相机时，交流摄影经验。",
  "---",
  "",
  "先听清大家在聊什么。可以聊一条具体的拍摄技巧，不要臆测没有看到的照片内容。",
].join("\n");
export function SkillDialog({
  source,
  inspect,
  api,
  state,
  onSaved,
  onClose,
}: {
  source?: Skill;
  inspect?: boolean;
  api: Client;
  state: Snapshot;
  onSaved: () => void;
  onClose: () => void;
}) {
  const [tenant, setTenant] = useState(
    source?.tenant_id ?? state.tenants[0]?.id,
  );
  const [text, setText] = useState("");
  const [upload, setUpload] = useState<Source>();
  const [filename, setFilename] = useState("");
  const [preview, setPreview] = useState<Inspect>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const linked = source
    ? state.profiles.filter((p) => p.skill_ids.includes(source.id)).length
    : 0;
  useEffect(() => {
    if (!inspect || !source) return;
    const controller = new AbortController();
    api<Inspect>(
      "/api/skills/" + source.id,
      "GET",
      undefined,
      controller.signal,
    )
      .then(setPreview)
      .catch((e) => {
        if (!controller.signal.aborted) setError(errorText(e));
      });
    return () => controller.abort();
  }, [api, source, inspect]);

  function edit(value: string) {
    setText(value);
    setUpload(undefined);
    setFilename("");
    setPreview(undefined);
    setError("");
  }
  async function load(files: File[]) {
    const file = files[0];
    if (!file) return;
    setBusy(true);
    edit("");
    try {
      if (file.size > 524288) throw Error("文件最大 512 KiB");
      if (file.name.toLowerCase().endsWith(".zip")) {
        const data = new Uint8Array(await file.arrayBuffer());
        let binary = "";
        for (let i = 0; i < data.length; i += 8192)
          binary += String.fromCharCode(...data.subarray(i, i + 8192));
        setUpload({ zip: btoa(binary) });
      } else {
        if (file.size > 65536) throw Error("SKILL.md 最大 64 KiB");
        setText(
          new TextDecoder("utf-8", { fatal: true }).decode(
            await file.arrayBuffer(),
          ),
        );
      }
      setFilename(file.name);
    } catch (err) {
      setError(
        err instanceof TypeError ? "请使用 UTF-8 文本。" : errorText(err),
      );
    } finally {
      setBusy(false);
    }
  }
  async function submit() {
    if (busy) return;
    const data = upload ?? { content: text };
    setBusy(true);
    setError("");
    try {
      if (!preview) {
        const parsed = await api<Inspect>("/api/skills/inspect", "POST", data);
        if (source && parsed.name !== source.name)
          throw Error("请选择与原 Skill 同名的文件。");
        setPreview(parsed);
      } else {
        await api(
          "/api/skills" + (source ? "/" + source.id : ""),
          source ? "PATCH" : "POST",
          { tenant_id: tenant, ...data },
        );
        toast.success(
          source ? "Skill 已更新" : "已安装，可在 Agent 模板中勾选",
        );
        onClose();
        onSaved();
      }
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal
      title={
        inspect ? "Skill 详情" : source ? "更新 " + source.name : "安装 Skill"
      }
      width={570}
      open
      maskClosable={false}
      footer={null}
      onCancel={() => {
        if (!busy) onClose();
      }}
    >
      <div id="modal" className="fields">
        {!source && !preview ? (
          <Choice
            name="tenant_id"
            label="租户"
            options={state.tenants}
            initial={tenant}
            onChange={setTenant}
          />
        ) : (
          <small>
            租户 · {state.tenants.find((t) => t.id === tenant)?.name}
          </small>
        )}
        {preview ? (
          <>
            <div className="settings-meta">
              <strong>{preview.name}</strong>
              <p>{preview.description}</p>
            </div>
            <pre className="skill-read">{preview.content}</pre>
            {Object.entries(preview.docs).map(([path, content]) => (
              <details className="skill-detail" key={path}>
                <summary>{path}</summary>
                <pre className="skill-read">{content}</pre>
              </details>
            ))}
            {!inspect && (
              <Alert
                type={linked ? "warning" : "info"}
                title={
                  linked
                    ? "将更新 " +
                      linked +
                      " 个模板。关联会话将保留历史并切回预览。"
                    : "确认来源可信且内容不含密钥。安装后在 Agent 模板中选择即可生效。"
                }
              />
            )}
          </>
        ) : inspect ? (
          !error && <small>读取中…</small>
        ) : (
          <>
            <div className="preset-line">
              <Upload
                accept=".md,.zip"
                maxCount={1}
                onFiles={load}
                disabled={busy}
              >
                <Button icon={FileUp} disabled={busy}>
                  选择 SKILL.md 或 ZIP
                </Button>
              </Upload>
              {!source && (
                <Button
                  icon={FileText}
                  variant="ghost"
                  disabled={busy}
                  onClick={() => edit(example)}
                >
                  填入示例
                </Button>
              )}
            </div>
            {filename && (
              <div className="spread">
                <span className="truncate">{filename}</span>
                <Button size="small" variant="ghost" onClick={() => edit("")}>
                  移除
                </Button>
              </div>
            )}
            {!upload && (
              <TextArea
                label="或粘贴 SKILL.md 全文"
                value={text}
                rows={9}
                onChange={(e) => edit(e.target.value)}
                spellCheck={false}
                placeholder={example}
              />
            )}
            <small>
              支持 UTF-8 文本。ZIP 内可带 references/ 下的 Markdown、TXT、JSON
              和 CSV。单文件最多 64 KiB，合计 512 KiB。不安装脚本或额外工具。
            </small>
          </>
        )}
        {error && (
          <div role="alert">
            <Alert type="error" title={error} />
          </div>
        )}
        <div className="form-buttons">
          <Button disabled={busy} onClick={onClose}>
            {inspect ? "知道了" : "取消"}
          </Button>
          {!inspect && preview && (
            <Button
              disabled={busy}
              onClick={() => {
                setPreview(undefined);
                setError("");
              }}
            >
              返回修改
            </Button>
          )}
          {!inspect && (
            <Button
              variant="primary"
              loading={busy}
              disabled={!upload && !text.trim()}
              onClick={submit}
            >
              {preview ? (source ? "确认更新" : "确认安装") : "检查内容"}
            </Button>
          )}
        </div>
      </div>
    </Modal>
  );
}
