"""One window for the WoW relay, Discord history sync, bot links and local XP."""
import argparse
import ctypes
from ctypes import wintypes
import queue
import sqlite3
import threading
import tkinter as tk
from tkinter import ttk, messagebox
import webbrowser

import guild_tools as tools
from guild_relay_worker import enable_dpi_awareness


def parent_handle(pid):
    if not pid:
        return None
    api = ctypes.windll.kernel32
    api.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    api.OpenProcess.restype = wintypes.HANDLE
    api.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    api.WaitForSingleObject.restype = wintypes.DWORD
    api.CloseHandle.argtypes = (wintypes.HANDLE,)
    return api.OpenProcess(0x00100000, False, pid)


class RelayPanel:
    def __init__(self, root, hwnd=0, helper_pid=0):
        self.root, self.hwnd = root, hwnd
        self.parent = parent_handle(helper_pid)
        self.jobs = {}
        self.updates = queue.SimpleQueue()
        self.wake = threading.Event()
        self.closing = False
        root.title("DandyRecruiter Guild Discord Relay")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        pane = ttk.Frame(root, padding=(18, 12))
        pane.grid(sticky="nsew")
        pane.columnconfigure(0, weight=1)
        self.notice = tk.StringVar(value="Blank secret fields use saved credentials. Promotions are off.")
        try:
            link, app = tools.settings()
            defaults = tools.relay_defaults()
        except Exception:
            link, app, defaults = "", "", {}
            self.notice.set("Check the existing private configuration. It will not be overwritten.")
        self.values = {key: tk.StringVar() for key in ("link", "app_id", "guild", "character", "webhook", "token")}
        self.values["link"].set(link)
        self.values["app_id"].set(app)
        for field in ("character", "guild"):
            self.values[field].set(defaults.get(field, ""))
        self.catch_up = tk.BooleanVar(value=defaults.get("catch_up", False))
        self.remember = tk.BooleanVar(value=True)
        self.legacy = tk.BooleanVar()
        self.fields = {}
        self.options = []
        self.status = {
            "relay": tk.StringVar(value="Enable Guild Discord Relay in the 1.6.4 Inviter."
                                  if self.parent else "Sync only. For game capture, close this window and choose Guild Discord Relay from the AHK tray with WoW running."),
            "sync": tk.StringVar(value="Read-only Discord sync · 60 days for new installations"),
        }
        ttk.Label(pane, text="Guild relay & activity · 1.2.0", font=("Segoe UI", 16, "bold")).grid(sticky="w")
        ttk.Label(pane, textvariable=self.notice, wraplength=515, width=73).grid(sticky="w", pady=(1, 7))
        fields = ttk.Frame(pane)
        fields.grid(sticky="ew")
        for row, (key, label) in enumerate((
            ("link", "Discord channel link"), ("app_id", "Bot application ID"), ("token", "Bot token"),
            ("guild", "WoW guild"), ("character", "WoW character"), ("webhook", "Channel webhook"))):
            ttk.Label(fields, text=label).grid(row=row, column=0, sticky="w", padx=(0, 10))
            box = ttk.Entry(fields, textvariable=self.values[key], width=48, exportselection=False,
                            show="*" if key in ("webhook", "token") else "")
            box.grid(row=row, column=1, pady=2, sticky="ew")
            self.fields[key] = box
        fields.columnconfigure(1, weight=1)
        for var, label in ((self.catch_up, "Catch up after reconnecting · compare Discord history before going live"),
                           (self.remember, "Remember relay setup locally and credentials in Windows Credential Manager"),
                           (self.legacy, "Import the previous Guild Activity token for this WoW guild")):
            check = ttk.Checkbutton(pane, text=label, variable=var)
            check.grid(sticky="w", pady=1)
            self.options.append(check)
        controls = ttk.Frame(pane)
        controls.grid(sticky="ew", pady=(9, 3))
        self.both = ttk.Button(controls, text="Start both", command=lambda: self.start(True, True))
        self.both.pack(side="left")
        self.members = ttk.Button(controls, text="Member links", command=self.links)
        self.members.pack(side="left", padx=5)
        ttk.Button(controls, text="Leaderboard", command=self.board).pack(side="left")
        self.forget = ttk.Button(controls, text="Forget saved credentials", command=self.forget_saved)
        self.forget.pack(side="right")
        self.start_buttons, self.stop_buttons = {}, {}
        for kind, title in (("relay", "WoW relay"), ("sync", "Discord sync")):
            frame = ttk.LabelFrame(pane, text=title, padding=(10, 6))
            frame.grid(sticky="ew", pady=(5, 0))
            frame.columnconfigure(0, weight=1)
            ttk.Label(frame, textvariable=self.status[kind], width=48, wraplength=325,
                      justify="left").grid(row=0, column=0, sticky="w")
            cmd = lambda k=kind: self.start(k=="relay", k=="sync")
            start = ttk.Button(frame, text="Start " + kind, width=11, command=cmd)
            start.grid(row=0, column=1, padx=4)
            stop = ttk.Button(frame, text="Stop", width=7, command=lambda k=kind: self.stop(k))
            stop.grid(row=0, column=2)
            self.start_buttons[kind], self.stop_buttons[kind] = start, stop
        self.controls()
        root.after(160, self.refresh)

    def controls(self):
        preparing = "prepare" in self.jobs
        def toggle(widget, enabled):
            widget.state(["!disabled" if enabled and not self.closing else "disabled"])
        for key, entry in self.fields.items():
            if key == "link":
                editable = not self.jobs
            elif key == "app_id":
                editable = "sync" not in self.jobs and not ("relay" in self.jobs and self.catch_up.get())
            elif key == "token":
                editable = "sync" not in self.jobs or (self.parent and "relay" not in self.jobs)
            else:
                editable = "relay" not in self.jobs
            toggle(entry, not preparing and editable)
        for i, option in enumerate(self.options):
            toggle(option, not preparing and (i != 0 or self.parent and "relay" not in self.jobs))
        toggle(self.both, self.parent and not self.jobs)
        toggle(self.members, not preparing)
        toggle(self.forget, not self.jobs)
        for key in self.start_buttons:
            toggle(self.start_buttons[key], not preparing and (key == "sync" or self.parent and "relay" not in self.jobs))
            toggle(self.stop_buttons[key], key in self.jobs)
        self.start_buttons["sync"].configure(text="Sync now" if "sync" in self.jobs else "Start sync")

    def launch(self, key, target):
        stop = threading.Event()
        self.jobs[key] = stop

        def run():
            def update(text):
                self.updates.put((key, text))
            try:
                target(stop, update)
            except Exception as exc:
                update("Stopped." if stop.is_set() else tools.safe_message(exc))
            finally:
                self.updates.put(("done", key))
        threading.Thread(target=run, daemon=True, name="Guild " + key).start()
        self.controls()

    def start(self, relay, sync):
        if self.closing or "prepare" in self.jobs:
            return
        if sync and "sync" in self.jobs:
            self.wake.set()
            self.notice.set("Sync requested. An active scan finishes first.")
            return
        if relay and (not self.parent or "relay" in self.jobs):
            return
        req = tools.Request(**{k: v.get().strip() for k, v in self.values.items()},
                            catch_up=self.catch_up.get(), remember=self.remember.get(), legacy=self.legacy.get())
        if relay:
            self.values["webhook"].set("")
        if sync or relay and req.catch_up:
            self.values["token"].set("")
        self.notice.set("Checking the selected Discord channel and credentials…")
        def prepare(stop, update):
            session = tools.prepare(req, relay, sync, stop)
            self.updates.put(("verified", (session, relay, sync, req.character, req.guild, req.catch_up)))
        self.launch("prepare", prepare)

    def activate(self, session, relay, sync, character, guild, catch_up):
        if self.closing or relay and not self.parent:
            return
        self.notice.set(session.notice)
        if session.token:
            self.legacy.set(False)
        if relay:
            self.status["relay"].set("Return to WoW and keep its guild relay panel visible.")
            self.launch("relay", lambda stop, update:
                        tools.relay_loop(session, self.hwnd, character, guild, catch_up, stop, update))
        if sync:
            self.launch("sync", lambda stop, update:
                        tools.sync_loop(session, stop, self.wake, update))

    def links(self):
        try:
            ids = tools.scope(self.values["link"].get())
            tools.check_scope(ids)
            if not (tools.bot.PRIVATE / "config.json").is_file():
                raise tools.SetupError("Start sync once to confirm the channel before linking members.")
            tools.member_controls.open_members(self.root, *ids, on_change=self.wake.set)
        except Exception as exc:
            self.notice.set(tools.safe_message(exc))

    def board(self):
        try:
            path = tools.bot.PRIVATE / "standings.html"
            tools.check_scope(tools.scope(self.values["link"].get()))
            if not path.is_file() or path.is_symlink():
                raise tools.SetupError("Complete a sync to build the local leaderboard.")
            webbrowser.open(path.as_uri())
        except Exception as exc:
            self.notice.set(tools.safe_message(exc))

    def forget_saved(self):
        try:
            ids = tools.scope(self.values["link"].get())
            app = self.values["app_id"].get().strip()
            if app:
                tools.discord_id(app)
            tools.check_scope(ids, app)
            message = f"Remove the saved webhook for channel {ids[1]}"
            if app:
                message += f" and the saved token for bot {app}"
            if not messagebox.askyesno("Forget saved credentials", message + "?\nEarlier imports keep their original copy.",
                                       parent=self.root, default="no"):
                return
            tools.vault.forget("webhook", ids[1])
            if app:
                tools.vault.forget("bot", app)
            self.remember.set(False)
            self.notice.set("Removed this app’s saved credentials for the selected IDs.")
        except Exception as exc:
            self.notice.set(tools.safe_message(exc))

    def stop(self, key):
        if key in self.jobs:
            self.jobs[key].set()
            if key == "sync":
                self.wake.set()
            if key in self.status:
                self.status[key].set("Stopping after the current request…")

    def refresh(self):
        if self.parent and ctypes.windll.kernel32.WaitForSingleObject(self.parent, 0) != 258:
            ctypes.windll.kernel32.CloseHandle(self.parent)
            self.parent = None
            self.stop("relay")
            self.notice.set("Helper closed. Sync can continue. Close this window before reopening the relay from the tray.")
            self.controls()
        while True:
            try:
                kind, payload = self.updates.get_nowait()
            except queue.Empty:
                break
            if kind == "done":
                self.jobs.pop(payload, None)
                self.controls()
            elif kind == "verified":
                self.activate(*payload)
            elif kind == "prepare":
                self.notice.set(payload)
            else:
                self.status[kind].set(payload)
        if self.closing and not self.jobs:
            if self.parent:
                ctypes.windll.kernel32.CloseHandle(self.parent)
            self.root.destroy()
            return
        self.root.after(160, self.refresh)

    def close(self):
        self.closing = True
        self.values["token"].set("")
        self.values["webhook"].set("")
        for key in self.jobs:
            self.stop(key)
        self.controls()
        self.notice.set("Finishing requests before closing…")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wow-hwnd", type=int, default=0)
    parser.add_argument("--helper-pid", type=int, default=0)
    opts = parser.parse_args()
    if min(opts.wow_hwnd, opts.helper_pid) < 0 or bool(opts.wow_hwnd) != bool(opts.helper_pid):
        parser.error("Pass both IDs from the helper, or neither for sync only.")
    enable_dpi_awareness()
    root = tk.Tk()
    try:
        tools.bot.PRIVATE.mkdir(exist_ok=True)
        lock = sqlite3.connect(tools.bot.PRIVATE / "desktop.sqlite3", timeout=0)
        lock.execute("BEGIN IMMEDIATE")
    except (OSError, sqlite3.Error):
        root.withdraw()
        messagebox.showinfo("Guild relay & activity",
                           "A window is already open for this folder, or the private folder is unavailable.")
        root.destroy()
        return
    try:
        RelayPanel(root, opts.wow_hwnd, opts.helper_pid)
        root.mainloop()
    finally:
        lock.close()


if __name__ == "__main__":
    main()
