import {
  ActionIcon,
  Alert,
  Button,
  ConfigProvider,
  InputPassword,
  Select,
  Tag,
  ToastHost,
  toast,
} from "@lobehub/ui";
import {
  AuthLayout,
  AuthThemeSwitch,
  ConsoleBrand,
  ConsoleNav,
  ConsoleShell,
  PageHeader,
  useConsoleShell,
} from "@lobehub/ui/dashboard";
import { zhCn } from "@lobehub/ui/i18n";
import {
  Bot,
  Waypoints,
  Sparkles,
  Puzzle,
  Boxes,
  Building2,
  ChevronRight,
  ContactRound,
  History as HistoryIcon,
  LayoutDashboard,
  LogOut,
  MessagesSquare,
  Sun,
  Moon,
  Monitor,
  Pencil,
  Plus,
  RefreshCw,
  Server,
  ShieldCheck,
  Unplug,
} from "lucide-react";
import { motion } from "motion/react";
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import { createRoot } from "react-dom/client";
import {
  clock,
  createClient,
  descriptions,
  errorText,
  pages,
  titles,
  type Client,
  type Controls,
  type DialogAction,
  type Page,
  type Snapshot,
  type Tenant,
} from "./domain";
import { Dashboard, Directory } from "./pages";
import { Editor } from "./Editor";
import { RoomPanel } from "./RoomPanel";

type Mode = "auto" | "dark" | "light";
function initialMode(): Mode {
  try {
    const v = localStorage.getItem("room.appearance");
    if (v === "dark" || v === "light") return v;
  } catch {
    /* storage is optional */
  }
  return "auto";
}
function Appearance({ compact = false }: { compact?: boolean }) {
  const [narrow, setNarrow] = useState(() => window.innerWidth <= 610);
  useEffect(() => {
    const q = matchMedia("(max-width:610px)");
    const update = () => setNarrow(q.matches);
    q.addEventListener("change", update);
    return () => q.removeEventListener("change", update);
  }, []);
  const [mode, setMode] = useState<Mode>(initialMode);
  useLayoutEffect(() => {
    const query = matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      document.documentElement.dataset.theme =
        mode === "auto" ? (query.matches ? "dark" : "light") : mode;
    };
    apply();
    query.addEventListener("change", apply);
    return () => query.removeEventListener("change", apply);
  }, [mode]);
  const choose = (value: Mode) => {
    setMode(value);
    try {
      localStorage.setItem("room.appearance", value);
    } catch {
      /* storage is optional */
    }
  };
  const labels = { auto: "跟随系统", dark: "深色模式", light: "浅色模式" };
  const next = mode === "light" ? "dark" : mode === "dark" ? "auto" : "light";
  if (compact && narrow)
    return (
      <ActionIcon
        icon={mode === "light" ? Sun : mode === "dark" ? Moon : Monitor}
        aria-label={"切换到" + labels[next]}
        title={"切换到" + labels[next]}
        onClick={() => choose(next)}
      />
    );
  return <AuthThemeSwitch value={mode} labels={labels} onChange={choose} />;
}

const logo = (
  <img className="brand-mark" src="/mark.svg" width={30} height={30} alt="" />
);
const pageIcons = {
  home: LayoutDashboard,
  rooms: MessagesSquare,
  channels: Unplug,
  profiles: Bot,
  providers: Waypoints,
  system: Sparkles,
  skills: Puzzle,
  tenants: Building2,
  nodes: Server,
  audit: HistoryIcon,
};
function Account({
  admin,
  onLogout,
}: {
  admin: boolean;
  onLogout: () => void;
}) {
  const { collapsed } = useConsoleShell();
  return (
    <div className="account">
      {!collapsed && (
        <>
          <span className="account-icon">
            {admin ? <ShieldCheck size={19} /> : <ContactRound size={19} />}
          </span>
          <div className="grow">
            <strong>{admin ? "平台管理员" : "租户管理员"}</strong>
            <small>{admin ? "全局访问" : "独立工作区"}</small>
          </div>
        </>
      )}
      <ActionIcon
        aria-label="退出登录"
        icon={LogOut}
        title="退出登录"
        onClick={onLogout}
      />
    </div>
  );
}

