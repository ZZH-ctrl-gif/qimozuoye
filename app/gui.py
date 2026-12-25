"""值班台窗口：AI 整理与核对、在借清单、历史查询。"""
from __future__ import annotations

import threading
import tkinter as tk
from datetime import date
from tkinter import messagebox, simpledialog, ttk
from typing import Optional

from .config import DB_PATH, SOURCE_DIR
from .db import Store
from .domain import (
    BusinessError,
    history_of_asset,
    history_of_borrower,
    lend,
    outstanding,
    receive,
    recent,
    update_due,
)
from .importer import import_sources
from .nlp import Draft, make_draft, model_mode, parse_offline

FONT = "Microsoft YaHei UI"
KIND_LABELS = {"借出": "borrow", "归还": "return"}
KIND_TEXT = {value: key for key, value in KIND_LABELS.items()}


class App:
    def __init__(self, root: tk.Tk, store: Store):
        self.root = root
        self.store = store
        self.draft: Optional[Draft] = None

        root.title("实训室设备借用与归还助手")
        root.geometry("1180x780")
        root.minsize(1000, 680)
        self._init_style()

        self.kind_var = tk.StringVar(value="借出")
        self.asset_var = tk.StringVar()
        self.borrower_var = tk.StringVar()
        self.purpose_var = tk.StringVar()
        self.due_var = tk.StringVar()
        self.teacher_var = tk.StringVar(value="陈佑楷")
        self.override_var = tk.BooleanVar(value=False)
        self.history_mode = tk.StringVar(value="按设备")
        self.history_key = tk.StringVar()
        self.status_var = tk.StringVar(value="")

        self._build()
        for var in (self.kind_var, self.asset_var, self.borrower_var):
            var.trace_add("write", lambda *_: self._update_confirm_state())
        self._first_run_import()
        self.refresh_all()

    # ---------- 外观 ----------
    def _init_style(self) -> None:
        style = ttk.Style()
        style.configure(".", font=(FONT, 10))
        style.configure("Treeview", rowheight=26, font=(FONT, 10))
        style.configure("Treeview.Heading", font=(FONT, 10, "bold"))
        style.configure("Title.TLabel", font=(FONT, 13, "bold"))
        style.configure("Hint.TLabel", foreground="#5a5a5a")

    def _first_run_import(self) -> None:
        """首次打开时把值班资料导成本地数据，之后直接沿用。"""
        if self.store.counts()["equipment"]:
            return
        try:
            report = import_sources(self.store, SOURCE_DIR)
            self.status_var.set("已从值班资料导入：" + report.summary())
        except Exception as exc:
            messagebox.showerror("导入未完成", f"{exc}\n\n可在“资料”菜单里重新导入。")

    # ---------- 界面 ----------
    def _build(self) -> None:
        header = ttk.Frame(self.root, padding=(12, 10, 12, 0))
        header.pack(fill="x")
        ttk.Label(header, text="值班台 · 借还助手", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text=model_mode(), style="Hint.TLabel").pack(side="right")
        self.count_label = ttk.Label(header, style="Hint.TLabel")
        self.count_label.pack(side="right", padx=12)

        self._build_menu()

        notebook = ttk.Notebook(self.root)
        notebook.pack(fill="both", expand=True, padx=12, pady=(6, 4))
        self.tab_desk = ttk.Frame(notebook, padding=10)
        self.tab_open = ttk.Frame(notebook, padding=10)
        self.tab_history = ttk.Frame(notebook, padding=10)
        notebook.add(self.tab_desk, text="整理与办理")
        notebook.add(self.tab_open, text="在借清单")
        notebook.add(self.tab_history, text="历史查询")

        self._build_desk()
        self._build_open()
        self._build_history()

        ttk.Label(self.root, textvariable=self.status_var, style="Hint.TLabel",
                  padding=(14, 2, 14, 8)).pack(fill="x")

    def _build_menu(self) -> None:
        menubar = tk.Menu(self.root)
        data = tk.Menu(menubar, tearoff=0)
        data.add_command(label="从“值班资料”重新导入", command=self.on_import)
        data.add_separator()
        data.add_command(label="退出", command=self.root.destroy)
        menubar.add_cascade(label="资料", menu=data)
        self.root.config(menu=menubar)

    # ---------- 页 1：整理与办理 ----------
    def _build_desk(self) -> None:
        frame = self.tab_desk
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        box = ttk.LabelFrame(frame, text="把同学或老师的话粘进来", padding=8)
        box.grid(row=0, column=0, sticky="ew")
        box.columnconfigure(0, weight=1)
        self.input_text = tk.Text(box, height=4, wrap="word", font=(FONT, 10),
                                  relief="solid", borderwidth=1)
        self.input_text.grid(row=0, column=0, sticky="ew")
        self.input_text.bind("<Control-Return>", self._on_parse_shortcut)
        self.input_text.insert(
            "1.0",
            "例：周乐恒想借 DK-01 定时采样，下周一还。\n"
            "例：谢佳宁把 LS-04 送回值班台了，请点收。",
        )
        self.input_text.bind("<FocusIn>", self._clear_placeholder, add="+")

        buttons = ttk.Frame(box)
        buttons.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        ttk.Button(buttons, text="AI 整理（Ctrl+Enter）", command=self.on_parse).pack(side="left")
        ttk.Button(buttons, text="改用离线解析", command=self.on_offline_parse).pack(side="left", padx=6)
        ttk.Button(buttons, text="清空", command=self.clear_draft).pack(side="left")

        body = ttk.Frame(frame)
        body.grid(row=1, column=0, sticky="nsew", pady=8)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        body.rowconfigure(0, weight=1)

        form = ttk.LabelFrame(body, text="核对后办理", padding=10)
        form.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        form.columnconfigure(1, weight=1)

        ttk.Label(form, text="事项").grid(row=0, column=0, sticky="w", pady=3)
        ttk.Combobox(form, textvariable=self.kind_var, values=("借出", "归还"),
                     state="readonly", width=10).grid(row=0, column=1, sticky="w", pady=3)

        ttk.Label(form, text="资产编号").grid(row=1, column=0, sticky="w", pady=3)
        self.asset_combo = ttk.Combobox(form, textvariable=self.asset_var,
                                        values=self.store.equipment_ids(), width=14)
        self.asset_combo.grid(row=1, column=1, sticky="w", pady=3)

        ttk.Label(form, text="借用人").grid(row=2, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.borrower_var, width=18).grid(row=2, column=1, sticky="w", pady=3)

        ttk.Label(form, text="用途").grid(row=3, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.purpose_var, width=24).grid(row=3, column=1, sticky="ew", pady=3)

        ttk.Label(form, text="约定归还日").grid(row=4, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.due_var, width=14).grid(row=4, column=1, sticky="w", pady=3)
        ttk.Label(form, text="留空表示没有约定", style="Hint.TLabel").grid(
            row=4, column=2, sticky="w", padx=(8, 0), pady=3)

        ttk.Label(form, text="经手 / 点收老师").grid(row=5, column=0, sticky="w", pady=3)
        ttk.Entry(form, textvariable=self.teacher_var, width=14).grid(row=5, column=1, sticky="w", pady=3)

        ttk.Checkbutton(form, text="我已人工核对，按当前表单办理",
                        variable=self.override_var, command=self._update_confirm_state).grid(
            row=6, column=0, columnspan=2, sticky="w", pady=(8, 2))

        actions = ttk.Frame(form)
        actions.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        self.confirm_btn = ttk.Button(actions, text="确认办理", command=self.on_confirm)
        self.confirm_btn.pack(side="left")
        ttk.Button(actions, text="按此编号查历史", command=self.on_jump_history).pack(side="left", padx=6)

        side = ttk.LabelFrame(body, text="整理依据与提示", padding=10)
        side.grid(row=0, column=1, sticky="nsew")
        side.rowconfigure(0, weight=1)
        side.columnconfigure(0, weight=1)
        self.evidence_text = tk.Text(side, wrap="word", font=(FONT, 10), state="disabled",
                                     relief="solid", borderwidth=1, background="#fafafa")
        self.evidence_text.grid(row=0, column=0, sticky="nsew")
        self._set_text(self.evidence_text,
                       "整理结果会显示在这里，并逐项标出依据来自原话的哪一部分。\n"
                       "缺依据时不能直接办理；人工核对无误后，可勾选“已人工核对”。")

    # ---------- 页 2：在借清单 ----------
    def _build_open(self) -> None:
        frame = self.tab_open
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        bar = ttk.Frame(frame)
        bar.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        ttk.Button(bar, text="刷新", command=self.refresh_open).pack(side="left")
        ttk.Button(bar, text="办理归还", command=self.on_receive_selected).pack(side="left", padx=6)
        ttk.Button(bar, text="更正归期", command=self.on_update_due).pack(side="left", padx=6)
        ttk.Button(bar, text="看这台的历史", command=self.on_history_from_open).pack(side="left")
        ttk.Label(bar, text="未点收就一直在外面；逾期按约定归还日算", style="Hint.TLabel").pack(
            side="right")

        columns = ("asset_id", "name", "borrower", "borrowed_at", "due_date", "status", "teacher")
        titles = ("资产编号", "设备", "借用人", "借出时间", "约定归还日", "状态", "经手老师")
        widths = (90, 130, 100, 140, 110, 110, 90)
        self.open_tree = self._make_tree(frame, columns, titles, widths, row=1)
        self.open_tree.tag_configure("overdue", background="#ffe0e0")
        self.open_tree.tag_configure("unknown", background="#fff4d6")
        self.open_tree.tag_configure("normal", background="#eef6ff")
        self.open_tree.bind("<Double-1>", lambda _event: self.on_receive_selected())

    # ---------- 页 3：历史查询 ----------
    def _build_history(self) -> None:
        frame = self.tab_history
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)

        bar = ttk.Frame(frame)
        bar.grid(row=0, column=0, sticky="ew")
        ttk.Label(bar, text="查询").pack(side="left")
        ttk.Combobox(bar, textvariable=self.history_mode, values=("按设备", "按借用人"),
                     state="readonly", width=10).pack(side="left", padx=6)
        entry = ttk.Entry(bar, textvariable=self.history_key, width=20)
        entry.pack(side="left")
        entry.bind("<Return>", lambda _event: self.on_history_query())
        ttk.Button(bar, text="查询", command=self.on_history_query).pack(side="left", padx=6)
        ttk.Button(bar, text="最近登记", command=self.on_history_recent).pack(side="left")
        self.history_hint = ttk.Label(bar, text="", style="Hint.TLabel")
        self.history_hint.pack(side="left", padx=10)

        columns = ("borrowed_at", "asset_id", "borrower", "purpose", "due_date",
                   "returned_at", "status", "book_ref")
        titles = ("借出时间", "资产编号", "借用人", "用途", "约定归还日",
                  "实际归还时间", "状态", "登记行号")
        widths = (140, 90, 100, 110, 110, 140, 80, 90)
        self.history_tree = self._make_tree(frame, columns, titles, widths, row=2)
        self.history_tree.tag_configure("open", background="#eef6ff")

    def _make_tree(self, parent, columns, titles, widths, row: int) -> ttk.Treeview:
        """表格放进带滚动条的容器里，由调用方指定行号。"""
        holder = ttk.Frame(parent)
        holder.grid(row=row, column=0, sticky="nsew")
        holder.columnconfigure(0, weight=1)
        holder.rowconfigure(0, weight=1)
        tree = ttk.Treeview(holder, columns=columns, show="headings", selectmode="browse")
        for column, title, width in zip(columns, titles, widths):
            tree.heading(column, text=title)
            tree.column(column, width=width, anchor="w")
        tree.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(holder, orient="vertical", command=tree.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        tree.configure(yscrollcommand=scroll.set)
        return tree

    # ---------- 整理 ----------
    def _clear_placeholder(self, _event=None) -> None:
        content = self.input_text.get("1.0", "end").strip()
        if content.startswith("例："):
            self.input_text.delete("1.0", "end")

    def _on_parse_shortcut(self, _event=None):
        self.on_parse()
        return "break"

    def on_parse(self) -> None:
        text = self.input_text.get("1.0", "end").strip()
        if not text:
            messagebox.showinfo("没有内容", "先把同学或老师的话粘进来。")
            return
        self.status_var.set("正在整理……")
        threading.Thread(target=self._parse_worker, args=(text,), daemon=True).start()

    def _parse_worker(self, text: str) -> None:
        draft = make_draft(text, self.store)
        self.root.after(0, lambda: self.show_draft(draft))

    def on_offline_parse(self) -> None:
        text = self.input_text.get("1.0", "end").strip()
        if not text:
            return
        self.show_draft(parse_offline(text, self.store))

    def show_draft(self, draft: Draft) -> None:
        self.draft = draft
        self.override_var.set(False)
        self.kind_var.set(KIND_TEXT.get(draft.kind or "", "借出"))
        self.asset_var.set(draft.asset_id or "")
        self.borrower_var.set(draft.borrower or "")
        self.purpose_var.set(draft.purpose or "")
        self.due_var.set(draft.due_date or "")
        self._render_evidence(draft)
        self._update_confirm_state()
        source = "真实模型" if draft.source == "llm" else "离线替身"
        self.status_var.set(
            f"整理完成（{source}）" + ("，但缺少依据，请核对或勾选人工核对" if draft.issues else "，请核对后办理")
        )

    def _render_evidence(self, draft: Draft) -> None:
        labels = {
            "kind": "借还判断",
            "asset_id": "资产编号",
            "borrower": "借用人",
            "purpose": "用途",
            "due_date": "约定归还日",
        }
        lines = [f"原话：{draft.raw}", "", "【逐项依据】"]
        for key, label in labels.items():
            lines.append(f"{label}：{draft.evidence.get(key, '（未识别）')}")
        if draft.due_date and draft.kind == "borrow":
            lines.append(f"整理出的归期：{draft.due_date}")
        if draft.issues:
            lines += ["", "【必须处理】"] + [f"· {item}" for item in draft.issues]
        if draft.notes:
            lines += ["", "【提示】"] + [f"· {item}" for item in draft.notes]
        self._set_text(self.evidence_text, "\n".join(lines))

    def _set_text(self, widget: tk.Text, content: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", content)
        widget.configure(state="disabled")

    def _update_confirm_state(self) -> None:
        kind = self.kind_var.get()
        asset_ok = bool(self.asset_var.get().strip())
        borrower_ok = bool(self.borrower_var.get().strip())
        needs = asset_ok and (borrower_ok if kind == "借出" else True)
        blocked = bool(self.draft and self.draft.issues) and not self.override_var.get()
        self.confirm_btn.configure(state="normal" if needs and not blocked else "disabled")

    def clear_draft(self) -> None:
        self.draft = None
        self.asset_var.set("")
        self.borrower_var.set("")
        self.purpose_var.set("")
        self.due_var.set("")
        self.override_var.set(False)
        self._set_text(self.evidence_text, "整理结果会显示在这里：每项依据来自原话的哪一部分。")
        self._update_confirm_state()
        self.status_var.set("")

    # ---------- 办理 ----------
    def on_confirm(self) -> None:
        kind = self.kind_var.get()
        teacher = self.teacher_var.get().strip()
        try:
            if kind == "借出":
                loan = lend(
                    self.store,
                    self.asset_var.get(),
                    self.borrower_var.get(),
                    self.purpose_var.get(),
                    self.due_var.get(),
                    teacher,
                )
                message = f"已借出 {loan.asset_id} → {loan.borrower}（{loan.borrowed_at}）"
            else:
                loan = receive(self.store, self.asset_var.get(), teacher)
                message = f"已点收 {loan.asset_id}（{loan.returned_at}）"
        except BusinessError as exc:
            messagebox.showerror("没有办理", str(exc))
            return
        self.input_text.delete("1.0", "end")
        self.clear_draft()
        self.refresh_all()
        self.status_var.set(message)

    def on_jump_history(self) -> None:
        asset_id = self.asset_var.get().strip().upper()
        if not asset_id:
            messagebox.showinfo("没有编号", "先确定资产编号。")
            return
        self.history_mode.set("按设备")
        self.history_key.set(asset_id)
        self.on_history_query()
        self.tab_history.focus_set()

    # ---------- 在借清单 ----------
    def refresh_open(self) -> None:
        self.open_tree.delete(*self.open_tree.get_children())
        rows = outstanding(self.store, date.today())
        for row in rows:
            status = row["status"]
            tag = "overdue" if status.startswith("逾期") else (
                "unknown" if status == "归期未知" else "normal")
            self.open_tree.insert(
                "", "end",
                values=(row["asset_id"], row["name"], row["borrower"], row["borrowed_at"],
                        row["due_date"] or "未约定", status, row["teacher"]),
                tags=(tag,),
            )

    def _selected_open(self) -> Optional[dict]:
        selection = self.open_tree.selection()
        if not selection:
            messagebox.showinfo("先选一行", "在清单里选中一台设备。")
            return None
        values = self.open_tree.item(selection[0], "values")
        return {"asset_id": values[0], "borrower": values[2]}

    def on_receive_selected(self) -> None:
        selected = self._selected_open()
        if not selected:
            return
        teacher = simpledialog.askstring(
            "点收归还", f"{selected['asset_id']}（{selected['borrower']}）由哪位老师点收？",
            initialvalue=self.teacher_var.get() or "陈佑楷", parent=self.root)
        if teacher is None:
            return
        try:
            loan = receive(self.store, selected["asset_id"], teacher)
        except BusinessError as exc:
            messagebox.showerror("没有点收", str(exc))
            return
        self.refresh_all()
        self.status_var.set(f"已点收 {loan.asset_id}（{loan.returned_at}），现在可以再借出")

    def on_update_due(self) -> None:
        selected = self._selected_open()
        if not selected:
            return
        rows = {row["asset_id"]: row for row in outstanding(self.store, date.today())}
        current = rows.get(selected["asset_id"], {}).get("due_date", "")
        value = simpledialog.askstring(
            "更正约定归还日", "新的约定归还日（YYYY-MM-DD，留空表示没有约定）：",
            initialvalue=current, parent=self.root)
        if value is None:
            return
        try:
            loan_id = self.store.open_loan(selected["asset_id"]).id
            update_due(self.store, loan_id, value)
        except BusinessError as exc:
            messagebox.showerror("没有更正", str(exc))
            return
        self.refresh_all()
        self.status_var.set(f"{selected['asset_id']} 的约定归还日已更新")

    def on_history_from_open(self) -> None:
        selected = self._selected_open()
        if not selected:
            return
        self.history_mode.set("按设备")
        self.history_key.set(selected["asset_id"])
        self.on_history_query()

    # ---------- 历史查询 ----------
    def on_history_query(self) -> None:
        key = self.history_key.get().strip()
        if not key:
            messagebox.showinfo("没有查询词", "按设备查填编号，按借用人查填化名。")
            return
        if self.history_mode.get() == "按设备":
            asset_id = key.upper()
            rows = history_of_asset(self.store, asset_id)
            equipment = self.store.equipment_by_id(asset_id)
            if equipment is None and not rows:
                self.history_hint.configure(text=f"{asset_id} 不在台账")
            else:
                title = equipment.name if equipment else asset_id
                self.history_hint.configure(text=f"{asset_id} {title}：{len(rows)} 笔")
        else:
            rows = history_of_borrower(self.store, key)
            self.history_hint.configure(text=f"{key}：{len(rows)} 笔")
        self._fill_history(rows)

    def on_history_recent(self) -> None:
        rows = recent(self.store)
        self.history_hint.configure(text=f"最近登记 {len(rows)} 笔")
        self._fill_history(rows)

    def _fill_history(self, rows: list[dict]) -> None:
        self.history_tree.delete(*self.history_tree.get_children())
        for row in rows:
            self.history_tree.insert(
                "", "end",
                values=(row["borrowed_at"], row["asset_id"], row["borrower"], row["purpose"],
                        row["due_date"] or "未约定", row["returned_at"] or "未收回",
                        row["status"], row["book_ref"]),
                tags=("open",) if row["status"] == "未归还" else (),
            )

    # ---------- 刷新与导入 ----------
    def refresh_all(self) -> None:
        counts = self.store.counts()
        self.count_label.configure(
            text=f"台账 {counts['equipment']} 件 ｜ 登记 {counts['loans']} 笔 ｜ 在外 {counts['open']} 件")
        self.asset_combo.configure(values=self.store.equipment_ids())
        self.refresh_open()
        self.on_history_recent()

    def on_import(self) -> None:
        try:
            report = import_sources(self.store, SOURCE_DIR)
        except Exception as exc:
            messagebox.showerror("导入未完成", str(exc))
            return
        messagebox.showinfo("导入完成", report.summary())
        self.refresh_all()


def run(store: Store) -> None:
    root = tk.Tk()
    App(root, store)
    root.mainloop()