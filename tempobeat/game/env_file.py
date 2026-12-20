"""讀取遊戲筆電的 .env（範例見 deploy/laptop.env.example）。"""

from __future__ import annotations

import os
from pathlib import Path


def read_env(env_path: Path, *keys: str) -> dict[str, str]:
    """回傳指定的設定值，環境變數優先。沒有設定的是空字串。"""
    values: dict[str, str] = {}
    if env_path.is_file():
        # utf-8-sig：Windows 的記事本可能會在檔案開頭加上 BOM
        for line in env_path.read_text(encoding="utf-8-sig").splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.lstrip().startswith("#"):
                values[key.strip()] = value.strip().strip("\"'")
    return {key: os.environ.get(key, "").strip() or values.get(key, "") for key in keys}