type Session = { key: string; initial: Snapshot };
function Login({
  onSession,
  expired,
}: {
  onSession: (s: Session) => void;
  expired: boolean;
}) {
  const [error, setError] = useState(
    expired ? "访问密钥已过期，请重新登录。" : "",
  );
  const [busy, setBusy] = useState(false);
  async function login(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setError("");
    const key = String(
      new FormData(event.currentTarget).get("token") ?? "",
    ).trim();
    if (!key) return setError("请填写访问密钥。");
    setBusy(true);
    try {
      const initial = await createClient(key, () => {})<Snapshot>("/api/state");
      onSession({ key, initial });
    } catch (e) {
      setError(errorText(e));
      setBusy(false);
    }
  }
  return (
    <AuthLayout
      variant="elevated"
      background="grid"
      brand={<div className="brand-name">{logo}Room Center</div>}
      tools={<Appearance />}
      logo={
        <span className="login-logo">
          <Boxes size={27} strokeWidth={1.6} />
        </span>
      }
      title="登录控制台"
      description="使用平台或租户访问密钥进入工作区"
      footer={
        <span className="login-tip">
          密钥只保存在页面内存中，刷新后需重新登录。
        </span>
      }
      alert={error ? <Alert type="error" title={error} /> : undefined}
    >
      <form id="login" className="fields" onSubmit={login}>
        <InputPassword
          required
          name="token"
          visibilityToggleLabels={{ show: "显示密钥", hide: "隐藏密钥" }}
          label="访问密钥"
          size="large"
          placeholder="输入访问密钥"
          autoComplete="current-password"
          autoFocus
        />
        <Button variant="primary" htmlType="submit" size="large" loading={busy}>
          进入工作区
          <ChevronRight size={16} />
        </Button>
      </form>
    </AuthLayout>
  );
}

