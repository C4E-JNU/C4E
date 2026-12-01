"use client";

/**
 * 账户弹窗：登录 / 注册 / 个人资料，一个组件三种模式。
 *
 * 为什么合并成一个：三个表单的字段高度重叠（账号、密码、显示名），拆成三个
 * 组件会各自维护一份"提交中/报错"状态，登录失败后切到注册还得各写一遍。
 *
 * 主流对照：ZCode 的 login 是 OAuth 跳转（拿别人的身份），本地账户没有第三方，
 * 所以这里是最小自洽的形态——账号 + 密码，口令只在本地 SQLite 里存 PBKDF2 摘要。
 */

import { useEffect, useState } from "react";
import { API_BASE } from "./api";
import { Icon } from "./icons";

export type Account = {
  id: string;
  name: string;
  display: string;
  avatar: string;
  createdAt?: number;
  lastLogin?: number;
};

export type AuthState = {
  users: Array<{ name: string; display: string; avatar: string }>;
  count: number;
  me: Account | null;
  required: boolean;
  firstRun: boolean;
};

export type AuthMode = "login" | "register" | "profile";

/**
 * 头像候选：`c4e` 是一个特殊值，渲染成品牌 icon 图片而不是文字。
 * 之前默认头像写的是字符串 "C4E"，在 24px 的头像框里就是三个挤扁的字母——
 * 用户明确要求"不要随便写个 c4e"，用官方 icon。
 */
const AVATARS = ["c4e", "海", "星", "叶", "光", "风"];

