"""Interactive 858 credential setup. Opening the window never calls a provider."""
import json
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import messagebox, ttk

from . import cloud_probe as probe, cloud_vault as vault


def outcome(kind):
    path = probe.STATE / f"{kind}.jsonl"
    try:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        if (len(rows) == 2 and rows[0]["action"] == rows[1]["action"]
                and rows[0]["status"] == "unknown" and rows[1]["status"] == "verified"
                and rows[1]["http"] == 200 and rows[1]["model"] == probe.MODELS[kind]
                and type(rows[1]["tokens"]) is int and rows[1]["tokens"] > 0):
            return "verified"
    except FileNotFoundError:
        return "pending"
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return "check_original"


def pending():
    states = {kind: outcome(kind) for kind in probe.MODELS}
    if "check_original" in states.values():
        return []
    return [kind for kind, state in states.items() if state == "pending"]


def verify_remaining(approved, *, confirmed=False):
    if confirmed is not True:
        return "cancelled"
    if not approved or list(approved) != pending():
        return "check_original"
    workspace, key = vault.load()
    for kind in approved:
        if kind not in pending():
            return "check_original"
        result = probe.run_once(kind, workspace, key, free_only_confirmed=True)
        if result["status"] != "verified":
            return "check_original"
    return "verified"


def overview(book):
    """Read-only: inspect bounded local statuses, never call a provider."""
    from .cloud_directory import PROJECTS, CAPABILITIES, for_project, FREE_STOP_REPORTED
    from .media_batch import history

    def page(name, title, headings, height):
        frame = ttk.Frame(book, padding=16)
        book.add(frame, text=name)
        ttk.Label(frame, text=title, font=("Microsoft YaHei UI", 12, "bold")).pack(anchor="w", pady=(0, 9))
        view = ttk.Treeview(frame, columns=tuple(range(len(headings))), show="headings", height=height)
        for index, (label, width) in enumerate(headings):
            view.heading(index, text=label, anchor="w")
            view.column(index, width=width, stretch=False)
        view.pack(fill="x")
        return frame, view

    pf, projects = page("  六个项目  ", "共用 04 的北京通用密钥  ·  六项目规划", [
        ("项目", 155), ("场景", 190), ("已实测的共用接口", 315), ("待测能力（不含可选）", 380)], 6)
    ttk.Label(pf, text="模型接口通过仅表示合成请求成功。各项目业务链路仍须分别联调。").pack(anchor="w", pady=12)
    ttk.Label(pf, text="切换到「模型清单」查看具体模型、对应项目与可选能力。").pack(anchor="w")
    mf, models = page("  模型清单  ", "接口验证记录  ·  打开此页不会发出请求", [
        ("能力", 98), ("模型或工具", 252), ("项目", 175), ("计划", 65), ("历史验证", 182), ("用完即停", 110)], len(CAPABILITIES))
    ttk.Label(mf, text="这里只显示本工作区历史。换密钥后仍保留回执，不能据此推断当前密钥全部权限。").pack(anchor="w", pady=10)

    def refresh():
        projects.delete(*projects.get_children())
        models.delete(*models.get_children())
        status = {k: outcome(k) for k in probe.MODELS}
        status.update(history())
        for code, (name, use) in PROJECTS.items():
            items = for_project(code)
            ok = [CAPABILITIES[k].label for k in items if status.get(k) == "verified"]
            later = [CAPABILITIES[k].label for k in items
                     if status.get(k) != "verified" and CAPABILITIES[k].phase != "可选"]
            projects.insert("", "end", values=(code + "  " + name, use, "、".join(ok) or "暂无",
                                                "、".join(later) or "—"))
        for kind, item in CAPABILITIES.items():
            state = status.get(kind)
            label = {"verified": "已通过 · 合成样例", "reviewed": "已校字 · 待核账", "pending": "待验证",
                     "check_original": "核对原记录"}.get(state, "未实测")
            models.insert("", "end", values=(item.label, item.model, " ".join(item.projects), item.phase, label,
                        "用户已确认" if item.model in FREE_STOP_REPORTED else "另核"))
    refresh()
    return refresh


