"""在 macOS 上构建运营用的 Mac 通用应用和 Windows x64 安装程序。"""

import argparse
import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import zipfile
from importlib.metadata import distribution
from pathlib import Path

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
DIST = ROOT / "dist"
NAME = "Google Ads 文案助手"


def icons():
    image = Image.new("RGBA", (1024, 1024))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((66, 66, 958, 958), 210, "#2357c7")
    draw.rounded_rectangle((255, 201, 731, 812), 74, "white")
    for y, end in [(354, 640), (467, 572), (580, 495)]:
        draw.rounded_rectangle((340, y, end, y + 46), 23, "#2357c7")
    draw.polygon([(707, 432), (767, 590), (910, 650), (767, 710),
                  (707, 868), (647, 710), (504, 650), (647, 590)], "#29d5b1")
    image.save(BUILD / "assistant.icns")
    image.save(BUILD / "assistant.ico", sizes=[(n, n) for n in (16, 32, 48, 64, 128, 256)])


def licenses(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("pynput", "certifi", "six"):
        package = distribution(name)
        for file in package.files:
            if file.name.startswith(("COPYING", "LICENSE")):
                shutil.copyfile(package.locate_file(file), folder / f"{name}-{file.name}")


def mac():
    stage = BUILD / "mac"
    app = stage / f"{NAME}.app"
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--windowed", "--onedir",
        "--name", NAME, "--target-arch", "universal2", "--icon", str(BUILD / "assistant.icns"),
        "--osx-bundle-identifier", "com.adsassistant.copywriter",
        "--hidden-import", "pynput.keyboard._darwin", "--hidden-import", "pynput.mouse._darwin",
        "--exclude-module", "PIL", "--collect-data", "certifi",
        "--specpath", str(BUILD), "--workpath", str(BUILD / "pyinstaller"),
        "--distpath", str(stage), str(ROOT / "ads_assistant/__main__.py"),
    ], check=True)
    notices = app / "Contents/Resources/licenses"
    licenses(notices)
    shutil.copyfile(Path(sysconfig.get_path("stdlib")) / "LICENSE.txt", notices / "Python.txt")
    subprocess.run(["plutil", "-replace", "NSAppleEventsUsageDescription", "-string",
                    "需要切换至 Google Ads Editor，读取选中广告并应用你确认的文案。",
                    str(app / "Contents/Info.plist")], check=True)
    subprocess.run(["codesign", "--force", "--sign", "-", str(app)], check=True)
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    # 保留框架符号链接，但不把资源分叉写成 ._ 文件，否则部分解压工具会破坏签名。
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        archive = Path(tmp) / f"{NAME}-Mac.zip"
        unpacked = Path(tmp) / "unpacked"
        subprocess.run(["ditto", "-c", "-k", "--norsrc", "--keepParent", str(app), str(archive)], check=True)
        with zipfile.ZipFile(archive) as package:
            if any(Path(name).name.startswith("._") for name in package.namelist()):
                raise RuntimeError("Mac 压缩包包含额外的资源文件，未替换原分发包。")
        subprocess.run(["ditto", "-x", "-k", str(archive), str(unpacked)], check=True)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(unpacked / app.name)], check=True)
        archive.replace(DIST / archive.name)


def windows():
    import pbs_installer

    # 单独下载带 Tcl/Tk 的 Windows 运行时，绝不把 Mac 的解释器或二进制扩展带进去。
    runtime = BUILD / "win-python"
    if not runtime.exists():
        pbs_installer.install("3.13", runtime, arch="x86_64", platform="windows")
    for path in ("pythonw.exe", "DLLs/_tkinter.pyd", "tcl/tk8.6/tk.tcl", "tcl/tcl8.6/init.tcl"):
        if not (runtime / path).is_file():
            raise RuntimeError(f"Windows 运行库不完整：{path}")
    packages = BUILD / "win-packages"
    if packages.exists():
        shutil.rmtree(packages)
    # 只复制项目源码和三个跨平台纯 Python 依赖；不带构建工具、配置、日志和账户文件。
    packages.mkdir()
    code = packages / "ads_assistant"
    code.mkdir()
    for file in (ROOT / "ads_assistant").glob("*.py"):
        shutil.copyfile(file, code / file.name)
    for name in ("pynput", "certifi", "six"):
        package = distribution(name)
        for file in package.files:
            if file.suffix not in (".py", ".pem") or file.parts[0] not in (name, "six.py"):
                continue
            target = packages / file
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(package.locate_file(file), target)
    licenses(packages / "licenses")
    subprocess.run(["makensis", "-V2", "release/windows.nsi"], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=["mac", "windows", "all"], default="all", nargs="?")
    target = parser.parse_args().target
    os.chdir(ROOT)
    BUILD.mkdir(exist_ok=True)
    DIST.mkdir(exist_ok=True)
    guide = (ROOT / "release/使用说明.txt").read_text(encoding="utf-8")
    (DIST / "使用说明.txt").write_text(guide, encoding="utf-8-sig", newline="\r\n")
    icons()
    if target in ("mac", "all"):
        mac()
    if target in ("windows", "all"):
        windows()
