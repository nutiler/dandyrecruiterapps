"""Local officer controls for individual Discord XP links. No network access."""
from contextlib import closing
import json
import os
from pathlib import Path
import queue
import sqlite3
import tempfile
import threading
import unicodedata

import bot
import discord_reader as reader


class LinkError(ValueError):
    """A message safe to show in the member panel."""


def _load(path, guild_id, channel_id):
    if path.is_symlink():
        raise LinkError("Use a regular local configuration file.")
    cfg, names = bot.configuration(path)
    if guild_id == channel_id or (cfg["guild_id"], cfg["channel_id"]) != (guild_id, channel_id):
        raise LinkError("This configuration belongs to a different server or channel.")
    return cfg, names


def _replace(path, original, cfg, guild_id, channel_id):
    # Validate with the same parser used by the running bot before publishing.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        temp = Path(f.name)
    try:
        temp.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
        try:
            _load(temp, guild_id, channel_id)
        except ValueError:
            raise LinkError("Check the user ID and character spelling. Each can be linked only once.") from None
        if path.is_symlink() or path.read_bytes() != original:
            raise LinkError("Settings changed during this edit. Refresh the list and try again.")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def change_link(guild_id, channel_id, days, uid, character, *,
                remove=False, verified=False, opt_in=False, wow_opt_in=False):
    """Return a warning if the edit committed but report generation failed."""
    if not remove:
        if verified is not True or opt_in is not True:
            raise LinkError("Confirm ownership and the member's XP opt-in for this pair.")
        uid = uid.strip()
        if not (uid.isascii() and uid.isdecimal() and 15 <= len(uid) <= 20 and 0 < int(uid) < 2**64):
            raise LinkError("Enter the Discord user ID from Copy User ID.")
        character = unicodedata.normalize("NFC", character.strip())
    folder = bot.PRIVATE
    path = folder / "config.json"
    with bot.exclusive_cycle(folder):
        original = path.read_bytes()
        cfg, names = _load(path, guild_id, channel_id)
        if cfg.get("history_days", reader.DEFAULT_HISTORY_DAYS) != days:
            raise LinkError("The history window changed. Refresh and confirm consent again.")
        if remove:
            if uid not in names or names[uid] != character:
                raise LinkError("The selected link changed. Refresh the list and try again.")
            cfg["members"] = [m for m in cfg["members"]
                              if not (m.get("opt_in") is True and m.get("discord_id") == uid)]
        elif uid in names:
            if names[uid] != character or wow_opt_in is not True:
                raise LinkError("This account is already linked. Unlink it before changing characters.")
            existing = next(m for m in cfg["members"]
                            if m.get("opt_in") is True and m.get("discord_id") == uid)
            if existing.get("wow_opt_in") is True:
                raise LinkError("This member is already linked for both sources.")
            existing["wow_opt_in"] = True
        else:
            cfg["members"].append({"discord_id": uid, "character": character, "opt_in": True,
                                   "wow_opt_in": wow_opt_in is True})
        with closing(sqlite3.connect(folder / "activity.sqlite3", timeout=1)) as db:
            reader.stats(db)  # Reject caches owned by a different Discord channel.
            _replace(path, original, cfg, guild_id, channel_id)
            try:
                bot.refresh(folder, path, db)
            except Exception:
                # Never re-enable a revoked account after a cache or report failure.
                return "Link change saved. Run an offline refresh before using the cache or leaderboard."
    return ""