class Panel:
    def __init__(self, root):
        self.root = root
        root.title("858  ·  百炼通用密钥配置")
        root.resizable(False, False)
        root.configure(bg="#f5f7fb")
        book = ttk.Notebook(root)
        book.pack(fill="both", expand=True)
        self.refresh = overview(book)
        frame = tk.Frame(book, bg="#f5f7fb", padx=25, pady=22)
        book.add(frame, text="  密钥与验证  ")
        if pending() or not vault.FILE.exists():
            book.select(frame)
        font = ("Microsoft YaHei UI", 10)
        self.busy = False
        self.events = Queue()

        def label(text, size=10, color="#27344b", bold=False):
            item = tk.Label(frame, text=text, anchor="w", justify="left", wraplength=550,
                            fg=color, bg="#f5f7fb", font=(font[0], size, "bold" if bold else "normal"))
            item.pack(fill="x", pady=3)
            return item

        label("858   /   北京业务空间", 15, bold=True)
        label("一次配置 · 仅当前 Windows 用户加密保存 · 不在聊天中发送密钥", 9, "#455b79")
        label("业务空间 ID（与上次文本测试相同）", bold=True)
        self.space = ttk.Entry(frame, width=55, font=font)
        self.space.pack(fill="x", ipady=4, pady=(0, 7))
        label("新通用 API Key（Ctrl+V 粘贴，显示为星号）", bold=True)
        self.key = ttk.Entry(frame, show="*", exportselection=False, font=font)
        self.key.pack(fill="x", ipady=4)
        self.info = label("", 9, "#48596c")
        ttk.Separator(frame).pack(fill="x", pady=9)
        self.report = label("", bold=True)
        self.confirm = tk.BooleanVar(value=False)
        self.tick = tk.Checkbutton(frame, variable=self.confirm, justify="left", anchor="w",
                                   font=font, bg="#f5f7fb", activebackground="#f5f7fb",
                                   text="已确认待测模型赠额充足、免费额度用完即停，允许合成验证")
        self.tick.pack(fill="x", pady=5)
        actions = tk.Frame(frame, bg="#f5f7fb")
        actions.pack(fill="x", pady=6)
        self.submit = tk.Button(actions, text="保存并验证待测项", command=lambda: self.apply(True),
                                bg="#1856ac", fg="white", padx=10, pady=5, font=font, relief="flat")
        self.submit.pack(side="left")
        self.store = ttk.Button(actions, text="仅保存，不联网", command=lambda: self.apply(False))
        self.store.pack(side="left", padx=10)
        self.clear = ttk.Button(actions, text="删除本机凭据", command=self.forget)
        self.clear.pack(side="right")
        self.msg = label("请确认已撤销旧密钥。关闭本窗口不会删除已保存的新密钥。", 9, "#194a87")
        self.msg.configure(height=3)
        self.reload()
        root.protocol("WM_DELETE_WINDOW", self.close)

    def reload(self):
        self.refresh()
        self.space.delete(0, "end")
        self.key.delete(0, "end")
        self.confirm.set(False)
        self.info.config(text="首次请填写两项。请使用新通用密钥，不要使用 Token Plan。")
        self.clear.config(state="disabled")
        if vault.FILE.exists():
            self.clear.config(state="normal")
            self.info.config(text="存在加密副本。两栏均留空可复用，填写两项可替换。")
        names = {"pending": "待验证", "verified": "已通过，不重复调用",
                 "check_original": "有记录，请先核账"}
        self.report.config(text="  ·  ".join(
            f"{title}  {names[outcome(k)]}" for k, title in (("chat", "文本"), ("embedding", "向量"))))
        self.submit.config(state="normal" if pending() else "disabled")
        self.tick.config(state="normal" if pending() else "disabled")

    def apply(self, live):
        if self.busy:
            return
        approved = pending() if live else []
        if live and (not approved or not self.confirm.get()):
            self.msg.config(text="请先核对并勾选免费额度确认，或选择“仅保存，不联网”。")
            return
        try:
            space = self.space.get().strip()
            key = self.key.get()
            if key:
                probe._host(space)
                vault.save(space, key)
            elif vault.FILE.exists():
                saved_space, _ = vault.load()
                if space and saved_space != space:
                    self.msg.config(text="更换空间须重新填写对应密钥，未发送。")
                    return
            else:
                raise probe.InputError("key_empty")
        except probe.InputError as error:
            self.msg.config(text=probe.HINTS[error.args[0]] + " 未发送。")
            return
        except Exception:
            self.msg.config(text="本机加密保存未确认，请核对账户和写入权限。未发送。")
            return
        self.reload()
        if not live:
            self.msg.config(text="已用 Windows 当前用户加密保存，未发送请求。")
            return
        self.busy = True
        for item in (self.submit, self.store, self.clear, self.space, self.key, self.tick):
            item.config(state="disabled")
        self.msg.config(text="已加密保存，正在验证待测项。请勿重复提交。")
        Thread(target=self.worker, args=(approved,), daemon=True).start()
        self.root.after(150, self.poll)

    def worker(self, approved):
        try:
            status = verify_remaining(approved, confirmed=True)
        except Exception:
            status = "check_original"
        self.events.put(status)

    def poll(self):
        try:
            status = self.events.get_nowait()
        except Empty:
            self.root.after(150, self.poll)
            return
        self.busy = False
        for item in (self.store, self.space, self.key):
            item.config(state="normal")
        self.reload()
        self.msg.config(text="已加密保存，待测项已通过。可以直接关闭窗口。"
                        if status == "verified" else "凭据已保存。验证未确认，先核原记录和账单，不要重置密钥或重发。")

    def forget(self):
        if not self.busy and messagebox.askyesno("删除本机凭据", "仅删除本机加密副本，保留云端密钥和验证记录。继续？"):
            try:
                vault.forget()
                self.reload()
                self.msg.config(text="本机加密副本已删除。")
            except OSError:
                self.msg.config(text="未能删除本机副本，请核对文件权限。")

    def close(self):
        if not self.busy:
            self.root.destroy()


if __name__ == "__main__":
    window = tk.Tk()
    Panel(window)
    window.mainloop()
