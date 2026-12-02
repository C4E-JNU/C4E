"""远程访问隧道——本机主动连出，换一个固定地址给手机/其他电脑用。

来源判定（2026-12-01 对照主流）：自托管远程访问主流就三派——Tailscale 组网
（要装手机 App + 注册账号）、Cloudflare Tunnel（国内延迟高）、frp 出站隧道
（国内自托管最普及，前提是有台服务器跑 frps）。本项目服务器上已有 frps，
frp 就是当前环境下的主流正解；实现整体**搬自老项目 C4EAI 的 tunnel.py**
（出站连、pid 文件让其他进程也能问到真实状态、CREATE_NO_WINDOW 防闪黑窗）。

    手机 →  http://<serverAddr>:<remotePort>/  →（服务器 frps）→（本机 frpc 连出的隧道）→ 本机:<port>

配置在 data/tunnel.json（服务器地址、控制端口、token、对外端口），data/ 在
.gitignore 里，token 不会进 git。frpc 可执行文件放项目根 frp/ 下。
安全提醒：隧道会把本机服务暴露到服务器所在网络——开隧道前请把「必须登录」
（设置 → 常规 auth.required）打开，否则同网段任何人都能看到你的会话。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from .config import PROJECT_ROOT, settings

DATA_DIR = Path(settings.data_dir)
CONF_PATH = DATA_DIR / "tunnel.json"
RUN_DIR = DATA_DIR / "tunnel"
RUN_CONF = RUN_DIR / "frpc.run.toml"
RUN_LOG = RUN_DIR / "frpc.log"
PID_FILE = RUN_DIR / "frpc.pid"
FRPC_PATH = PROJECT_ROOT / "frp" / ("frpc.exe" if sys.platform == "win32" else "frpc")

# 默认配置（老项目 frpc.run.toml 的实测值）。首次访问时落到 data/tunnel.json，
# 之后用户可直接改文件：改完 stop → start 生效。
DEFAULT_CONFIG = {
    "enabled": True,
    "serverAddr": "172.24.108.138",
    "serverPort": 7000,
    "token": "c4eai-tunnel",
    "remotePort": 18080,
}

_proc: subprocess.Popen | None = None


def config() -> dict:
    if not CONF_PATH.is_file():
        RUN_DIR.mkdir(parents=True, exist_ok=True)
        CONF_PATH.write_text(
            json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    with open(CONF_PATH, encoding="utf-8") as f:
        return json.load(f)


def public_url() -> str:
    c = config()
    return f"http://{c['serverAddr']}:{c['remotePort']}/"


def enabled() -> bool:
    try:
        return bool(config().get("enabled", True))
    except Exception:
        return False


def save_config(patch: dict) -> dict:
    """更新配置（只接受已知键）。改完需要 stop → start 才生效。

    掩码哨兵原样回传 = 用户没改 token，不落盘（落了就把真 token 盖掉了，
    与 settings 的 XWIKI_PW_MASK 同一思路）。
    """
    c = config()
    for k in DEFAULT_CONFIG:
        if k in patch and patch[k] != "•••":
            c[k] = patch[k]
    CONF_PATH.write_text(
        json.dumps(c, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return c


def _write_run_config(local_port: int) -> Path:
    c = config()
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    toml = f"""serverAddr = "{c['serverAddr']}"
serverPort = {int(c['serverPort'])}
auth.method = "token"
auth.token = "{c['token']}"
log.to = "{RUN_LOG.as_posix()}"
log.level = "info"

[[proxies]]
name = "fastwork-local"
type = "tcp"
localIP = "127.0.0.1"
localPort = {int(local_port)}
remotePort = {int(c['remotePort'])}
"""
    RUN_CONF.write_text(toml, encoding="utf-8")
    return RUN_CONF


def _read_pid() -> int:
    try:
        return int(PID_FILE.read_text(encoding="utf-8").strip())
    except Exception:
        return 0


# ★ 不加 CREATE_NO_WINDOW 的话，每次 tasklist/taskkill 都会闪一个黑窗
_NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    if sys.platform == "win32":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True,
                             creationflags=_NO_WINDOW, text=True, errors="replace").stdout
        return str(pid) in out
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def running() -> bool:
    """隧道是否在跑：本进程拉起的子进程，或 pid 文件里记的那个进程还活着。

    pid 文件是为了让别的进程（后端接口、界面）也能问到真实状态。
    """
    if _proc is not None and _proc.poll() is None:
        return True
    return _pid_alive(_read_pid())


def start(local_port: int | None = None) -> bool:
    """拉起 frpc。已在跑则直接返回。返回是否成功起进程。"""
    global _proc
    if running():
        return True
    if not enabled():
        return False
    if not FRPC_PATH.is_file():
        print(f"[隧道] 没找到 {FRPC_PATH}，跳过。"
              f"从 frp release 下载 windows amd64 包，把 frpc.exe 放进项目根 frp/ 即可")
        return False
    local_port = int(local_port or settings.port)
    cfg = _write_run_config(local_port)
    _proc = subprocess.Popen([str(FRPC_PATH), "-c", str(cfg)],
                             cwd=str(FRPC_PATH.parent),
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=_NO_WINDOW)
    PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    PID_FILE.write_text(str(_proc.pid), encoding="utf-8")
    # 等它把隧道挂上（建连很快；连不上 frpc 会立刻退出，用进程状态判断）
    for _ in range(40):
        if _proc.poll() is not None:
            print("[隧道] frpc 启动失败，退出码", _proc.returncode)
            return False
        time.sleep(0.25)
    return True


def stop() -> None:
    global _proc
    pid = _proc.pid if (_proc is not None and _proc.poll() is None) else _read_pid()
    if _pid_alive(pid):
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True,
                           creationflags=_NO_WINDOW)
        else:
            os.kill(pid, 15)
    _proc = None
    if PID_FILE.is_file():
        PID_FILE.unlink()


def status() -> dict:
    """给前端的状态：running / url / frpc 是否就位 / 配置（token 打码）。"""
    ok = enabled()
    c = config()
    masked = {k: (v if k != "token" else ("•••" if v else "")) for k, v in c.items()}
    return {
        "enabled": ok,
        "running": running(),
        "url": public_url() if ok else "",
        "frpc": FRPC_PATH.is_file(),
        "frpcPath": str(FRPC_PATH),
        "localPort": settings.port,
        "config": masked,
    }


if __name__ == "__main__":  # 手动启用：python -m app.tunnel [start|stop|status]
    action = sys.argv[1] if len(sys.argv) > 1 else "status"
    if action == "start":
        print("隧道已启动" if start() else "隧道启动失败")
        print("手机访问：", public_url())
    elif action == "stop":
        stop()
        print("隧道已停止")
    else:
        print(json.dumps(status(), ensure_ascii=False, indent=2))