def open_members(parent, guild_id, channel_id, on_change=None):
    """Show the scoped, nonmodal editor. Invoke on_change() on Tk after a commit."""
    import tkinter as tk
    from tkinter import messagebox, ttk

    win = tk.Toplevel(parent)
    win.title("Member links · Guild XP")
    win.transient(parent)
    win.columnconfigure(0, weight=1)
    win.rowconfigure(0, weight=1)
    pane = ttk.Frame(win, padding=18)
    pane.grid(sticky="nsew")
    pane.columnconfigure(0, weight=1)
    pane.rowconfigure(2, weight=1)
    ttk.Label(pane, text="Member links", font=("Segoe UI", 15, "bold")).grid(sticky="w")
    ttk.Label(pane, text=f"Server {guild_id}   ·   Channel {channel_id}").grid(sticky="w", pady=(3, 10))
    table = ttk.Treeview(pane, columns=("character", "user", "sources"),
                         show="headings", selectmode="browse", height=7)
    table.heading("character", text="WoW character")
    table.heading("user", text="Discord user ID")
    table.heading("sources", text="XP sources")
    table.column("sources", width=135)
    table.grid(sticky="nsew")
    scroll = ttk.Scrollbar(pane, orient="vertical", command=table.yview)
    scroll.grid(row=2, column=1, sticky="ns")
    table.configure(yscrollcommand=scroll.set)
    actions = ttk.Frame(pane)
    actions.grid(sticky="ew", pady=(6, 12))
    count = tk.StringVar(win)
    ttk.Label(actions, textvariable=count).pack(side="left")
    uid, character = tk.StringVar(win), tk.StringVar(win)
    verified, consent, wow_consent = tk.BooleanVar(win), tk.BooleanVar(win), tk.BooleanVar(win)
    fields = ttk.Frame(pane)
    fields.grid(sticky="ew")
    fields.columnconfigure((0, 1), weight=1)
    widgets = []
    for col, (label, var) in enumerate((("Discord user ID", uid), ("Exact WoW character", character))):
        ttk.Label(fields, text=label).grid(row=0, column=col, sticky="w")
        entry = ttk.Entry(fields, textvariable=var, width=27)
        entry.grid(row=1, column=col, sticky="ew", pady=(4, 8), padx=(0, 8) if not col else 0)
        widgets.append(entry)
    scope = tk.StringVar(win)
    ownership = ttk.Checkbutton(pane, text="I verified that this member controls both accounts.", variable=verified)
    ownership.grid(sticky="w")
    permission = ttk.Checkbutton(pane, textvariable=scope, variable=consent)
    permission.grid(sticky="w", pady=(4, 0))
    game = ttk.Checkbutton(pane, text="They also opted in to XP from WoW relay messages.",
                           variable=wow_consent)
    game.grid(sticky="w", pady=(4, 10))
    status = tk.StringVar(win)
    results = queue.SimpleQueue()
    days = None
    busy = False

    def reset(*_):
        verified.set(False)
        consent.set(False)
        wow_consent.set(False)

    uid.trace_add("write", reset)
    character.trace_add("write", reset)

    def load():
        nonlocal days
        reset()
        table.delete(*table.get_children())
        days = None
        count.set("")
        try:
            cfg, names = _load(bot.PRIVATE / "config.json", guild_id, channel_id)
            days = cfg.get("history_days", reader.DEFAULT_HISTORY_DAYS)
            wow = {m["discord_id"] for m in cfg["members"]
                   if m.get("opt_in") is True and m.get("wow_opt_in") is True}
            for user, name in sorted(names.items(), key=lambda pair: pair[1].casefold()):
                source = "Discord + WoW" if user in wow else "Discord"
                table.insert("", "end", iid=user, values=(name, user, source))
            count.set(f"{len(names)} linked")
            scope.set(f"They opted in to Discord XP for the last {days} days and future posts.")
            status.set("To add WoW XP, double-click a Discord link and verify both permissions.")
        except (ValueError, OSError, reader.DiscordError):
            status.set("Check the configured server, channel and local settings, then refresh.")
        for w in widgets:
            w.state(["!disabled" if days else "disabled"])
        reload_button.state(["!disabled"])

    def poll():
        nonlocal busy
        try:
            saved, message = results.get_nowait()
        except queue.Empty:
            win.after(100, poll)
            return
        busy = False
        load()
        if saved:
            uid.set("")
            character.set("")
        if days is not None:
            status.set(message)
        if saved and on_change:
            on_change()

    def edit(remove=False):
        nonlocal busy
        if busy or days is None:
            return
        user, name = uid.get(), character.get()
        if remove:
            selection = table.selection()
            if not selection:
                status.set("Select a linked character first.")
                return
            user = selection[0]
            name = table.set(user, "character")
            if not messagebox.askyesno("Unlink member",
                    f"Remove {name} ({user}) and clear their cached Discord and WoW activity?",
                    parent=win, default="no"):
                return
        opts = dict(remove=remove, verified=verified.get(), opt_in=consent.get(), wow_opt_in=wow_consent.get())
        reset()
        busy = True
        for w in [*widgets, reload_button]:
            w.state(["disabled"])
        status.set("Checking for an active sync and updating the local leaderboard…")

        def work():
            try:
                warning = change_link(guild_id, channel_id, days, user, name, **opts)
                results.put((True, warning or ("Member unlinked." if remove else "Linked. Sync to update XP.")))
            except LinkError as exc:
                results.put((False, str(exc)))
            except (reader.DiscordError, sqlite3.Error):
                results.put((False, "Check the local database and retry after any active sync finishes."))
            except Exception:
                results.put((False, "Check the local configuration and folder permissions."))

        threading.Thread(target=work).start()
        win.after(100, poll)

    def fill(event):
        user = table.identify_row(event.y)
        if user and not busy:
            uid.set(user)
            character.set(table.set(user, "character"))

    table.bind("<Double-Button-1>", fill)
    unlink = ttk.Button(actions, text="Unlink selected", command=lambda: edit(True))
    unlink.pack(side="right")
    reload_button = ttk.Button(actions, text="Refresh", command=load)
    reload_button.pack(side="right", padx=8)
    save = ttk.Button(pane, text="Save link", command=edit)
    save.grid(sticky="w")
    widgets.extend((ownership, permission, game, unlink, save))
    ttk.Label(pane, textvariable=status, wraplength=430).grid(sticky="w", pady=(12, 0))
    win.protocol("WM_DELETE_WINDOW", lambda: None if busy else win.destroy())
    load()
    return win
