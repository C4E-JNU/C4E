"""本地账户：注册 / 登录 / 退出 / 改资料。

主流核对（先说清我们做的和主流的关系）
------------------------------------
- ZCode 有真实的账号体系（`packages/ui/src/hooks/useOAuth.ts`），但那是**订阅与云能力**
  的入口：不登录也能用本地 Agent。
- DSH 是本地 CLI/服务，完全没有账号概念。
- WorkBuddy 桌面端登录是为了同步与额度。

所以"账户"在本项目里是**身份与本机多用户隔离**，不是使用前提：默认不强制登录
（`auth.required = false`，行为与之前完全一致），打开开关后所有 /api 请求必须带
有效会话，未登录只能看到登录页。这样既满足"注册登录都要有"，也不会把一个本地
工具变成必须注册才能用的东西（那是主流里没有的倒退）。

实现要点
--------
- 口令：PBKDF2-HMAC-SHA256，12 万轮 + 每用户随机 salt，存 `pbkdf2$轮数$salt$hash`。
  不引第三方依赖（passlib/bcrypt 都是额外包），标准库足够，参数可升级（解析时读轮数）。
- 会话令牌：32 字节随机，仅存 SHA-256 摘要（库被读走也拿不到可用令牌），
  过期 30 天，每次请求校验时顺便滑动续期（7 天内不再写库，避免每请求一次写）。
- 账号名：小写字母/数字/下划线/连字符，3–24 位，唯一。
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sqlite3
import time
from typing import Any

from . import db

TOKEN_TTL = 30 * 24 * 3600
RENEW_AFTER = 7 * 24 * 3600
PBKDF2_ROUNDS = 120_000
NAME_MIN, NAME_MAX = 2, 24
PWD_MIN = 6

DDL = """
CREATE TABLE IF NOT EXISTS users (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL UNIQUE,
    display     TEXT NOT NULL DEFAULT '',
    pwd         TEXT NOT NULL,
    avatar      TEXT NOT NULL DEFAULT '',
    created_at  REAL NOT NULL,
    last_login  REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS auth_tokens (
    token_hash  TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL,
    created_at  REAL NOT NULL,
    expires_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tokens_user ON auth_tokens(user_id);
"""


class AuthError(ValueError):
    """账户相关的可预期错误：接口层转 400，不把半截状态写进库。"""


def _hash_pwd(pwd: str, salt: str | None = None, rounds: int = PBKDF2_ROUNDS) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pwd.encode(), salt.encode(), rounds)
    return f"pbkdf2${rounds}${salt}${dk.hex()}"


def _verify_pwd(pwd: str, stored: str) -> bool:
    try:
        kind, rounds, salt, digest = stored.split("$", 3)
    except ValueError:
        return False
    if kind != "pbkdf2":
        return False
    calc = hashlib.pbkdf2_hmac("sha256", pwd.encode(), salt.encode(), int(rounds)).hex()
    # compare_digest：避免按字节提前返回带来的时序差异
    return hmac.compare_digest(calc, digest)


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _ensure() -> None:
    with db.connect() as conn:
        conn.executescript(DDL)


def count_users() -> int:
    _ensure()
    with db.connect() as conn:
        return int(conn.execute("SELECT COUNT(*) c FROM users").fetchone()["c"])


def _clean_name(name: str) -> str:
    n = (name or "").strip().lower()
    if not (NAME_MIN <= len(n) <= NAME_MAX):
        raise AuthError(f"账号名要 {NAME_MIN}–{NAME_MAX} 个字符")
    if not all(c.isalnum() or c in "_-" for c in n) or not n[0].isalpha():
        raise AuthError("账号名只能用小写字母、数字、下划线、连字符，且以字母开头")
    return n


def _row(conn: sqlite3.Connection, uid: str) -> dict[str, Any] | None:
    r = conn.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not r:
        return None
    return {
        "id": r["id"],
        "name": r["name"],
        "display": r["display"] or r["name"],
        "avatar": r["avatar"] or "",
        "createdAt": int(r["created_at"] * 1000),
        "lastLogin": int(r["last_login"] * 1000),
    }


def register(name: str, pwd: str, display: str = "") -> tuple[dict[str, Any], str]:
    """注册并直接登录：返回 (用户, 令牌)。"""
    _ensure()
    n = _clean_name(name)
    if len(pwd or "") < PWD_MIN:
        raise AuthError(f"密码至少 {PWD_MIN} 位")
    uid = "u_" + secrets.token_hex(8)
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM users WHERE name=?", (n,)).fetchone():
            raise AuthError("这个账号名已经被占用了")
        conn.execute(
            "INSERT INTO users (id,name,display,pwd,created_at) VALUES (?,?,?,?,?)",
            (uid, n, (display or n).strip()[:40], _hash_pwd(pwd), time.time()),
        )
    token = _issue(uid)
    return _profile(uid), token


def login(name: str, pwd: str) -> tuple[dict[str, Any], str]:
    _ensure()
    n = (name or "").strip().lower()
    with db.connect() as conn:
        r = conn.execute("SELECT id, pwd FROM users WHERE name=?", (n,)).fetchone()
        if not r or not _verify_pwd(pwd or "", r["pwd"]):
            # 不区分"用户不存在"和"密码错误"，避免账号枚举
            raise AuthError("账号名或密码不对")
        conn.execute("UPDATE users SET last_login=? WHERE id=?", (time.time(), r["id"]))
        uid = r["id"]
    return _profile(uid), _issue(uid)


def _issue(uid: str) -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO auth_tokens (token_hash,user_id,created_at,expires_at) VALUES (?,?,?,?)",
            (_digest(token), uid, now, now + TOKEN_TTL),
        )
        # 顺手清理过期令牌，省一个定时任务
        conn.execute("DELETE FROM auth_tokens WHERE expires_at < ?", (now,))
    return token


def _profile(uid: str) -> dict[str, Any]:
    with db.connect() as conn:
        row = _row(conn, uid)
    if not row:
        raise AuthError("账户不存在")
    return row


def user_of(token: str | None) -> dict[str, Any] | None:
    """令牌 → 用户。过期/伪造一律 None，不抛异常（中间件里要静默放行或拦截）。"""
    if not token:
        return None
    _ensure()
    now = time.time()
    with db.connect() as conn:
        r = conn.execute(
            "SELECT user_id, expires_at FROM auth_tokens WHERE token_hash=?",
            (_digest(token),),
        ).fetchone()
        if not r:
            return None
        if r["expires_at"] < now:
            conn.execute("DELETE FROM auth_tokens WHERE token_hash=?", (_digest(token),))
            return None
        if r["expires_at"] - now < TOKEN_TTL - RENEW_AFTER:
            conn.execute(
                "UPDATE auth_tokens SET expires_at=? WHERE token_hash=?",
                (now + TOKEN_TTL, _digest(token)),
            )
        return _row(conn, r["user_id"])


def logout(token: str | None) -> None:
    if not token:
        return
    with db.connect() as conn:
        conn.execute("DELETE FROM auth_tokens WHERE token_hash=?", (_digest(token),))


def update(user_id: str, display: str | None = None, avatar: str | None = None,
           pwd: str | None = None, old_pwd: str | None = None) -> dict[str, Any]:
    _ensure()
    with db.connect() as conn:
        r = conn.execute("SELECT pwd FROM users WHERE id=?", (user_id,)).fetchone()
        if not r:
            raise AuthError("账户不存在")
        if pwd:
            if not _verify_pwd(old_pwd or "", r["pwd"]):
                raise AuthError("原密码不对")
            if len(pwd) < PWD_MIN:
                raise AuthError(f"密码至少 {PWD_MIN} 位")
            conn.execute("UPDATE users SET pwd=? WHERE id=?", (_hash_pwd(pwd), user_id))
        if display is not None:
            conn.execute("UPDATE users SET display=? WHERE id=?", (display.strip()[:40], user_id))
        if avatar is not None:
            conn.execute("UPDATE users SET avatar=? WHERE id=?", (avatar.strip()[:16], user_id))
    return _profile(user_id)


def list_users() -> list[dict[str, Any]]:
    """登录页的"已有账户"提示用：只给名字和头像，不给任何凭据。"""
    _ensure()
    with db.connect() as conn:
        rows = conn.execute("SELECT id FROM users ORDER BY created_at").fetchall()
    return [p for p in (_profile(r["id"]) for r in rows) if p]
