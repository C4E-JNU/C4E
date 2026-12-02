# -*- coding: utf-8 -*-
"""fastWork-v2 一键部署到实验室服务器（172.24.108.138 = XWiki 所在机，主机名 c4eai）。

用法：  .venv/Scripts/python.exe scripts/deploy_server.py            # 全量同步代码并重启
        .venv/Scripts/python.exe scripts/deploy_server.py --no-restart
        .venv/Scripts/python.exe scripts/deploy_server.py --check    # 只验证服务健康

行为：本地打 tar（排除数据/缓存）→ 上传 → 云端备份旧代码 → 解包覆盖（不动云端 data/ 与 .venv）
     → 重启服务（8090 端口，避开 8080 llama-server / 8088 老 C4EAI-HUB）→ 验证 /api/health 与 /c4e/。
凭据从项目根 .env 读（C4EAI_SSH_HOST/USER/PASSWORD，沿用老项目 deploy_cloud.py 的约定）。
首次部署会在云端装 uv（官方安装脚本）并用 uv sync --frozen 按 uv.lock 精确重建 Python 3.12 环境。
"""
import io
import os
import sys
import tarfile
import time

import paramiko

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8091
REMOTE_DIR = f"/home/user/fastwork-v2"
START_CMD = (
    f"cd {REMOTE_DIR} && setsid nohup .venv/bin/python -m uvicorn api.main:app "
    f"--host 0.0.0.0 --port {PORT} > ~/fastwork-v2.log 2>&1 < /dev/null &"
)
# 永不同步的目录/文件（云端数据与环境，绝对保护）
EXCLUDE_DIRS = {"data", ".venv", ".git", "node_modules", "__pycache__", ".next", "frp",
                "tests", "scripts", "docs", ".workbuddy", "references", "评估"}
EXCLUDE_EXT = {".exe", ".msi", ".log", ".pyc", ".db", ".sqlite", ".env"}
EXCLUDE_FILES = {".gitignore", ".python-version", "start.bat"}


def _load_env() -> tuple[str, str, str]:
    env = {}
    with open(os.path.join(HERE, ".env"), encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env.get("C4EAI_SSH_HOST", "172.24.108.138"), env.get("C4EAI_SSH_USER", "user"), env.get("C4EAI_SSH_PASSWORD", "")


def connect():
    host, user, pw = _load_env()
    if not pw:
        raise SystemExit("缺少 C4EAI_SSH_PASSWORD（项目根 .env）")
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(host, username=user, password=pw, timeout=10, allow_agent=False, look_for_keys=False)
    return c


def run(c: paramiko.SSHClient, cmd: str, timeout: int = 120, show: bool = True) -> tuple[int, str]:
    _, out, err = c.exec_command(cmd, timeout=timeout)
    if "nohup" in cmd and "&" in cmd:
        # 后台启动命令：不读管道、不等退出——nohup 子进程会持有管道导致 EOF 永不到来
        time.sleep(2)
        out.channel.close()
        return 0, ""
    text = out.read().decode(errors="replace") + err.read().decode(errors="replace")
    code = out.channel.recv_exit_status()
    if show:
        tail = text.strip()
        if tail:
            print(f"    {tail[-1500:]}")
    return code, text


def make_tar() -> bytes:
    buf = io.BytesIO()
    n = 0
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for sub in ("app", "api", "web/out"):
            root = os.path.join(HERE, sub)
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS and d != "__pycache__"]
                for fn in filenames:
                    if os.path.splitext(fn)[1] in EXCLUDE_EXT or fn in EXCLUDE_FILES:
                        continue
                    full = os.path.join(dirpath, fn)
                    rel = os.path.relpath(full, HERE).replace("\\", "/")
                    tf.add(full, arcname=rel)
                    n += 1
        for fn in ("pyproject.toml", "uv.lock", "README.md"):
            full = os.path.join(HERE, fn)
            if os.path.isfile(full):
                tf.add(full, arcname=fn)
                n += 1
    print(f"[1/5] 打包完成：{n} 个文件，{len(buf.getvalue()) // 1024} KB")
    return buf.getvalue()


