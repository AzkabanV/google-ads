"""定位 Google Ads Editor 的程序和本地账户库。"""

from __future__ import annotations

import sys
from pathlib import Path


def editor_data_roots(platform: str, home: Path, environ: dict[str, str]) -> list[Path]:
    """官方文档和各版本目录名都不完全一样，这里把常见位置都列出来。"""
    if platform == "win32":
        local = environ.get("LOCALAPPDATA") or str(home / "AppData" / "Local")
        roaming = environ.get("APPDATA") or str(home / "AppData" / "Roaming")
        bases = [Path(local) / "Google", Path(roaming) / "Google"]
    else:
        bases = [
            home / "Library" / "Application Support" / "Google",
            home / ".config" / "Google",
        ]
    names = (
        "Google-Ads-Editor",
        "Google-AdWords-Editor",
        "Google-Google Ads-Editor",
        "Google Ads Editor",
    )
    return [base / name for base in bases for name in names]


def editor_app_candidates(platform: str, home: Path, environ: dict[str, str]) -> list[Path]:
    if platform == "win32":
        roots = [
            environ.get("ProgramFiles", r"C:\Program Files"),
            environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
            environ.get("LOCALAPPDATA", ""),
        ]
        relative = (
            Path("Google") / "Google Ads Editor",
            Path("Google") / "Google AdWords Editor",
        )
        exe_names = (
            "googleadseditor.exe",
            "GoogleAdsEditor.exe",
            "Google Ads Editor.exe",
            "adwordseditor.exe",
        )
        found: list[Path] = []
        for root in roots:
            if not root:
                continue
            for rel in relative:
                for exe in exe_names:
                    found.append(Path(root) / rel / exe)
        return found
    names = ("Google Ads Editor.app", "Google AdWords Editor.app")
    return [Path(folder) / name for folder in ("/Applications", home / "Applications") for name in names]


def find_editor_app(platform: str | None = None, home: Path | None = None, environ: dict[str, str] | None = None) -> Path | None:
    platform = platform or sys.platform
    home = home or Path.home()
    environ = environ if environ is not None else dict(os_environ())
    for path in editor_app_candidates(platform, home, environ):
        if path.exists():
            return path
    if platform == "win32":
        located = _windows_registry_exe()
        if located:
            return located
    return None


def find_account_databases(
    platform: str | None = None,
    home: Path | None = None,
    environ: dict[str, str] | None = None,
    preferred: str = "",
) -> list[Path]:
    """返回账户库路径，最近修改的排在前面。"""
    if preferred:
        chosen = Path(preferred).expanduser()
        return [chosen] if chosen.exists() else []
    platform = platform or sys.platform
    home = home or Path.home()
    environ = environ if environ is not None else dict(os_environ())
    found: list[Path] = []
    for root in editor_data_roots(platform, home, environ):
        if not root.exists():
            continue
        found.extend(root.rglob("ape_*.db"))
        found.extend(root.rglob("*.sqlite"))
    unique = {path.resolve(): path for path in found if path.is_file()}
    return sorted(unique.values(), key=lambda item: item.stat().st_mtime, reverse=True)


def os_environ() -> dict[str, str]:
    import os

    return dict(os.environ)


def _windows_registry_exe() -> Path | None:
    if sys.platform != "win32":
        return None
    import winreg

    uninstall_roots = (
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    for hive, subkey in uninstall_roots:
        try:
            with winreg.OpenKey(hive, subkey) as root:
                count = winreg.QueryInfoKey(root)[0]
                for index in range(count):
                    try:
                        name = winreg.EnumKey(root, index)
                        with winreg.OpenKey(root, name) as item:
                            display = _reg_value(item, "DisplayName")
                            if "google ads editor" not in display.lower() and "adwords editor" not in display.lower():
                                continue
                            location = _reg_value(item, "InstallLocation")
                            display_icon = _reg_value(item, "DisplayIcon")
                    except OSError:
                        continue
                    for raw in (display_icon, location):
                        if not raw:
                            continue
                        candidate = Path(raw.split(",")[0].strip().strip('"'))
                        if candidate.is_file() and candidate.suffix.lower() == ".exe":
                            return candidate
                        if candidate.is_dir():
                            for exe_name in ("googleadseditor.exe", "Google Ads Editor.exe"):
                                exe = candidate / exe_name
                                if exe.is_file():
                                    return exe
        except OSError:
            continue
    return None


def _reg_value(key, name: str) -> str:
    import winreg

    try:
        value, _ = winreg.QueryValueEx(key, name)
    except OSError:
        return ""
    return str(value or "")
