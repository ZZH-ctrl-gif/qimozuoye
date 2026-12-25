"""启动入口：准备本地业务数据，然后打开值班台窗口。

用法：
    python main.py
"""
from __future__ import annotations

from app.config import DB_PATH, SOURCE_DIR
from app.db import Store
from app.gui import run
from app.importer import import_sources


def prepare_store() -> Store:
    """第一次运行时把“值班资料”里的两份 CSV 导成本地数据。"""
    store = Store(DB_PATH)
    if not store.counts()["equipment"]:
        report = import_sources(store, SOURCE_DIR)
        print("已从值班资料导入：", report.summary())
    return store


if __name__ == "__main__":
    run(prepare_store())