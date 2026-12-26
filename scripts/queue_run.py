"""Publish from a queue folder on fixed days: put videos in, this script gives each one its date.

The queue is an ordinary folder, e.g. in Google Drive for desktop (QUEUE_DIR in .env):

    Queue/
      shorts/     one Short per slot, on YouTube and TikTok      QUEUE_SHORTS=daily 20:00
      long/       long videos, on YouTube only                   QUEUE_LONG=wed,sun 17:00
      done/       handed over: moved here with the publish date in front of the name
      check/      something went wrong after the upload had started: look at it yourself

An entry is a folder with one video (plus meta.txt and thumbnails, as for the Telegram bot) or a single
video file with its texts and covers named after it (taxi.mp4, taxi.txt, taxi-cover.jpg). Entries go out
in the order of their names, so "01 taxi", "02 markt" sets the order. A date in the text file
("Publish: 29.12.2026 20:00") is kept instead; if text or date are unclear, the entry waits and the bot says why.

Each run fills the free slots of the next QUEUE_DAYS_AHEAD days: it runs the same n8n workflow as the
Telegram bot, with the slot as publish date. YouTube and Buffer then publish by themselves at that time,
so the PC only has to be on once within those days. The bot reports every video.

Nothing is uploaded twice: an entry is written to logs/queue.json before its upload starts. If the upload
never began (no sign-in, no internet), the entry stays in the queue and the next run tries again; if it
began, the entry goes to check/ and is not repeated.

Usage:
    python scripts/queue_run.py --dry-run     # show what would be scheduled when; changes nothing
    python scripts/queue_run.py               # schedule it (setup/install-queue-task.ps1 does this twice a day)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import intake
import telegram_check as tc

LEDGER = tc.REPO / "logs" / "queue.json"
LEAD = timedelta(minutes=45)     # a slot closer than this is too late: upload and transcription take time
NOTICE = timedelta(hours=26)     # an empty slot is reported about a day before
SETTLED_S = 120                  # a file changed more recently may still be copying or syncing
COPYING = ": still being copied, next run"
PARTIAL = {".tmp", ".part", ".partial", ".crdownload", ".gdownload"}
KINDS = {"shorts": ("QUEUE_SHORTS", "daily 20:00"), "long": ("QUEUE_LONG", "wed,sun 17:00")}
DAYS = {**intake.WEEKDAYS, "mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6,
        "mo": 0, "di": 1, "mi": 2, "do": 3, "fr": 4, "sa": 5, "so": 6}


class QueueError(Exception):
    pass


# ---------------------------------------------------------------- slots
def parse_rule(text: str) -> tuple[set[int], tuple[int, int]] | None:
    """'daily 20:00' or 'wed,sun 17:00' -> weekdays and time; 'off' -> None."""
    text = text.strip().lower()
    if text in ("off", "none", "aus"):
        return None
    m = re.fullmatch(r"(.+?)\s+(\d{1,2}):(\d{2})", text)
    if not m or int(m[2]) > 23 or int(m[3]) > 59:
        raise QueueError(f"'{text}' is not a schedule. Write e.g. 'daily 20:00', 'wed,sun 17:00' or 'off'.")
    if m[1] in ("daily", "täglich", "taeglich"):
        return set(range(7)), (int(m[2]), int(m[3]))
    names = [d for d in re.split(r"[,\s]+", m[1]) if d]
    unknown = [d for d in names if d not in DAYS]
    if unknown:
        raise QueueError(f"Unknown day in '{text}': {', '.join(unknown)}")
    return {DAYS[d] for d in names}, (int(m[2]), int(m[3]))


def taken_days(kind: str, ledger: dict) -> set[date]:
    return {datetime.fromisoformat(e["slot"]).date() for e in ledger.values()
            if e["kind"] == kind and e["state"] != "retry"}


def own_slot(text: str, rule, now: datetime) -> datetime:
    """The publish date from the text file; without a time, the usual one of this folder."""
    o = intake.parse_options(text, now)
    if o.problem and rule:
        o = intake.parse_options(f"{text} {rule[1][0]}:{rule[1][1]:02d}", now)
    if not o.when or o.unknown:
        raise QueueError(f"the date in its text file is not clear: '{text[:120]}'. Write e.g. 'Publish: 29.12.2026 20:00'")
    if o.when < now + LEAD:
        raise QueueError(f"its publish date {o.when:%d.%m.%Y %H:%M} is over or too close")
    return o.when


def free_slots(rule, kind: str, ledger: dict, now: datetime, days: int) -> list[datetime]:
    if rule is None:
        return []
    weekdays, (h, m) = rule
    taken = taken_days(kind, ledger)
    out = []
    for n in range(days + 1):
        slot = (now + timedelta(days=n)).replace(hour=h, minute=m, second=0, microsecond=0)
        if slot.weekday() in weekdays and slot > now + LEAD and slot.date() not in taken:
            out.append(slot)
    return out


# ---------------------------------------------------------------- the queue folder
def key_of(video: Path, root: Path) -> str:
    return f"{video.relative_to(root).as_posix()}|{video.stat().st_size}"


def entries(root: Path, kind: str, ledger: dict, notes: list[str]) -> list[dict]:
    """What waits in shorts/ or long/, in name order. Unusable entries are named in notes and skipped."""
    out = []
    folder = root / kind
    loose = [f for f in folder.iterdir() if f.is_file()]
    lone_texts = [t for t in loose if t.suffix.lower() in intake.TEXT_EXT and not any(
        v.suffix.lower() in intake.VIDEO_EXT and intake.belongs_to(t, v) for v in loose)]
    for p in sorted(folder.iterdir(), key=intake.natural_key):
        if p.name.startswith((".", "~")) or p.name.lower() == "desktop.ini":
            continue
        if p.is_dir():
            videos = intake.videos_in(p)
            if len(videos) != 1:
                notes.append(f"{kind}/{p.name}: {'no video' if not videos else f'{len(videos)} videos'} inside, one is needed")
                continue
            video, files = videos[0], [f for f in p.rglob("*") if f.is_file()]
        elif p.suffix.lower() in intake.VIDEO_EXT:
            video = p
            files = [f for f in folder.iterdir() if f.is_file() and intake.belongs_to(f, p)]
        else:
            continue
        if any(f.suffix.lower() in PARTIAL for f in files) or any(
                time.time() - max(f.stat().st_mtime, f.stat().st_ctime) < SETTLED_S for f in files):
            notes.append(f"{kind}/{p.name}{COPYING}")
            continue
        old = ledger.get(key_of(video, root))
        if old and old["state"] != "retry":
            notes.append(f"{kind}/{p.name}: was already handed over for {old['slot'][:16]}, not sent again")
            continue
        try:
            meta = intake.pick_meta(video.parent, video, shared=not p.is_dir())
        except intake.IntakeError as e:
            notes.append(f"{kind}/{p.name}: {e}")
            continue
        if not meta and not p.is_dir() and lone_texts:  # better no upload than one with the wrong text
            notes.append(f"{kind}/{p.name}: no text file of that name, but {lone_texts[0].name} lies next to it. "
                         f"Put the video and its text file into a folder of their own")
            continue
        info = intake.parse_meta(intake.read_text(meta)) if meta else {}
        out.append({"path": p, "video": video, "files": files, "kind": kind, "meta": info})
    return out


def problem_of(entry: dict) -> str | None:
    """Reads the video, so only for entries that are about to go out."""
    try:
        media = intake.probe(entry["video"])
    except Exception:
        return "the video cannot be read"
    if entry["kind"] == "shorts" and not media["is_short"]:
        return "not a Short (upright and at most 3 minutes)"
    if entry["kind"] == "long" and media["is_short"]:
        return "this is a Short, it belongs in shorts/"
    return None


def message_for(entry: dict, slot: datetime) -> str:
    """The same words a person would send to the bot."""
    words = [f'"{entry["path"]}"', slot.strftime("%d.%m.%Y %H:%M")]
    if entry["kind"] == "long":
        words.append("no tiktok")
    elif not entry["meta"].get("tiktok"):  # "TikTok: no" or "draft" in the text file decides for that one video
        words.append("tiktok")
    return " ".join(words)


def put_away(entry: dict, root: Path, where: str, slot: datetime) -> None:
    p = entry["path"]
    name = f"{slot:%Y-%m-%d} {p.name if p.is_dir() else p.stem}"
    dest = root / where / name
    n = 2
    while dest.exists():
        dest = root / where / f"{name} ({n})"
        n += 1
    if p.is_dir():
        shutil.move(str(p), str(dest))
    else:
        dest.mkdir(parents=True)
        for f in entry["files"]:
            shutil.move(str(f), str(dest / f.name))


# ---------------------------------------------------------------- one upload
def load_ledger() -> dict:
    if not LEDGER.exists():
        return {}
    return json.loads(LEDGER.read_text(encoding="utf-8"))  # damaged: stop, rather than upload twice


def save_ledger(ledger: dict) -> None:
    LEDGER.parent.mkdir(exist_ok=True)
    tmp = LEDGER.with_suffix(".tmp")
    tmp.write_text(json.dumps(ledger, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(LEDGER)


def read_result() -> dict:
    """What the n8n run did, from its output: did the upload start, which video, which outcome?"""
    try:
        text = tc.RUN_OUT.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"started": True}
    start = text.find("\n{", max(text.rfind("Execution was"), 0))
    try:
        data, _ = json.JSONDecoder().raw_decode(text[start + 1:])
        nodes = data["data"]["resultData"]["runData"]
    except (ValueError, KeyError, TypeError):
        # No readable result. n8n names every failed node; without a trace of the upload node it is
        # unknown whether the upload began, and unknown counts as begun.
        return {"started": True}

    def first(name: str) -> dict:
        try:
            return nodes[name][0]["data"]["main"][0][0]["json"]
        except (KeyError, IndexError, TypeError):
            return {}

    upload = "Upload to YouTube (private)"
    error = ((nodes.get(upload) or [{}])[0].get("error") or {}).get("message", "")
    refused = bool(re.search(r"reconnect|credential|unauthori[sz]ed|refresh token|quota", error, re.IGNORECASE))
    reply = first("Build reply")
    return {"started": upload in nodes and not refused, "error": error, "video_id": first(upload).get("uploadId"),
            "outcome": reply.get("outcome"), "tiktok": reply.get("tiktok")}


def say(tg: tc.Telegram, chat_id: str, text: str) -> int:
    return tg.call("sendMessage", chat_id=chat_id, text=text)["message_id"]


def once_a_day(ledger_dir: Path, text: str) -> bool:
    """True if this notice was not sent yet today."""
    f = ledger_dir / "queue_notice.json"
    today = f"{datetime.now():%Y-%m-%d}"
    try:
        old = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old = {}
    seen = old.get("texts", []) if old.get("day") == today else []
    if text in seen:
        return False
    f.write_text(json.dumps({"day": today, "texts": [*seen, text]}, ensure_ascii=False), encoding="utf-8")
    return True


def start_drive(root: Path, wait_s: int = 90) -> None:
    """Google Drive for desktop may simply not be running; its drive letter then does not exist."""
    exes = sorted(Path(os.environ.get("ProgramFiles", "C:/Program Files")).glob(
        "Google/Drive File Stream/*/GoogleDriveFS.exe"), key=lambda p: p.stat().st_mtime)
    if not exes or Path(root.anchor).exists():
        return
    tc.log("queue: starting Google Drive")
    try:
        subprocess.Popen([str(exes[-1])], creationflags=getattr(subprocess, "DETACHED_PROCESS", 0), close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        tc.log(f"queue: could not start Google Drive: {e}")
        return
    until = time.time() + wait_s
    while time.time() < until and not root.is_dir():
        time.sleep(3)


def queue_root() -> Path:
    text = os.environ.get("QUEUE_DIR", "").strip()
    if not text:
        raise QueueError("QUEUE_DIR is missing in .env (docs/setup.md, section 7).")
    root = Path(os.path.expandvars(os.path.expanduser(text)))
    if not root.is_dir():
        start_drive(root)
    if not root.is_dir():
        raise QueueError(f"The queue folder {root} is not there. Is Google Drive running and signed in?")
    return root


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="show the plan, change nothing")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if stream:
            stream.reconfigure(encoding="utf-8")
    tc.load_env()
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    tg = tc.Telegram(token, os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org"))

    def tell(text: str) -> None:
        tc.log(f"queue: {text}")
        if not args.dry_run and once_a_day(LEDGER.parent, text):
            try:
                say(tg, chat_id, f"🗂️ {text}")
            except Exception as e:
                tc.log(f"queue: Telegram not reached: {e}")

    lock = None
    if not args.dry_run:
        if not token or not chat_id:
            tc.log("queue: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID missing in .env")
            return 2
        lock = tc.acquire_lock()  # shared with telegram_check.py: one n8n run at a time
        if lock is None:
            tc.log("queue: an upload is running; next time")
            return 0
    try:
        root = queue_root()
        days = min(max(int(os.environ.get("QUEUE_DAYS_AHEAD") or 3), 1), 9)  # Buffer's free plan holds 10 posts
        rules = {k: parse_rule(os.environ.get(var, "").strip() or default) for k, (var, default) in KINDS.items()}
        ledger = load_ledger()
    except (QueueError, ValueError) as e:
        tell(str(e))
        return 1
    if not args.dry_run:
        for name in (*KINDS, "done", "check"):
            (root / name).mkdir(exist_ok=True)

    now = datetime.now()
    plan, notes, short_of = [], [], []
    for kind in KINDS:
        if not (root / kind).is_dir():
            continue
        waiting = entries(root, kind, ledger, notes)
        used = taken_days(kind, ledger)
        for entry in [e for e in waiting if e["meta"].get("schedule")]:  # a date of its own goes first
            waiting.remove(entry)
            try:
                slot = own_slot(entry["meta"]["schedule"], rules[kind], now)
                if slot.date() in used:
                    raise QueueError(f"{slot:%d.%m.%Y} already has a video from {kind}/")
                if problem := problem_of(entry):
                    raise QueueError(problem)
            except QueueError as e:
                notes.append(f"{kind}/{entry['path'].name}: {e}")
                continue
            used.add(slot.date())
            plan.append((slot, entry))
        for slot in free_slots(rules[kind], kind, ledger, now, days):
            if slot.date() in used:
                continue
            while waiting:
                entry = waiting.pop(0)
                problem = problem_of(entry)
                if not problem:
                    plan.append((slot, entry))
                    break
                notes.append(f"{kind}/{entry['path'].name}: {problem}")
            else:
                if slot < now + NOTICE:
                    short_of.append(f"{kind} for {slot:%a %d.%m. %H:%M}")
    plan.sort(key=lambda x: x[0])

    if args.dry_run:
        for slot, e in plan:
            print(f"{slot:%a %d.%m.%Y %H:%M}  {e['kind']:6}  {e['path'].name}   ->  {message_for(e, slot)}")
        for n in notes:
            print(f"skipped   {n}")
        for s in short_of:
            print(f"no video  {s}")
        return 0

    batch = tc.Batch(tg, chat_id, os.environ.get("TELEGRAM_WORKFLOW_ID", "YtTelegramIntake01"))
    for slot, e in plan:
        key, text = key_of(e["video"], root), message_for(e, slot)
        if slot < datetime.now() + timedelta(minutes=20):
            continue  # the runs before it took too long; the next run finds another slot
        try:
            mid = say(tg, chat_id, f"🗂️ From the queue: {e['path'].name}\n{e['kind']}, {slot:%a %d.%m.%Y %H:%M}")
        except Exception as err:
            tc.log(f"queue: Telegram not reached, nothing started: {err}")
            return 1
        ledger[key] = {"kind": e["kind"], "name": e["path"].name, "slot": slot.isoformat(), "state": "running"}
        save_ledger(ledger)
        tc.RUN_OUT.unlink(missing_ok=True)
        batch.run({"message_id": mid, "chat": {"id": int(chat_id)}, "text": text})
        r = read_result()
        ledger[key].update({k: r.get(k) for k in ("video_id", "outcome")}, tiktok=(r.get("tiktok") or {}).get("status"))
        if not r["started"]:
            ledger[key]["state"] = "retry"
            save_ledger(ledger)
            tell(f"{e['path'].name} was not uploaded and stays in the queue"
                 + (f": {r['error'][:200]}" if r.get("error") else ". The reply above says why."))
            break  # most likely the next one would fail the same way
        good = r.get("outcome") == "scheduled"
        ledger[key]["state"] = "done" if good else "check"
        save_ledger(ledger)
        try:
            put_away(e, root, "done" if good else "check", slot)
        except OSError as err:  # the ledger already keeps it from going out again
            tc.log(f"queue: could not move {e['path'].name}: {err}")
        if not good:
            tell(f"{e['path'].name} is probably on YouTube, but not scheduled properly. It is in check/ and will not be sent again; "
                 f"look at it in YouTube Studio" + (f" (video {r['video_id']})." if r.get("video_id") else "."))
        if batch.stopped:
            break  # /stop from the phone
    notes = [n for n in notes if not n.endswith(COPYING)]  # normal, solves itself
    if notes:
        tell("Skipped: " + "; ".join(notes))
    if short_of:
        tell("No video in the queue for: " + ", ".join(short_of))
    while batch.pending:  # paths sent to the bot meanwhile
        batch.run(batch.pending.popleft())
    return 0


if __name__ == "__main__":
    sys.exit(main())
