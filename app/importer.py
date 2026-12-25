"""把值班资料里的两份 CSV 导入本地数据库。"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from .db import Equipment, Store

LEDGER_FILE = "设备台账.csv"
REGISTER_FILE = "借用登记簿.csv"

LEDGER_COLUMNS = ("资产编号", "设备名称", "型号或套件标识", "归位位置")
REGISTER_COLUMNS = (
    "登记页码行号",
    "资产编号",
    "借用人（化名）",
    "用途",
    "借出签认时间",
    "经手老师",
    "约定归还日",
    "点收签认时间",
    "点收老师",
)


@dataclass
class ImportReport:
    equipment: int = 0
    loans_added: int = 0
    loans_skipped: int = 0
    warnings: list[str] = field(default_factory=list)

    def merge(self, other: "ImportReport") -> "ImportReport":
        self.equipment += other.equipment
        self.loans_added += other.loans_added
        self.loans_skipped += other.loans_skipped
        self.warnings.extend(other.warnings)
        return self

    def summary(self) -> str:
        text = f"台账 {self.equipment} 条，登记新增 {self.loans_added} 笔，跳过 {self.loans_skipped} 笔"
        if self.warnings:
            text += "；" + "；".join(self.warnings)
        return text


def _rows(path: Path, columns: tuple[str, ...]) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [name for name in columns if name not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"{path.name} 缺少列：{'、'.join(missing)}")
        return [{k: (v or "").strip() for k, v in row.items() if k} for row in reader]


def import_ledger(store: Store, path: Path) -> ImportReport:
    report = ImportReport()
    items = [
        Equipment(
            asset_id=row["资产编号"].upper(),
            name=row["设备名称"],
            model=row["型号或套件标识"],
            location=row["归位位置"],
        )
        for row in _rows(path, LEDGER_COLUMNS)
        if row["资产编号"]
    ]
    report.equipment = store.save_equipment(items)
    return report


def import_register(store: Store, path: Path) -> ImportReport:
    report = ImportReport()
    open_seen: dict[str, str] = {}
    for row in _rows(path, REGISTER_COLUMNS):
        book_ref = row["登记页码行号"]
        asset_id = row["资产编号"].upper()
        borrower = row["借用人（化名）"]
        borrowed_at = row["借出签认时间"]
        returned_at = row["点收签认时间"]

        if store.equipment_by_id(asset_id) is None:
            report.warnings.append(f"{book_ref} 的资产编号 {asset_id} 不在台账，已跳过")
            report.loans_skipped += 1
            continue
        if not borrowed_at or not borrower:
            report.warnings.append(f"{book_ref} 缺借出时间或借用人，已跳过")
            report.loans_skipped += 1
            continue
        if returned_at and returned_at < borrowed_at:
            report.warnings.append(f"{book_ref} 点收时间早于借出时间，请核对")
        if not returned_at:
            if asset_id in open_seen:
                report.warnings.append(
                    f"{asset_id} 同时有 {open_seen[asset_id]} 与 {book_ref} 两笔未点收记录"
                )
            else:
                open_seen[asset_id] = book_ref

        added = store.add_imported_loan(
            asset_id=asset_id,
            borrower=borrower,
            purpose=row["用途"],
            borrowed_at=borrowed_at,
            teacher=row["经手老师"],
            due_date=row["约定归还日"],
            returned_at=returned_at,
            receive_teacher=row["点收老师"],
            book_ref=book_ref,
            source="import",
        )
        if added:
            report.loans_added += 1
        else:
            report.loans_skipped += 1
    return report


def import_sources(store: Store, source_dir: Path) -> ImportReport:
    """一次导入台账与登记簿；台账必须先导入。"""
    report = ImportReport()
    ledger, register = source_dir / LEDGER_FILE, source_dir / REGISTER_FILE
    if ledger.exists():
        report.merge(import_ledger(store, ledger))
    else:
        report.warnings.append(f"未找到 {LEDGER_FILE}")
    if register.exists():
        report.merge(import_register(store, register))
    else:
        report.warnings.append(f"未找到 {REGISTER_FILE}")
    return report