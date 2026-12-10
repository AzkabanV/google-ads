"""读写用户配置。密钥只放在用户目录，不进项目仓库。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def config_dir() -> Path:
    override = os.environ.get("ADS_AI_CONFIG_DIR")
    if override:
        path = Path(override)
    elif sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home())
        path = Path(base) / "ads-ai-assistant"
    else:
        path = Path.home() / ".ads-ai-assistant"
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_path() -> Path:
    return config_dir() / "config.json"


DEFAULT_CONFIG = {
    "api_base": "https://api.openai.com/v1",
    "api_key": "",
    "model": "gpt-4o-mini",
    "hotkey": "ctrl+alt+a",
    "apply_method": "editor",
    "auto_keep_proposals": True,
    "language": "zh",
    "account_db": "",
    "key_delay_sec": 0.45,
    "after_import_delay_sec": 1.3,
}


def load_config() -> dict:
    path = config_path()
    data = dict(DEFAULT_CONFIG)
    if path.exists():
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            stored = {}
        if isinstance(stored, dict):
            data.update({key: stored[key] for key in stored if key in DEFAULT_CONFIG})
    return data


def save_config(data: dict) -> None:
    path = config_path()
    payload = dict(DEFAULT_CONFIG)
    payload.update(data)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    if sys.platform != "win32":
        os.chmod(path, 0o600)
