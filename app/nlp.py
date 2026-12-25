"""AI 整理：把一句话整理成有依据的借用信息。

- 配好课程模型（.env）时走真实接口；
- 没有凭据时用本模块的离线替身（规则解析）跑通同一套核对流程；
- 整理不出依据的部分记入 issues，界面据此禁止提交，整理失败不会被当成成功。
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional
from urllib.error import URLError
from urllib.request import Request, urlopen

from .config import llm_ready, llm_setting
from .db import Store

ASSET_PATTERN = re.compile(r"([A-Za-z]{2})\s*[-－—–_]\s*(\d{1,2})")
RETURN_PATTERN = re.compile(r"(?:送|交|还|放|装|带)回|归还|点收|放到|放在|送来|送过去|收下了")
BORROW_PATTERN = re.compile(r"(?:想|要|来|能|帮).{0,4}?(?:借|领|拿)|借用|领取|领用")
BORROWER_PATTERN = re.compile(
    r"([\u4e00-\u9fa5]{2,4}?)(?:同学)?(?:想|要|说|来|把|刚|帮)?(?:借|领|拿|送回|归还|交回|放回|放到|放在|点收)"
)
UNKNOWN_DUE_PATTERN = re.compile(r"没(?:有)?(?:定|说|约)|还没|未定|不确定|再说|看排课|等.{0,6}通知|等.{0,6}排好")

PURPOSE_WORDS = (
    "串口调试", "蓝牙控制", "Wi-Fi配网", "配网", "定时采样", "环境采样", "温室记录", "机柜测温",
    "量供电电压", "电池电压实测", "查排线通断", "巡线调参", "避障调试", "小车避障", "倒车提醒",
    "距离标定", "亮度触发", "自动夜灯", "采光对比", "动作编排", "姿态模仿", "迎宾演示", "舞蹈联调",
    "语音唤醒", "手势控制", "搬运演示", "联调", "标定", "避障", "采样", "测温", "演示", "调试",
)
PURPOSE_PATTERN = re.compile(r"(?:用途|用来|用于|做|测)[:：]?\s*([\u4e00-\u9fa5A-Za-z0-9]{2,10})")

WEEKDAYS = "一二三四五六日天"


@dataclass
class Draft:
    raw: str
    kind: Optional[str] = None          # borrow / return
    asset_id: Optional[str] = None
    borrower: Optional[str] = None
    purpose: Optional[str] = None
    due_date: Optional[str] = None
    evidence: dict[str, str] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)   # 致命：缺依据，不能提交
    notes: list[str] = field(default_factory=list)    # 提示：可以人工核对后提交
    source: str = "offline"                           # offline / llm

    @property
    def ready(self) -> bool:
        return not self.issues and bool(self.kind and self.asset_id)


def make_draft(text: str, store: Store, today: Optional[date] = None) -> Draft:
    """优先真实模型；未配置时用离线替身。模型失败不静默兜底，交给界面提示。"""
    today = today or date.today()
    if not llm_ready():
        return parse_offline(text, store, today)
    try:
        payload = _call_llm(text, today)
    except Exception as exc:  # 网络/解析失败都算整理失败
        return Draft(
            raw=text,
            source="llm",
            issues=[f"模型调用或返回解析未完成：{exc}"],
            notes=["可点“改用离线解析”继续核对，或稍后重试。"],
        )
    draft = Draft(
        raw=text,
        kind=_normalize_kind(payload.get("kind")),
        asset_id=_normalize_asset(str(payload.get("asset_id") or "")),
        borrower=(str(payload.get("borrower")) .strip() if payload.get("borrower") else None),
        purpose=(str(payload.get("purpose")).strip() if payload.get("purpose") else None),
        due_date=_normalize_day(str(payload.get("due_date") or "")),
        evidence={k: str(v) for k, v in (payload.get("evidence") or {}).items() if v},
        source="llm",
    )
    if not draft.kind:
        draft.issues.append("模型没能判断是借出还是归还")
    if not draft.asset_id:
        draft.issues.append("模型没能给出资产编号")
    return _cross_check(draft, store, today)


def parse_offline(text: str, store: Store, today: Optional[date] = None) -> Draft:
    """离线替身：按编号、化名、日期表达和借还词做规则解析。"""
    today = today or date.today()
    draft = Draft(raw=text, source="offline")
    text = text.strip()
    if not text:
        draft.issues.append("请先输入一句话")
        return draft

    _detect_kind(draft, text)
    _detect_asset(draft, text, store)
    _detect_borrower(draft, text, store)
    _detect_purpose(draft, text)
    _detect_due(draft, text, today)
    return _cross_check(draft, store, today)


# ---------- 离线解析细节 ----------
def _detect_kind(draft: Draft, text: str) -> None:
    is_return = bool(RETURN_PATTERN.search(text))
    is_borrow = bool(BORROW_PATTERN.search(text))
    if is_return and is_borrow:
        draft.issues.append("这句话同时像借出和归还，请人工确认后再办理")
        draft.evidence["kind"] = "借还词都有"
    elif is_return:
        draft.kind = "return"
        draft.evidence["kind"] = RETURN_PATTERN.search(text).group(0)  # type: ignore[union-attr]
    elif is_borrow:
        draft.kind = "borrow"
        draft.evidence["kind"] = BORROW_PATTERN.search(text).group(0)  # type: ignore[union-attr]
    else:
        fallback = re.search(r"借|领|拿", text)
        if fallback:
            draft.kind = "borrow"
            draft.evidence["kind"] = fallback.group(0)
        else:
            draft.issues.append("看不出是借出还是归还，请补充“借/领”或“送回/点收”等说法")


def _detect_asset(draft: Draft, text: str, store: Store) -> None:
    found: list[str] = []
    for raw in ASSET_PATTERN.finditer(text):
        asset_id = f"{raw.group(1).upper()}-{int(raw.group(2)):02d}"
        if asset_id not in found:
            found.append(asset_id)

    if found:
        if len(found) > 1:
            draft.notes.append(f"原文出现多个编号（{'、'.join(found)}），已取最后一个，请核对")
        asset_id = found[-1]
        if store.equipment_by_id(asset_id) is None:
            draft.issues.append(f"编号 {asset_id} 不在设备台账")
            return
        draft.asset_id = asset_id
        draft.evidence["asset_id"] = "编号 " + asset_id
        return

    candidates = _candidates_by_name(text, store, draft.kind)
    if not candidates:
        draft.issues.append("没有找到资产编号（如 DK-01、US-04），也认不出设备名称")
        return
    if len(candidates) == 1:
        draft.asset_id = candidates[0].asset_id
        draft.evidence["asset_id"] = f"按设备名推得唯一候选 {candidates[0].asset_id}"
        draft.notes.append("原文没写编号，已按设备名取唯一候选，请核对")
        return
    draft.issues.append(
        "只说了设备种类，没能确定是哪一件：" + "、".join(e.asset_id for e in candidates[:8])
        + ("……" if len(candidates) > 8 else "") + "。请补上资产编号"
    )


def _candidates_by_name(text: str, store: Store, kind: Optional[str]):
    """按设备名称/型号在原文里找出候选；归还只看当前在外借的。"""
    hits = [
        equipment
        for equipment in store.equipment()
        if equipment.name in text or (equipment.model and equipment.model in text)
    ]
    if kind == "return":
        if hits:
            open_ids = {loan.asset_id for loan in store.open_loans()}
            hits = [e for e in hits if e.asset_id in open_ids] or hits
        else:
            hits = [e for e in store.equipment() if e.asset_id in {l.asset_id for l in store.open_loans()}]
    return hits


def _detect_borrower(draft: Draft, text: str, store: Store) -> None:
    known = [name for name in store.borrowers() if name and name in text]
    if known:
        if len(known) > 1:
            draft.notes.append(f"原文出现多个借用人（{'、'.join(known)}），已取第一个，请核对")
        draft.borrower = known[0]
        draft.evidence["borrower"] = "化名 " + known[0]
        return
    match = BORROWER_PATTERN.search(text)
    if match:
        name = match.group(1)
        for suffix in ("想", "要", "说", "来", "把", "刚", "帮"):
            if len(name) > 2 and name.endswith(suffix):
                name = name[: -1]
        draft.borrower = name
        draft.evidence["borrower"] = match.group(0)
        draft.notes.append(f"“{name}”不在历史化名里，请确认是新借用人")
        return
    if draft.kind == "borrow":
        draft.issues.append("没有找到借用人")


def _detect_purpose(draft: Draft, text: str) -> None:
    for word in PURPOSE_WORDS:
        if word in text:
            draft.purpose = word
            draft.evidence["purpose"] = word
            return
    match = PURPOSE_PATTERN.search(text)
    if match:
        draft.purpose = match.group(1)
        draft.evidence["purpose"] = match.group(0)
        return
    draft.notes.append("用途未识别，可以留空或手动补写")


def _detect_due(draft: Draft, text: str, today: date) -> None:
    if draft.kind == "return":
        return
    if UNKNOWN_DUE_PATTERN.search(text):
        draft.evidence["due_date"] = UNKNOWN_DUE_PATTERN.search(text).group(0)  # type: ignore[union-attr]
        draft.notes.append("原文说归期未定，按“没有约定”留空")
        return

    due, quote = _parse_day(text, today)
    if due:
        draft.due_date = due.isoformat()
        draft.evidence["due_date"] = quote
    else:
        draft.notes.append("原文没提归期，按“没有约定”留空")


def _parse_day(text: str, today: date) -> tuple[Optional[date], str]:
    match = re.search(r"(\d{4})\s*[-/年]\s*(\d{1,2})\s*[-/月]\s*(\d{1,2})", text)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3))), match.group(0)
        except ValueError:
            pass

    match = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?", text)
    if match:
        try:
            due = date(today.year, int(match.group(1)), int(match.group(2)))
        except ValueError:
            due = None
        if due:
            if due < today:
                due = date(today.year + 1, due.month, due.day)
            return due, match.group(0)

    for word, delta in (("大后天", 3), ("后天", 2), ("明天", 1), ("明日", 1), ("今天", 0), ("今日", 0)):
        if word in text:
            return today + timedelta(days=delta), word

    match = re.search(r"下(?:个)?(?:周|星期)([一二三四五六日天])", text)
    if match:
        index = WEEKDAYS.index(match.group(1))
        index = 6 if index >= 6 else index
        monday_next = today + timedelta(days=7 - today.weekday())
        return monday_next + timedelta(days=index), match.group(0)

    match = re.search(r"(?:本|这)?(?:周|星期)([一二三四五六日天])", text)
    if match:
        index = WEEKDAYS.index(match.group(1))
        index = 6 if index >= 6 else index
        return today + timedelta(days=(index - today.weekday()) % 7), match.group(0)

    if "周末" in text:
        return today + timedelta(days=(5 - today.weekday()) % 7), "周末"
    return None, ""


# ---------- 与台账/在借状态交叉核对 ----------
def _cross_check(draft: Draft, store: Store, today: date) -> Draft:
    if draft.asset_id:
        equipment = store.equipment_by_id(draft.asset_id)
        if equipment is None:
            draft.issues.append(f"编号 {draft.asset_id} 不在设备台账")
        else:
            open_loan = store.open_loan(draft.asset_id)
            if draft.kind == "borrow" and open_loan:
                draft.issues.append(
                    f"{draft.asset_id} 还在 {open_loan.borrower} 手上（{open_loan.borrowed_at} 借出，未点收），不能再次借出"
                )
            if draft.kind == "return":
                if not open_loan:
                    draft.issues.append(
                        f"台账里 {draft.asset_id} 没有未点收的记录，无法办理归还；请核对编号"
                    )
                elif draft.borrower and draft.borrower != open_loan.borrower:
                    draft.notes.append(
                        f"原文借用人是 {draft.borrower}，在借登记是 {open_loan.borrower}，请核对"
                    )
    if draft.kind == "borrow" and not draft.borrower:
        if "没有找到借用人" not in draft.issues:
            draft.issues.append("缺少借用人")
    if draft.due_date and draft.kind == "borrow" and draft.due_date < today.isoformat():
        draft.issues.append(f"约定归还日 {draft.due_date} 早于今天，请核对")
    return draft


# ---------- 真实模型调用 ----------
SYSTEM_PROMPT = (
    "你是职校实训室值班台的助手。请把老师或同学的一句话整理成结构化的借用信息，"
    "只输出一个 JSON 对象，不要解释、不要代码块。\n"
    '字段：kind（"borrow" 借出 / "return" 归还 / null）、asset_id（台账编号，如 "DK-01"）、'
    "borrower（借用人化名）、purpose（用途）、due_date（约定归还日，YYYY-MM-DD 或 null）、"
    'evidence（对象：每个字段对应的原文片段）。\n'
    "规则：无法确定的字段填 null，绝不编造编号、人名或日期；归期没约定就填 null；"
    "原文里出现更正说法时以最后一次说法为准。今天日期是 {today}。"
)


def _call_llm(text: str, today: date) -> dict:
    url, key, model = llm_setting()
    if not (url.startswith("https://") and key and model):
        raise RuntimeError("未配置课程模型地址、密钥或模型名")
    body = {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT.format(today=today.isoformat())},
            {"role": "user", "content": text},
        ],
    }
    request = Request(
        url.rstrip("/") + "/chat/completions",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
    )
    try:
        with urlopen(request, timeout=40) as response:
            content = json.load(response)["choices"][0]["message"]["content"]
    except (URLError, OSError, KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("接口未返回可用的整理结果，请检查配置与网络") from exc

    cleaned = re.sub(r"^```(?:json)?|```$", "", content.strip(), flags=re.MULTILINE).strip()
    match = re.search(r"\{.*\}", cleaned, flags=re.S)
    if not match:
        raise RuntimeError("模型返回的内容不是 JSON")
    return json.loads(match.group(0))


def _normalize_kind(value) -> Optional[str]:
    text = str(value or "").strip().lower()
    if text in {"borrow", "借出", "借用", "lend"}:
        return "borrow"
    if text in {"return", "归还", "点收", "receive"}:
        return "return"
    return None


def _normalize_asset(value: str) -> Optional[str]:
    value = (value or "").strip()
    if not value:
        return None
    match = re.fullmatch(r"([A-Za-z]{2})\s*[-－—–_]?\s*0*(\d{1,2})", value)
    if match:
        return f"{match.group(1).upper()}-{int(match.group(2)):02d}"
    match = ASSET_PATTERN.search(value)
    if match:
        return f"{match.group(1).upper()}-{int(match.group(2)):02d}"
    return value.upper()


def _normalize_day(value: str) -> Optional[str]:
    value = (value or "").strip()
    if not value or value.lower() in {"null", "none", "未定"}:
        return None
    match = re.search(r"(\d{4})\D?(\d{1,2})\D?(\d{1,2})", value)
    if not match:
        return None
    try:
        return datetime.strptime("-".join(match.groups()), "%Y-%m-%d").date().isoformat()
    except ValueError:
        return None


def model_mode() -> str:
    """界面顶部展示：真实模型名或离线替身。"""
    if llm_ready():
        return "真实模型：" + os.getenv("COURSE_MODEL", "").strip()
    return "离线替身（未配置课程模型）"