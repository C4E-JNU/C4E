"""测试全局隔离：跑测试不能碰用户自己的数据。

为什么需要这个文件（2026-12-01 修）：`tests/test_api.py` 是模块级
`client = TestClient(app)`，用的是**真实** settings —— 每跑一次测试，就会在你的
`data/checkpoints.sqlite` 里新建一个「[test] 任务」并改名成「[test] 改名」，
再在 `workspace/` 下建目录。跑十次留十个，还都是软删除，界面上看不出来但库里一堆。

conftest.py 在收集测试模块**之前**导入，所以这里设置的环境变量会被
`app.config.Settings` 读取到，所有没做单独隔离的测试自动落到临时目录。
单个测试仍可以用 monkeypatch 覆盖（例如 test_graph 会把 data_dir 指到它自己
建的库上），那一层优先级更高，互不冲突。

只改 sqlite 与 workspace，**不动 data_dir**：`data/providers.json`、
`data/memory/GLOBAL.md` 这些是产品默认数据的来源，测试要读的就是它们。
"""
from __future__ import annotations

import os
import shutil
import tempfile

_TMP_ROOT = tempfile.mkdtemp(prefix="fw2-tests-")

# setdefault：命令行里显式传了路径就以命令行为准（便于临时复现某个场景）
os.environ.setdefault("FW2_SQLITE_PATH", os.path.join(_TMP_ROOT, "checkpoints.sqlite"))
os.environ.setdefault("FW2_WORKSPACE", os.path.join(_TMP_ROOT, "workspace"))

import pytest  # noqa: E402 - 必须在设置环境变量之后导入（pytest 会触发收集）


@pytest.fixture(scope="session", autouse=True)
def _cleanup_tmp_root():
    """整轮测试结束后删掉临时根目录，别在 %TEMP% 里留一堆会话库。"""
    yield
    shutil.rmtree(_TMP_ROOT, ignore_errors=True)
