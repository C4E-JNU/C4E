"""P0 补齐批次的测试：todo 清单、glob 找文件、后台任务、文件上传。

参照来源（主流核对结论，全部为共性能力）：
- todo_write：dsh packages/todo/tool-todo、ZCode TodoWrite/TaskList
- files_glob：dsh packages/fs/tool-fs-search 的 glob 工具、ZCode Glob
- 后台任务三件套：dsh packages/jobs（job_list/job_output/job_kill）+ bash 的
  run_in_background；ZCode 同参数 + TaskOutput/TaskStop
- 上传：dsh packages/client/file-upload、ZCode ai-elements/attachments
"""
import time
from pathlib import Path

from fastapi.testclient import TestClient

from api.main import app
from app import jobs
from app.config import settings
from app.tools import files_glob, todo_write

client = TestClient(app)


# ---- todo_write ----

def test_todo_write_roundtrip():
    ok = todo_write.invoke(
        {
            "todos": [
                {"content": "扫描目录", "status": "completed"},
                {"content": "写解析器", "status": "in_progress", "activeForm": "正在写解析器"},
                {"content": "跑测试", "status": "pending"},
            ]
        }
    )
    assert "3 项" in ok and "已完成 1" in ok and "写解析器" in ok


def test_todo_write_rejects_parallel_in_progress():
    bad = todo_write.invoke(
        {
            "todos": [
                {"content": "A", "status": "in_progress"},
                {"content": "B", "status": "in_progress"},
            ]
        }
    )
    assert "没写进去" in bad and "A" in bad and "B" in bad


def test_todo_write_rejects_bad_status_and_empty_content():
    assert "非法" in todo_write.invoke({"todos": [{"content": "A", "status": "done"}]})
    assert "缺少 content" in todo_write.invoke({"todos": [{"status": "pending"}]})


# ---- files_glob ----

def test_files_glob_finds_by_pattern_sorted_by_mtime(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "workspace", str(tmp_path / "ws"))
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.py").write_text("print(1)", encoding="utf-8")
    time.sleep(0.02)
    (ws / "b.py").write_text("print(2)", encoding="utf-8")
    (ws / "notes.md").write_text("# hi", encoding="utf-8")
    sub = ws / "node_modules"
    sub.mkdir()
    (sub / "c.py").write_text("noise", encoding="utf-8")

    out = files_glob.invoke({"pattern": "*.py", "path": "."})
    names = [line.split()[0] for line in out.splitlines()]
    assert "b.py" == names[0]  # 按修改时间倒序：后写的在前
    assert "a.py" in names
    assert all("node_modules" not in n for n in names)  # 依赖目录自动跳过

    out2 = files_glob.invoke({"pattern": "*.md", "path": "."})
    assert "notes.md" in out2


def test_files_glob_no_match():
    from app.config import settings as s

    empty = Path(s.workspace)
    empty.mkdir(parents=True, exist_ok=True)
    out = files_glob.invoke({"pattern": "*.不存在-ext", "path": "."})
    assert "无匹配" in out


# ---- 后台任务三件套 ----

def test_job_lifecycle_run_finish():
    r = jobs.start("python -c \"print('hello-job')\"")
    assert r["ok"] is True
    jid = str(r["id"])
    for _ in range(40):
        o = jobs.output(jid)
        if o["done"]:
            break
        time.sleep(0.2)
    o = jobs.output(jid)
    assert o["done"] and o["exitCode"] == 0
    assert "hello-job" in str(o["output"])
    listed = {j["id"] for j in jobs.list_jobs()}
    assert jid in listed


def test_job_kill_stops_running_process():
    r = jobs.start("python -c \"import time; time.sleep(60)\"")
    assert r["ok"] is True
    jid = str(r["id"])
    k = jobs.kill(jid)
    assert k["ok"] is True
    for _ in range(40):
        o = jobs.output(jid)
        if o["done"]:
            break
        time.sleep(0.2)
    assert jobs.output(jid)["done"] is True


def test_job_output_unknown_id():
    assert not jobs.output("job_none")["ok"]
    assert not jobs.kill("job_none")["ok"]


# ---- 上传 ----

def test_upload_saves_into_workspace_and_dedupes(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "workspace", str(tmp_path / "ws"))

    r1 = client.post(
        "/api/files/upload?root=",
        files={"file": ("hello.txt", b"first", "text/plain")},
    ).json()
    assert r1["path"] == "hello.txt"
    assert (tmp_path / "ws" / "hello.txt").read_bytes() == b"first"

    r2 = client.post(
        "/api/files/upload?root=",
        files={"file": ("hello.txt", b"second", "text/plain")},
    ).json()
    assert r2["path"] == "hello (1).txt"  # 重名不覆盖
    assert (tmp_path / "ws" / "hello.txt").read_bytes() == b"first"


def test_upload_rejects_path_escape_names(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "workspace", str(tmp_path / "ws"))
    r = client.post(
        "/api/files/upload?root=",
        files={"file": ("..\\evil.txt", b"x", "text/plain")},
    ).json()
    # basename 化后不该出现目录跳级
    assert ".." not in r.get("path", "..")
