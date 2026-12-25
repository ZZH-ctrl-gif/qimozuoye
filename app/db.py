"""本地持久化（SQLite）：设备台账、借还登记、各类查询。"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS equipment (
    asset_id TEXT PRIMARY KEY,
    name     TEXT NOT NULL,
    model    TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS loan (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_id        TEXT NOT NULL REFERENCES equipment(asset_id),
    borrower        TEXT NOT NULL,
    purpose         TEXT NOT NULL DEFAULT '',
    borrowed_at     TEXT NOT NULL,           -- 借出签认时间
    teacher         TEXT NOT NULL DEFAULT '',-- 经手老师
    due_date        TEXT,                    -- 约定归还日，NULL 表示没有约定
    returned_at     TEXT,                     -- 点收签认时间，NULL 表示尚未收回
    receive_teacher TEXT NOT NULL DEFAULT '',-- 点收老师
    book_ref        TEXT,                    -- 登记页码行号，人工登记为空
    source          TEXT NOT NULL DEFAULT 'manual'
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_loan_book_ref
    ON loan(book_ref) WHERE book_ref IS NOT NULL;
CREATE INDEX IF NOT EXISTS ix_loan_asset ON loan(asset_id);
CREATE INDEX IF NOT EXISTS ix_loan_borrower ON loan(borrower);
"""


@dataclass(frozen=True)
class Equipment:
    asset_id: str
    name: str
    model: str = ""
    location: str = ""


@dataclass(frozen=True)
class Loan:
    id: int
    asset_id: str
    borrower: str
    purpose: str
    borrowed_at: str
    teacher: str
    due_date: Optional[str]
    returned_at: Optional[str]
    receive_teacher: str
    book_ref: Optional[str]
    source: str

    @property
    def is_open(self) -> bool:
        return self.returned_at is None


def _loan(row: sqlite3.Row) -> Loan:
    return Loan(
        id=row["id"],
        asset_id=row["asset_id"],
        borrower=row["borrower"],
        purpose=row["purpose"],
        borrowed_at=row["borrowed_at"],
        teacher=row["teacher"],
        due_date=row["due_date"],
        returned_at=row["returned_at"],
        receive_teacher=row["receive_teacher"],
        book_ref=row["book_ref"],
        source=row["source"],
    )


class Store:
    """界面与业务层只通过这里读写数据。"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---------- 台账 ----------
    def save_equipment(self, items: Iterable[Equipment]) -> int:
        """新增或更新台账，返回写入条数。"""
        rows = [(e.asset_id, e.name, e.model, e.location) for e in items]
        self.conn.executemany(
            "INSERT INTO equipment(asset_id, name, model, location) VALUES(?,?,?,?) "
            "ON CONFLICT(asset_id) DO UPDATE SET "
            "name=excluded.name, model=excluded.model, location=excluded.location",
            rows,
        )
        self.conn.commit()
        return len(rows)

    def equipment(self) -> list[Equipment]:
        rows = self.conn.execute(
            "SELECT asset_id, name, model, location FROM equipment ORDER BY asset_id"
        )
        return [Equipment(r["asset_id"], r["name"], r["model"], r["location"]) for r in rows]

    def equipment_ids(self) -> list[str]:
        return [e.asset_id for e in self.equipment()]

    def equipment_by_id(self, asset_id: str) -> Optional[Equipment]:
        row = self.conn.execute(
            "SELECT asset_id, name, model, location FROM equipment WHERE asset_id = ?",
            (asset_id.strip().upper(),),
        ).fetchone()
        return Equipment(row["asset_id"], row["name"], row["model"], row["location"]) if row else None

    # ---------- 登记 ----------
    def add_loan(
        self,
        asset_id: str,
        borrower: str,
        borrowed_at: str,
        purpose: str = "",
        teacher: str = "",
        due_date: Optional[str] = None,
        book_ref: Optional[str] = None,
        source: str = "manual",
        returned_at: Optional[str] = None,
        receive_teacher: str = "",
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO loan(asset_id, borrower, purpose, borrowed_at, teacher, due_date,"
            " returned_at, receive_teacher, book_ref, source) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (
                asset_id.strip().upper(),
                borrower.strip(),
                purpose.strip(),
                borrowed_at,
                teacher.strip(),
                due_date or None,
                returned_at or None,
                receive_teacher.strip(),
                book_ref,
                source,
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def add_imported_loan(self, **kwargs) -> bool:
        """按登记页码行号幂等导入；已导入过的行返回 False。"""
        book_ref = kwargs.get("book_ref")
        if book_ref and self.conn.execute(
            "SELECT 1 FROM loan WHERE book_ref = ?", (book_ref,)
        ).fetchone():
            return False
        self.add_loan(**kwargs)
        return True

    def get_loan(self, loan_id: int) -> Optional[Loan]:
        row = self.conn.execute("SELECT * FROM loan WHERE id = ?", (loan_id,)).fetchone()
        return _loan(row) if row else None

    def open_loan(self, asset_id: str) -> Optional[Loan]:
        row = self.conn.execute(
            "SELECT * FROM loan WHERE asset_id = ? AND returned_at IS NULL "
            "ORDER BY borrowed_at DESC, id DESC LIMIT 1",
            (asset_id.strip().upper(),),
        ).fetchone()
        return _loan(row) if row else None

    def open_loans(self) -> list[Loan]:
        rows = self.conn.execute(
            "SELECT * FROM loan WHERE returned_at IS NULL ORDER BY borrowed_at, id"
        )
        return [_loan(r) for r in rows]

    def loans_of_asset(self, asset_id: str) -> list[Loan]:
        rows = self.conn.execute(
            "SELECT * FROM loan WHERE asset_id = ? ORDER BY borrowed_at DESC, id DESC",
            (asset_id.strip().upper(),),
        )
        return [_loan(r) for r in rows]

    def loans_of_borrower(self, borrower: str) -> list[Loan]:
        rows = self.conn.execute(
            "SELECT * FROM loan WHERE borrower = ? ORDER BY borrowed_at DESC, id DESC",
            (borrower.strip(),),
        )
        return [_loan(r) for r in rows]

    def recent_loans(self, limit: int = 300) -> list[Loan]:
        rows = self.conn.execute(
            "SELECT * FROM loan ORDER BY borrowed_at DESC, id DESC LIMIT ?", (limit,)
        )
        return [_loan(r) for r in rows]

    def close_loan(self, loan_id: int, returned_at: str, receive_teacher: str = "") -> None:
        self.conn.execute(
            "UPDATE loan SET returned_at = ?, receive_teacher = ? WHERE id = ?",
            (returned_at, receive_teacher.strip(), loan_id),
        )
        self.conn.commit()

    def set_due_date(self, loan_id: int, due_date: Optional[str]) -> None:
        self.conn.execute(
            "UPDATE loan SET due_date = ? WHERE id = ?", (due_date or None, loan_id)
        )
        self.conn.commit()

    def borrowers(self) -> list[str]:
        rows = self.conn.execute("SELECT DISTINCT borrower FROM loan ORDER BY borrower")
        return [r["borrower"] for r in rows]

    def counts(self) -> dict[str, int]:
        one = lambda sql: int(self.conn.execute(sql).fetchone()[0])  # noqa: E731
        return {
            "equipment": one("SELECT COUNT(*) FROM equipment"),
            "loans": one("SELECT COUNT(*) FROM loan"),
            "open": one("SELECT COUNT(*) FROM loan WHERE returned_at IS NULL"),
        }