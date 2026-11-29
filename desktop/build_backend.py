"""把 Python 后端打成单文件，供没有 Python 环境的桌面端使用。

用法（在仓库根目录）：
    python desktop/build_backend.py

为什么不用 PyInstaller 的默认分析：LangChain / LangGraph 大量使用动态 import，
默认扫描会漏模块，表现是"打包成功、启动 ModuleNotFoundError"。这里显式
collect 了运行时真正会加载的包；换版本后如果还缺，把模块名加进 COLLECT。

产物：desktop/release-backend/fastwork-backend(.exe)
把它放进安装包的 resources/backend/ 下，desktop/main.js 会优先使用。
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "desktop" / "release-backend"

COLLECT = [
    "uvicorn",
    "langchain",
    "langchain_core",
    "langchain_deepseek",
    "langgraph",
]


def main() -> int:
    py = sys.executable
    print(f"使用解释器：{py}")
    subprocess.run([py, "-m", "pip", "install", "--quiet", "pyinstaller"], check=True)

    cmd = [
        py,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name",
        "fastwork-backend",
        "--add-data",
        f"{ROOT / 'web' / 'out'}{';' if sys.platform == 'win32' else ':'}web/out",
        "--collect-submodules",
        "app",
        "--collect-submodules",
        "api",
    ]
    for pkg in COLLECT:
        cmd += ["--collect-all", pkg]
    cmd.append(str(ROOT / "desktop" / "backend_entry.py"))

    subprocess.run(cmd, cwd=ROOT, check=True)

    exe = "fastwork-backend.exe" if sys.platform == "win32" else "fastwork-backend"
    src = ROOT / "dist" / exe
    OUT.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, OUT / exe)
    print(f"已生成 {OUT / exe}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
