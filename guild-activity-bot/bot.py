"""Single-channel guild activity bot. Local reports only. Python 3.10+."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from html import escape
from itertools import chain
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time
import unicodedata

import discord_reader as reader
import game_activity

BASE = Path(__file__).resolve().parent
PRIVATE = BASE / "private"
LEVELS = [(0, 0), (50, 1), (150, 3), (350, 5), (700, 10), (1200, 15)]


def configuration(path):
    """Load and validate this worker's settings, then bind its reader to the selected window."""
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    required = {"channel_id", "guild_id", "members", "poll_seconds"}
    if not isinstance(cfg, dict) or set(cfg) - {"history_days"} != required:
        raise ValueError("Use the example configuration. Never put a token in the config file.")
    for k in ("guild_id", "channel_id"):
        if not re.fullmatch("[1-9][0-9]{14,19}", str(cfg[k])) or not isinstance(cfg[k], str):
            raise ValueError("Set the server and channel IDs as decimal strings.")
    if not isinstance(cfg["members"],list) or type(cfg["poll_seconds"]) is not int or cfg["poll_seconds"] < 300:
        raise ValueError("Use a members list and a poll interval of at least 300 seconds.")
    aliases, names = {}, set()
    for link in cfg["members"]:
        if not isinstance(link, dict):
            raise ValueError("Invalid member record.")
        if link.get("opt_in") is not True:
            continue
        uid = link.get("discord_id")
        label = link.get("character")
        if (not isinstance(uid,str) or not re.fullmatch("[1-9][0-9]{14,19}",uid)
                or not isinstance(label,str) or not 1<=len(label)<=60
                or not label[0].isalpha() or any(not (c.isalpha() or c in " '-") for c in label)):
            raise ValueError("Use a Discord user ID and a verified character name.")
        canonical = " ".join(unicodedata.normalize("NFC",label).casefold().split())
        if uid in aliases or canonical in names:
            raise ValueError("Duplicate opted-in account or character. Verify each link individually.")
        aliases[uid] = label
        names.add(canonical)
    try:
        reader.configure(cfg["guild_id"], cfg["channel_id"],
                         history_days=cfg.get("history_days", reader.DEFAULT_HISTORY_DAYS))
    except reader.DiscordError as exc:
        raise ValueError(str(exc)) from None
    return cfg, aliases


def standings(messages, names, now):
    """Recalculate from the latest complete slice. Never accumulate XP per run."""
    start = reader.window_start(now)
    events = defaultdict(list)
    seen = set()
    for m in messages:
        if (m["source"] not in ("discord", "wow") or m["author"] not in names or m["id"] in seen
                or not m["quality"] or not start<=m["at"]<=now):
            continue
        seen.add(m["id"])
        events[m["author"]].append((m["at"],m["id"],m["fingerprint"]))
    rows = []
    for uid, messages in events.items():
        last = -86400
        repeated, dates = {}, Counter()
        for at, _, fp in sorted(messages):
            day = at//86400
            if at-last<90 or at-repeated.get(fp,-86400)<86400 or dates[day]>=20:
                continue
            last=repeated[fp]=at
            dates[day]+=1
        xp = sum(dates.values()) * 10
        level = max(n for n,(points,days) in enumerate(LEVELS) if xp>=points and len(dates)>=days)
        rows.append(dict(character=names[uid],level=level,xp=xp,days=len(dates)))
    return sorted(rows,key=lambda r:(-r["level"],-r["xp"],-r["days"],r["character"].casefold()))


