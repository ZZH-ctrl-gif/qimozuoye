"""借还业务规则：能不能借、点收归还、在借与历史查询。"""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from .db import Loan, Store

STAMP_FORMAT = "%Y-%m-%d %H:%M"


class BusinessError(Exception):
    """业务规则不满足时抛出，界面直接展示这句话。"""


def stamp(moment: Optional[datetime] = None) -> str:
    return (moment or datetime.now()).strftime(STAMP_FORMAT)


def parse_day(text: Optional[str]) -> Optional[str]:
    """归期只接受 YYYY-MM-DD 或留空（留空表示没有约定）。"""
    value = (text or "").strip()
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date().isoformat()
    except ValueError as exc:
        raise BusinessError(f"约定归还日应写成 2026-12-21 这样的日期，或留空：{value}") from exc


def lend(
    store: Store,
    asset_id: str,
    borrower: str,
    purpose: str = "",
    due_date: Optional[str] = None,
    teacher: str = "",
    moment: Optional[datetime] = None,
) -> Loan:
    """办理借出：确认设备与借用人，记下交付时间。"""
    asset_id = (asset_id or "").strip().upper()
    borrower = (borrower or "").strip()
    if not asset_id:
        raise BusinessError("请先确认资产编号")
    if store.equipment_by_id(asset_id) is None:
        raise BusinessError(f"资产编号 {asset_id} 不在设备台账")
    if not borrower:
        raise BusinessError("请填写借用人")

    open_loan = store.open_loan(asset_id)
    if open_loan is not None:
        raise BusinessError(
            f"{asset_id} 还没有点收：{open_loan.borrower} 于 {open_loan.borrowed_at} 借出，"
            "未收回不能再次借出"
        )

    due = parse_day(due_date)
    now = stamp(moment)
    if due and due < now[:10]:
        raise BusinessError(f"约定归还日 {due} 早于借出日期 {now[:10]}")

    loan_id = store.add_loan(
        asset_id=asset_id,
        borrower=borrower,
        purpose=purpose,
        borrowed_at=now,
        teacher=teacher,
        due_date=due,
        source="manual",
    )
    return store.get_loan(loan_id)  # type: ignore[return-value]


def receive(
    store: Store,
    asset_id: str,
    receive_teacher: str = "",
    moment: Optional[datetime] = None,
) -> Loan:
    """点收归还：只对当前在外借的设备有效，记下实际收回时间。"""
    asset_id = (asset_id or "").strip().upper()
    open_loan = store.open_loan(asset_id)
    if open_loan is None:
        raise BusinessError(f"{asset_id} 当前不在外借状态，无法点收（请核对编号）")
    now = stamp(moment)
    if now < open_loan.borrowed_at:
        raise BusinessError(f"点收时间 {now} 早于借出时间 {open_loan.borrowed_at}")
    store.close_loan(open_loan.id, now, receive_teacher)
    return store.get_loan(open_loan.id)  # type: ignore[return-value]


def update_due(store: Store, loan_id: int, due_date: Optional[str],
               moment: Optional[datetime] = None) -> Loan:
    """更正约定归还日：已点收的记录不再改，避免改写历史事实。"""
    loan = store.get_loan(loan_id)
    if loan is None:
        raise BusinessError(f"找不到登记 #{loan_id}")
    if not loan.is_open:
        raise BusinessError(f"{loan.asset_id} 已于 {loan.returned_at} 点收，历史记录不再更改归期")
    due = parse_day(due_date)
    if due and due < stamp(moment)[:10]:
        raise BusinessError(f"约定归还日 {due} 已经过去，如需保留请按实际约定填写")
    store.set_due_date(loan_id, due)
    return store.get_loan(loan_id)  # type: ignore[return-value]


def outstanding(store: Store, today: Optional[date] = None) -> list[dict]:
    """当前还在外面的设备，含逾期判断。"""
    today = today or date.today()
    rows = []
    for loan in store.open_loans():
        equipment = store.equipment_by_id(loan.asset_id)
        rows.append(
            {
                "id": loan.id,
                "asset_id": loan.asset_id,
                "name": equipment.name if equipment else "",
                "model": equipment.model if equipment else "",
                "borrower": loan.borrower,
                "purpose": loan.purpose,
                "borrowed_at": loan.borrowed_at,
                "due_date": loan.due_date or "",
                "teacher": loan.teacher,
                "status": _status(loan.due_date, today),
            }
        )
    return rows


def _status(due_date: Optional[str], today: date) -> str:
    if not due_date:
        return "归期未知"
    due = date.fromisoformat(due_date)
    if due < today:
        return f"逾期 {(today - due).days} 天"
    if due == today:
        return "今日到期"
    return "在借"


def history_of_asset(store: Store, asset_id: str) -> list[dict]:
    """按设备查历史：以前借给过谁、什么时候借走、实际什么时候还。"""
    return [_history_row(loan) for loan in store.loans_of_asset(asset_id)]


def history_of_borrower(store: Store, borrower: str) -> list[dict]:
    return [_history_row(loan) for loan in store.loans_of_borrower(borrower)]


def recent(store: Store, limit: int = 300) -> list[dict]:
    return [_history_row(loan) for loan in store.recent_loans(limit)]


def _history_row(loan: Loan) -> dict:
    return {
        "id": loan.id,
        "asset_id": loan.asset_id,
        "borrower": loan.borrower,
        "purpose": loan.purpose,
        "borrowed_at": loan.borrowed_at,
        "teacher": loan.teacher,
        "due_date": loan.due_date or "",
        "returned_at": loan.returned_at or "",
        "receive_teacher": loan.receive_teacher,
        "book_ref": loan.book_ref or "",
        "status": "已归还" if not loan.is_open else "未归还",
    }