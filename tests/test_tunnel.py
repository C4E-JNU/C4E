"""远程访问隧道测试：配置默认落地、token 打码、start/stop 状态往返。

不打真 frps（也没法在 CI 里打）；frpc 不存在时 start 必须返回 False 且不炸。
"""
from __future__ import annotations

import json

import pytest

from app import tunnel


@pytest.fixture()
def _tmp_tunnel(tmp_path, monkeypatch):
    """把配置/运行文件指到临时目录，绝不碰真实 data/tunnel.json。"""
    monkeypatch.setattr(tunnel, "CONF_PATH", tmp_path / "tunnel.json")
    monkeypatch.setattr(tunnel, "RUN_DIR", tmp_path / "tunnel")
    monkeypatch.setattr(tunnel, "RUN_CONF", tmp_path / "tunnel" / "frpc.run.toml")
    monkeypatch.setattr(tunnel, "RUN_LOG", tmp_path / "tunnel" / "frpc.log")
    monkeypatch.setattr(tunnel, "PID_FILE", tmp_path / "tunnel" / "frpc.pid")
    monkeypatch.setattr(tunnel, "FRPC_PATH", tmp_path / "frp" / "frpc.exe")
    monkeypatch.setattr(tunnel, "_proc", None)
    yield tmp_path


def test_config_defaults_created_on_first_access(_tmp_tunnel):
    c = tunnel.config()
    assert c["serverAddr"] and c["remotePort"]
    assert (tunnel.CONF_PATH).is_file()          # 默认配置自动落盘（data/ 在 gitignore）
    assert tunnel.enabled() is True


def test_save_config_masks_token_in_status(_tmp_tunnel):
    tunnel.save_config({"remotePort": 19999, "token": "secret-token", "hacker": 1})
    st = tunnel.status()
    assert st["config"]["remotePort"] == 19999
    assert st["config"]["token"] == "•••"        # token 永远不回传明文
    assert "hacker" not in st["config"]          # 未知名键不收
    assert st["running"] is False
    assert st["frpc"] is False


def test_start_without_frpc_is_false_not_crash(_tmp_tunnel):
    assert tunnel.start() is False                # frpc.exe 不在 → 明确 False
    assert tunnel.running() is False


def test_stop_idempotent(_tmp_tunnel):
    tunnel.stop()                                 # 没起过也能 stop
    assert tunnel.running() is False


def test_run_config_written_with_local_port(_tmp_tunnel, monkeypatch):
    frpc = tunnel.FRPC_PATH
    frpc.parent.mkdir(parents=True, exist_ok=True)
    frpc.write_text("stub")
    # 起进程这步用假 frpc 会真的去连服务器——拦掉 Popen，只验证配置生成
    class FakePopen:
        def __init__(self, *a, **k):
            tunnel._proc_ref = self
            self.pid = 0
            self.returncode = None

        def poll(self):
            return 1  # 立即退出 → start 返回 False，但 run config 已写好
    monkeypatch.setattr(tunnel.subprocess, "Popen", FakePopen)
    assert tunnel.start(8123) is False
    toml = tunnel.RUN_CONF.read_text(encoding="utf-8")
    assert "localPort = 8123" in toml and "remotePort = 18080" in toml
    assert tunnel._write_run_config(8123).is_file()
    # json 序列化不炸（给 /api/tunnel 用）
    assert json.dumps(tunnel.status(), ensure_ascii=False)