export default function AuthDialog({
  open,
  mode,
  state,
  onMode,
  onClose,
  onDone,
  onLogout,
  gate,
}: {
  open: boolean;
  mode: AuthMode;
  state: AuthState | null;
  onMode: (m: AuthMode) => void;
  onClose: () => void;
  onDone: (s: AuthState) => void;
  /** 退出登录：菜单弹层删掉后，退出入口挪到个人资料页（主流也是这么放的） */
  onLogout?: () => void;
  /** 强制登录时的整页形态：没有关闭按钮，背景也不透明 */
  gate?: boolean;
}) {
  const [name, setName] = useState("");
  const [pwd, setPwd] = useState("");
  const [pwd2, setPwd2] = useState("");
  const [display, setDisplay] = useState("");
  const [avatar, setAvatar] = useState("c4e");
  const [oldPwd, setOldPwd] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const me = state?.me ?? null;
  const firstRun = Boolean(state?.firstRun);

  // 首次进入：没有账户 = 注册；有账户 = 登录；已登录走资料
  useEffect(() => {
    if (!open) return;
    setErr("");
    setPwd("");
    setPwd2("");
    setOldPwd("");
    if (mode === "profile" && me) {
      setDisplay(me.display);
      // 老账户存的是 "C4E" 字面量：归一化成图标值，别把三个字母又画回来
      const av = (me.avatar || "").trim();
      setAvatar(!av || /^c4e$/i.test(av) ? "c4e" : av);
    } else {
      setDisplay("");
      setName("");
    }
  }, [open, mode, me]);

  if (!open) return null;

  async function post(path: string, body: unknown) {
    const r = await fetch(`${API_BASE}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      credentials: "same-origin",
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.detail || "请求失败");
    return d;
  }

  async function refresh() {
    const d = (await fetch(`${API_BASE}/auth/state`, { cache: "no-store" }).then((r) =>
      r.json(),
    )) as AuthState;
    onDone(d);
    return d;
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (busy) return;
    setErr("");
    setBusy(true);
    try {
      if (mode === "login") {
        await post("/auth/login", { name: name.trim(), password: pwd });
      } else if (mode === "register") {
        if (pwd !== pwd2) throw new Error("两次输入的密码不一致");
        await post("/auth/register", { name: name.trim(), password: pwd, display: display.trim() });
      } else {
        const body: Record<string, string> = { display: display.trim(), avatar };
        if (pwd) {
          body.password = pwd;
          body.oldPassword = oldPwd;
        }
        await post("/auth/profile", body);
      }
      const d = await refresh();
      if (mode === "profile") {
        onClose();
      } else if (!gate) {
        onClose();
      } else if (d.me) {
        onClose();
      }
    } catch (e2) {
      setErr((e2 as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function unlock() {
    try {
      await post("/auth/unlock", {});
      await refresh();
    } catch (e2) {
      setErr((e2 as Error).message);
    }
  }

  const title =
    mode === "login" ? "登录" : mode === "register" ? (firstRun ? "创建第一个账户" : "注册账户") : "个人资料";

  return (
    <div
      className={`auth-mask${gate ? " gate" : ""}`}
      onMouseDown={(e) => {
        if (!gate && e.target === e.currentTarget) onClose();
      }}
    >
      <form className="auth-card" onSubmit={submit}>
        <div className="auth-head">
          {/* 品牌位用官方 icon（48px 原图按 34px 显示，1x 下不糊），不再用文字 "C4E" 顶替 */}
          <img className="auth-logo" src="/c4e-icon.png?v=2" alt="C4E" draggable={false} />
          <div>
            <b>{title}</b>
            <small>
              {gate
                ? "这台机器已开启登录校验：先用账户登录才能使用。"
                : mode === "profile"
                  ? "只改这一台机器上的本地账户，不会同步到任何服务器。"
                  : "账户只存在本机 SQLite 里；密码存 PBKDF2 摘要，不是明文。"}
            </small>
          </div>
          {!gate && (
            <button type="button" className="icon-btn" onClick={onClose} title="关闭">
              ×
            </button>
          )}
        </div>

        {mode !== "profile" && (
          <div className="auth-tabs">
            <button
              type="button"
              className={mode === "login" ? "on" : ""}
              onClick={() => onMode("login")}
              disabled={firstRun}
              title={firstRun ? "还没有任何账户，先创建一个" : ""}
            >
              登录
            </button>
            <button
              type="button"
              className={mode === "register" ? "on" : ""}
              onClick={() => onMode("register")}
            >
              注册
            </button>
          </div>
        )}

        {mode === "profile" ? (
          <>
            <label className="auth-field">
              <span>显示名</span>
              <input value={display} onChange={(e) => setDisplay(e.target.value)} placeholder="对话里署名用" />
            </label>
            <div className="auth-field">
              <span>头像</span>
              <div className="auth-avatars">
                {AVATARS.map((a) => (
                  <button
                    key={a}
                    type="button"
                    className={`auth-av${avatar === a ? " on" : ""}`}
                    onClick={() => setAvatar(a)}
                    title={a === "c4e" ? "C4E 官方图标" : a}
                  >
                    {a === "c4e" ? <img src="/c4e-icon.png?v=2" alt="C4E" draggable={false} /> : a}
                  </button>
                ))}
              </div>
            </div>
            <div className="auth-sep">改密码（不改就留空）</div>
            <label className="auth-field">
              <span>原密码</span>
              <input type="password" value={oldPwd} onChange={(e) => setOldPwd(e.target.value)} autoComplete="current-password" />
            </label>
            <label className="auth-field">
              <span>新密码</span>
              <input type="password" value={pwd} onChange={(e) => setPwd(e.target.value)} autoComplete="new-password" />
            </label>
          </>
        ) : (
          <>
            <label className="auth-field">
              <span>账号</span>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                autoFocus
                autoComplete="username"
                placeholder="小写字母开头，如 chen"
              />
            </label>
            <label className="auth-field">
              <span>密码</span>
              <input
                type="password"
                value={pwd}
                onChange={(e) => setPwd(e.target.value)}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
                placeholder={mode === "register" ? "至少 6 位" : ""}
              />
            </label>
            {mode === "register" && (
              <>
                <label className="auth-field">
                  <span>确认密码</span>
                  <input type="password" value={pwd2} onChange={(e) => setPwd2(e.target.value)} autoComplete="new-password" />
                </label>
                <label className="auth-field">
                  <span>显示名（可选）</span>
                  <input value={display} onChange={(e) => setDisplay(e.target.value)} placeholder="例如：陈工" />
                </label>
              </>
            )}
          </>
        )}

        {err && <div className="auth-err">{err}</div>}

        <div className="auth-actions">
          <button className="zc-btn primary" type="submit" disabled={busy}>
            {busy ? "请稍候…" : mode === "login" ? "登录" : mode === "register" ? "创建并登录" : "保存"}
          </button>
          {!gate && (
            <button className="zc-btn" type="button" onClick={onClose}>
              取消
            </button>
          )}
          {state && state.count > 0 && mode !== "profile" && (
            <span className="auth-hint">
              本机已有 {state.count} 个账户：{state.users.map((u) => u.name).slice(0, 4).join("、")}
              {state.count > 4 ? "…" : ""}
            </span>
          )}
        </div>

        {gate && (
          <button type="button" className="auth-unlock" onClick={unlock}>
            我是本机用户，关掉"必须登录"
          </button>
        )}

        {me && mode === "profile" && onLogout && (
          <button
            type="button"
            className="auth-logout"
            onClick={() => { onLogout(); onClose(); }}
            title="只清掉登录态，会话、记忆、工作区文件都不动"
          >
            退出登录
          </button>
        )}

        {me && mode === "profile" && (
          <div className="auth-meta">
            <Icon name="check" size={12} /> 已登录：{me.name}
            {me.lastLogin ? ` · 上次登录 ${new Date(me.lastLogin).toLocaleString()}` : ""}
          </div>
        )}
      </form>
    </div>
  );
}
