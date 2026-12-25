"""本机配置：数据库位置、值班资料来源、课程模型设置。"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

# 业务数据库只在本机，不进 Git（见 .gitignore）
DATA_DIR = Path(os.getenv("APP_DATA_DIR", BASE_DIR / "data"))
DB_PATH = DATA_DIR / "borrow.db"

# 值班资料（两份 CSV 从这里导入）
SOURCE_DIR = BASE_DIR / "值班资料"


def llm_setting() -> tuple[str, str, str]:
    """返回 (接口根路径, 密钥, 模型名)，未配置时三项为空串。"""
    return tuple(
        os.getenv("COURSE_" + name, "").strip()
        for name in ("BASE_URL", "API_KEY", "MODEL")
    )  # type: ignore[return-value]


def llm_ready() -> bool:
    url, key, model = llm_setting()
    return bool(url.startswith("https://") and key and model)