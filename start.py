"""选择带 Tk 的 Python，再启动文案助手。Windows 和 macOS 都用这个入口。

虚拟环境里的 Python 经常没有图形界面。这时会改用带 Tk 的解释器，
并把 requirements.txt 安装到那个解释器，避免依赖装错地方。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def has_tk(executable: str) -> bool:
    # 只 import tkinter 不够。系统自带的 Python 3.9 在 macOS 26 上创建窗口会直接中止。
    script = "import tkinter; root = tkinter.Tk(); root.withdraw(); root.destroy()"
    result = subprocess.run([executable, "-c", script], capture_output=True, check=False)
    return result.returncode == 0


def candidates() -> list[str]:
    found = [sys.executable]
    for name in ("python3", "python", "py"):
        located = shutil.which(name)
        if located:
            found.append(located)
    found.extend(
        [
            "/usr/local/bin/python3",
            "/Library/Frameworks/Python.framework/Versions/3.10/bin/python3",
            "/usr/bin/python3",
            r"C:\Users\%USERNAME%\AppData\Local\Programs\Python\Python313\python.exe",
        ]
    )
    unique: list[str] = []
    for item in found:
        path = os.path.expandvars(item)
        if path and path not in unique and Path(path).exists():
            unique.append(path)
    return unique


def main() -> None:
    root = Path(__file__).resolve().parent
    os.chdir(root)
    if _current_has_tk() and _current_has_module("pynput"):
        from ads_assistant.app import main as run

        run()
        return

    tk_python = ""
    for executable in candidates():
        if not has_tk(executable):
            continue
        if not tk_python:
            tk_python = executable
        if _can_import(executable, "pynput"):
            _launch(executable)
            return

    if _current_has_tk():
        _install_requirements(sys.executable)
        from ads_assistant.app import main as run

        run()
        return
    if not tk_python:
        print("没有找到带 Tk 的 Python。macOS 可用 /usr/bin/python3 或 python.org 安装包；Windows 安装 Python 时请勾选 tcl/tk。")
        sys.exit(1)
    _install_requirements(tk_python)
    _launch(tk_python)


def _launch(executable: str) -> None:
    if _same_executable(executable):
        from ads_assistant.app import main as run

        run()
        return
    script = str(Path(__file__).resolve())
    os.execv(executable, [executable, script, *sys.argv[1:]])


def _install_requirements(executable: str) -> None:
    requirements = Path(__file__).resolve().parent / "requirements.txt"
    print(f"正在为图形界面使用的 Python 安装依赖：{executable}")
    command = [executable, "-m", "pip", "install", "-r", str(requirements)]
    result = subprocess.run(command, check=False)
    if result.returncode != 0:
        result = subprocess.run([*command[:3], "--user", *command[3:]], check=False)
    if result.returncode != 0 or not _can_import(executable, "pynput"):
        print("依赖没有装上。请执行：")
        print(f'"{executable}" -m pip install -r "{requirements}"')
        sys.exit(result.returncode or 1)


def _can_import(executable: str, module: str) -> bool:
    result = subprocess.run([executable, "-c", f"import {module}"], capture_output=True, check=False)
    return result.returncode == 0


def _current_has_tk() -> bool:
    return _current_has_module("tkinter")


def _current_has_module(module: str) -> bool:
    try:
        __import__(module)
    except Exception:
        return False
    return True


def _same_executable(executable: str) -> bool:
    try:
        return os.path.samefile(executable, sys.executable)
    except OSError:
        return os.path.abspath(executable) == os.path.abspath(sys.executable)


if __name__ == "__main__":
    main()