function Workspace({
  session,
  logout,
}: {
  session: Session;
  logout: (expired?: boolean) => void;
}) {
  const [state, setState] = useState(session.initial);
  const [tenants, setTenants] = useState<Tenant[]>(state.tenants);
  const [scope, setScope] = useState("");
  const [page, setPage] = useState<Page>("home");
  const [dialog, setDialog] = useState<DialogAction | null>(null);
  const [roomId, setRoomId] = useState<string>();
  const [pending, setPending] = useState(false);
  const [reload, setReload] = useState(0);
  const serial = useRef(0);
  const lifetime = useMemo(() => new AbortController(), []);
  const api: Client = useMemo(() => {
    const request = createClient(session.key, () => {
      if (!lifetime.signal.aborted) logout(true);
    });
    return (path, method, body, signal) =>
      request(
        path,
        method,
        body,
        signal ? AbortSignal.any([signal, lifetime.signal]) : lifetime.signal,
      );
  }, [session, logout, lifetime]);
  useEffect(() => () => lifetime.abort(), [lifetime]);
  const refresh = useCallback(
    async (next = scope, manual = false) => {
      const rev = ++serial.current;
      if (manual) setPending(true);
      try {
        const update = await api<Snapshot>(
          "/api/state" + (next ? "?tenant_id=" + encodeURIComponent(next) : ""),
        );
        if (serial.current !== rev) return;
        if (!next) setTenants(update.tenants);
        if (next !== scope) {
          setRoomId(undefined);
          setScope(next);
        }
        setState(update);
        if (manual) setReload((v) => v + 1);
      } catch (e) {
        if (!lifetime.signal.aborted && rev === serial.current)
          toast.error(manual ? errorText(e) : "刷新失败，当前显示上次的数据");
      } finally {
        if (serial.current === rev) setPending(false);
      }
    },
    [api, lifetime, scope],
  );
  useEffect(() => {
    if (dialog || roomId || pending) return;
    const timer = setInterval(() => {
      if (
        !document.hidden &&
        !document.activeElement?.matches(
          "input,textarea,select,[role=combobox]",
        )
      )
        void refresh();
    }, 15000);
    return () => clearInterval(timer);
  }, [refresh, dialog, roomId, pending]);
  function navigate(next: Page) {
    setPage(next);
    document.querySelector("main")?.scrollTo({ top: 0 });
  }
  const hasPrivate = state.channels.some((c) => c.kind === "ilink");
  const hasWorkTool = state.channels.some((c) => c.kind === "worktool");
  const pageName = (key: Page) =>
    key === "rooms" && hasPrivate ? "会话管理" : pages[key];
  const open: Controls["open"] = (action) => {
    if (
      ["rooms", "channels", "profiles", "providers", "skills"].includes(
        action.kind,
      ) &&
      !state.tenants.length
    )
      return setDialog({ kind: "tenants" });
    if (action.kind === "rooms" && !hasWorkTool)
      return setDialog({ kind: "channels" });
    setDialog(action);
  };
  const actions: Controls = {
    state,
    open,
    navigate,
    showRoom: (r) => setRoomId(r.id),
  };
  const links = (items: Page[]) =>
    items.map((key) => ({
      href: "/" + key,
      label: pageName(key),
      icon: pageIcons[key],
    }));
  const groups = [
    {
      key: "work",
      label: "工作区",
      items: links(["home", "rooms", "channels"]),
    },
    {
      key: "agent",
      label: "Agent 设置",
      items: links(["profiles", "skills", "providers"]),
    },
    {
      key: "admin",
      label: "管理",
      items: links(
        state.admin
          ? ["tenants", "system", "nodes", "audit"]
          : ["tenants", "audit"],
      ),
    },
  ];
  const room = state.rooms.find((r) => r.id === roomId);
  let action: ReactNode;
  if (page === "home" && state.tenants.length) {
    action = (
      <div className="toolbar-actions">
        <Button icon={Unplug} onClick={() => open({ kind: "channels" })}>
          接入机器人
        </Button>
        {(hasWorkTool || !hasPrivate) && (
          <Button
            icon={Plus}
            variant="primary"
            disabled={!hasWorkTool}
            onClick={() => open({ kind: "rooms" })}
          >
            绑定会话
          </Button>
        )}
      </div>
    );
  } else if (
    page !== "home" &&
    page !== "audit" &&
    !(page === "rooms" && hasPrivate && !hasWorkTool) &&
    (page !== "tenants" || state.admin)
  ) {
    action = (
      <Button
        variant="primary"
        icon={page === "system" && state.system_model ? Pencil : Plus}
        onClick={() => open({ kind: page })}
      >
        {page === "system" && state.system_model
          ? "编辑系统模型"
          : titles[page]}
      </Button>
    );
  }
  const tenantOptions = tenants.map((t) => ({ value: t.id, label: t.name }));
  if (state.admin) tenantOptions.unshift({ value: "all", label: "全部租户" });
  return (
    <>
      <ConsoleShell
        brand={
          <ConsoleBrand
            logo={logo}
            title="Room Center"
            renderLink={({ children, className, onClick }) => (
              <button
                type="button"
                className={className + " brand-button"}
                aria-label="返回总览"
                onClick={() => {
                  onClick();
                  navigate("home");
                }}
              >
                {children}
              </button>
            )}
          />
        }
        navigation={
          <ConsoleNav
            groups={groups}
            label="主导航"
            pathname={"/" + page}
            onNavigate={(href) => navigate(href.slice(1) as Page)}
          />
        }
        collapseLabel="收起侧栏"
        expandLabel="展开侧栏"
        openNavigationLabel="导航菜单"
        closeNavigationLabel="关闭导航"
        skipToContentLabel="跳至内容"
        storageKey="room.sidebar"
        footer={<Account admin={state.admin} onLogout={() => logout()} />}
        breadcrumb={
          <div className="tenant-picker">
            <Building2 size={17} />
            <Select
              id="scope"
              aria-label="切换租户"
              variant="borderless"
              options={tenantOptions}
              disabled={!state.admin || pending}
              value={state.admin ? scope || "all" : state.tenants[0]?.id}
              onChange={(value) => {
                if (typeof value === "string")
                  void refresh(value === "all" ? "" : value, true);
              }}
            />
          </div>
        }
        tools={
          <div className="toolbar">
            <Tag
              shape="round"
              color={state.live_allowed ? "warning" : "success"}
            >
              {state.live_allowed
                ? hasPrivate
                  ? "按会话实发"
                  : "按群实发"
                : "全局预览"}
            </Tag>
            <small className="updated">更新于 {clock(state.server_time)}</small>
            <ActionIcon
              title="刷新数据"
              aria-label="刷新数据"
              icon={RefreshCw}
              loading={pending}
              onClick={() => void refresh(scope, true)}
            />
            <Appearance compact />
          </div>
        }
      >
        <div id="main" key={scope + "-" + page}>
          <PageHeader
            title={pageName(page)}
            description={descriptions[page]}
            action={action}
          />
          {page === "home" ? (
            <Dashboard {...actions} />
          ) : (
            <Directory {...actions} page={page} />
          )}
        </div>
      </ConsoleShell>
      {room && (
        <RoomPanel
          key={room.id}
          room={room}
          state={state}
          open={open}
          api={api}
          revision={reload}
          onRefresh={() => void refresh(scope, true)}
          onClose={() => setRoomId(undefined)}
        />
      )}
      {dialog && (
        <Editor
          request={dialog}
          api={api}
          state={state}
          onClose={() => setDialog(null)}
          onSaved={() => void refresh(scope, true)}
          onOpenRoom={setRoomId}
        />
      )}
    </>
  );
}

function App() {
  const [session, setSession] = useState<Session>();
  const [expired, setExpired] = useState(false);
  const logout = useCallback((expired = false) => {
    setSession(undefined);
    setExpired(expired);
  }, []);
  return (
    <ConfigProvider
      motion={motion}
      locale="zh-CN"
      resources={zhCn}
      enableCustomFonts={false}
    >
      {session ? (
        <Workspace session={session} logout={logout} />
      ) : (
        <Login expired={expired} onSession={setSession} />
      )}
      <ToastHost />
    </ConfigProvider>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