def publish(folder, rows, last):
    days = reader.history_days()
    when = datetime.fromtimestamp(last,timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if last else "No successful sync"
    cells = "".join("<tr><td>"+str(i)+"</td><td>"+escape(r['character'])+"</td><td>"+
                    str(r['level'])+"</td><td>"+str(r['xp'])+"</td><td>"+str(r['days'])+"</td></tr>"
                    for i,r in enumerate(rows,1))
    html = """<!DOCTYPE html><html lang="en"><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Guild activity</title><style>
    body{margin:4vh auto;padding:1rem;max-width:54rem;background:#101819;color:#e7eeeb;font:16px/1.6 system-ui}
    table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}
    td,th{text-align:left;padding:8px;border-bottom:1px solid #394344}th{color:#93dfc4}
    p{color:#b6c9c7}small{color:#eac887}h1{margin:0;font:36px Georgia,serif}tr:hover{background:#203436}
    </style><small>PRIVATE · GUILD ACTIVITY · PROMOTIONS OFF</small>
    <h1>Guild activity</h1><p>"""+str(days)+""" UTC dates · Last sync """+when+"""</p>
    <table><thead><tr><th>#</th><th>Character</th><th>Level</th><th>XP</th><th>Days</th></tr></thead>
    <tbody>"""+cells+"""</tbody></table><p>10 XP per eligible line · 90 seconds apart · 20 per day.
    Repeated content within 24 hours earns no extra XP. Only linked players’ Discord messages and
    optional confirmed WoW relay activity count.</p></html>"""
    report = {"last_sync":last,"history_days":days,"rows":rows}
    for filename,body in [("standings.json",json.dumps(report,indent=2)),("standings.html",html)]:
        with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=folder,delete=False) as f:
            f.write(body)
        tmp=Path(f.name)
        try:
            os.replace(tmp,folder/filename)
        finally:
            tmp.unlink(missing_ok=True)


@contextmanager
def exclusive_cycle(folder):
    # A separate SQLite lock survives multiple page commits, and the OS
    # releases it if the process exits unexpectedly. Never hold it at a prompt.
    with closing(sqlite3.connect(folder/"cycle.sqlite3", timeout=5)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError:
            raise reader.DiscordError("Cannot lock the activity folder. Stop other syncs and retry.") from None
        yield


def refresh(folder, config, db):
    cfg, names = configuration(config)
    reader.prune(db,set(names))
    now = int(time.time())
    game_activity.prune(db, cfg, names, now)
    info = reader.stats(db)
    events = chain(reader.iter_discord(db), game_activity.iter_events(db, cfg, names))
    rows = standings(events, names, now)
    publish(folder,rows,info["last_sync"])
    return cfg, names, info, len(rows)


def cycle(folder, config, mode, token=None, full=False):
    folder.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(folder/"activity.sqlite3",timeout=10)) as db:
        with exclusive_cycle(folder):
            cfg,names,info,count = refresh(folder,config,db)
        if names and mode in ("sync","run"):
            token=token or reader.read_token()
            with exclusive_cycle(folder):
                # An offline revocation can run while the prompt is open.
                cfg,names = configuration(config)
                try:
                    if names:
                        reader.sync(db,token,full=full,member_ids=set(names))
                finally:
                    # Apply opt-outs made during pagination, including on failure.
                    cfg,names,info,count = refresh(folder,config,db)
        print(f"{count} scoring characters, {info['messages']} stored records. "
              f"Sync complete: {bool(info['last_sync']) and not info['in_progress']}.",flush=True)
        if not names:
            print("No opted-in members. No connection made.",flush=True)
        return token,cfg["poll_seconds"]


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode",choices=["offline","sync","run"],nargs="?",default="offline")
    p.add_argument("--full",action="store_true",help="Reconcile the whole scoring window on the first sync.")
    args=p.parse_args()
    token=None
    full=args.full
    while True:
        token, delay=cycle(PRIVATE,PRIVATE/"config.json",args.mode,token,full)
        if args.mode!="run":
            return
        full=False
        time.sleep(delay)


if __name__=="__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Stopped.")
    except reader.DiscordError as error:
        sys.exit(str(error))
    except (OSError,sqlite3.Error,ValueError,KeyError,TypeError):
        sys.exit("Check private/config.json, its IDs, and local storage. No credentials or chat text logged.")