def main():
    check_only = "--check" in sys.argv
    c = connect()
    print(f"[0/5] 已连接 {_load_env()[0]}")

    if check_only:
        code, _ = run(c, f"curl -s -m 5 http://127.0.0.1:{PORT}/api/health", show=False)
        if code == 0:
            print(f"[check] 服务健康：http://172.24.108.138:{PORT}/c4e/")
        else:
            print(f"[check] 服务未响应（exit {code}）")
        c.close()
        return

    if "--no-restart" not in sys.argv:
        run(c, f"pkill -f 'uvicorn api.main:app.*--port {PORT}' 2>/dev/null; true", show=False)
        print(f"[2/5] 已停旧进程（若在跑）")

    if "--no-restart" not in sys.argv or "--restart-only" in sys.argv:
        run(c, START_CMD, show=False)
        print(f"[3/5] 启动命令已发出，等待服务起来…")

    if "--restart-only" not in sys.argv:
        data = make_tar()
        sftp = c.open_sftp()
        sftp.putfo(io.BytesIO(data), "/home/user/fastwork-v2-deploy.tar.gz")
        sftp.close()
        print("[2/5] 上传完成")

        script = f"""
set -e
cd ~
[ -d {REMOTE_DIR} ] && tar -czf ~/fastwork-v2-backup-$(date +%m%d%H%M).tar.gz \\
    --exclude='{REMOTE_DIR}/.venv' --exclude='{REMOTE_DIR}/data' {REMOTE_DIR} || true
mkdir -p {REMOTE_DIR}
tar -xzf ~/fastwork-v2-deploy.tar.gz -C {REMOTE_DIR}
rm -rf {REMOTE_DIR}/.venv
rm ~/fastwork-v2-deploy.tar.gz
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh > /dev/null 2>&1
fi
export PATH="$HOME/.local/bin:$PATH"
cd {REMOTE_DIR}
uv sync --frozen --no-install-project --python 3.12 2>&1 | tail -3
echo SETUP_DONE
"""
        print("[3/5] 云端解包 + uv 环境（首次要下 Python 3.12 与依赖，约 2-5 分钟）…")
        code, text = run(c, "bash -c '%s'" % script.replace("'", "'\\''"), timeout=600)
        if "SETUP_DONE" not in text:
            print("!! 环境安装失败，输出见上")
            c.close()
            return

    # 重启 + cron + 验证
    run(c, f"pkill -f 'uvicorn api.main:app.*--port {PORT}' 2>/dev/null; true", show=False)
    run(c, START_CMD, show=False)
    # @reboot 自启（幂等：先删旧行再加）
    cron = (f"@reboot sleep 20 && cd {REMOTE_DIR} && .venv/bin/python -m uvicorn api.main:app "
            f"--host 0.0.0.0 --port {PORT} >> ~/fastwork-v2.log 2>&1")
    run(c, f"(crontab -l 2>/dev/null | grep -v 'fastwork-v2.*port {PORT}'; echo '{cron}') | crontab -", show=False)
    print(f"[4/5] 已重启并写入 @reboot 自启")
    time.sleep(6)
    code, health = run(c, f"curl -s -m 6 http://127.0.0.1:{PORT}/api/health", show=False)
    code2, c4e = run(c, f"curl -s -o /dev/null -w '%{{http_code}}' -m 6 http://127.0.0.1:{PORT}/c4e/", show=False)
    print(f"[5/5] health={health.strip() or '(no resp)'}  /c4e/={c4e.strip()}")
    if '"ok":true' in health and c4e.strip() == "200":
        print(f"✅ 部署成功：http://172.24.108.138:{PORT}/c4e/")
    else:
        print("⚠️ 验证未全通过，看 ~/fastwork-v2.log 排查")
    c.close()


if __name__ == "__main__":
    main()
