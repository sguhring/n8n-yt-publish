"""Write the comment to pin under each queue video once it is public, and remind you to pin it.

queue_run.py hands a video over days before it goes public, and a private video takes no comments.
So this runs on its own shortly after the publish times (setup/install-comment-task.ps1). For every
video in logs/queue.json whose time has passed it takes the text from the video's text file in done/
("### Pinned comment" with a code block, or "Pinned comment: ..."; German and Spanish work too) and
runs the n8n workflow YtPinComment01. That workflow writes only if the video is public and the
channel has no comment of its own there yet, so nothing is posted twice.

Pinning itself has no API: the bot sends the link, you hold the comment and tap Pin.

Only videos published after the first run count; older ones are left alone. Off: COMMENTS=off in .env.

Usage:
    python scripts/comment_run.py --dry-run             # show what is due; starts nothing
    python scripts/comment_run.py --check VIDEO_ID      # ask YouTube through n8n, write nothing
    python scripts/comment_run.py                       # write the comments that are due

Files: logs/comments.json (what was written), logs/last_comment_run.out (n8n's output).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import intake
import queue_run as qr
import telegram_check as tc

STATE = tc.REPO / "logs" / "comments.json"
RUN_OUT = tc.REPO / "logs" / "last_comment_run.out"
WORKFLOW = "YtPinComment01"
AFTER = timedelta(minutes=3)     # YouTube needs a moment to switch a scheduled video to public
WINDOW = timedelta(days=4)       # later than this a video is left alone
MAX_TRIES = 6
FINAL = {"posted", "already", "no_text"}
RUN_TIMEOUT_S = 10 * 60
LOCK_WAIT_S = 30 * 60            # an upload may be running
COMMENT_MAX = 10_000             # YouTube's limit


def load_state() -> dict:
    if not STATE.exists():
        return {}
    return json.loads(STATE.read_text(encoding="utf-8"))  # damaged: stop, rather than guess


def save_state(state: dict) -> None:
    STATE.parent.mkdir(exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(STATE)


def due(ledger: dict, state: dict, now: datetime) -> list[dict]:
    """Queue videos whose publish time has passed and that have no comment from here yet."""
    since = datetime.fromisoformat(state["since"]) if state.get("since") else now
    out = []
    for key, e in ledger.items():
        slot, video_id = datetime.fromisoformat(e["slot"]), e.get("video_id")
        old = state.get("videos", {}).get(video_id, {})
        if (e["state"] == "done" and video_id and slot >= since and now - WINDOW <= slot <= now - AFTER
                and old.get("state") not in FINAL and old.get("tries", 0) < MAX_TRIES):
            out.append({"key": key, "name": e["name"], "slot": slot, "video_id": video_id})
    return sorted(out, key=lambda x: x["slot"])


def comment_for(root: Path, item: dict) -> str | None:
    """The comment from the text file in done/. None: the entry is not there. '': it names no comment."""
    path, size = item["key"].rsplit("|", 1)
    name = path.rsplit("/", 1)[-1]
    for folder in sorted((root / "done").glob(f"{item['slot']:%Y-%m-%d} *")):
        for video in folder.rglob("*"):
            if video.name == name and video.is_file() and video.stat().st_size == int(size):
                meta = intake.pick_meta(video.parent, video)
                return intake.parse_meta(intake.read_text(meta))["comment"] if meta else ""
    return None


def read_result(text: str) -> dict:
    """The last node's item from the output of `n8n execute`."""
    start = text.find("\n{", max(text.rfind("Execution was"), 0))
    try:
        data, _ = json.JSONDecoder().raw_decode(text[start + 1:])
        return data["data"]["resultData"]["runData"]["Result"][0]["data"]["main"][0][0]["json"]
    except (ValueError, KeyError, IndexError, TypeError):
        return {"outcome": "failed", "reason": f"no readable result from n8n, see logs/{RUN_OUT.name}"}


def run_n8n(video_id: str, text: str, check_only: bool) -> dict:
    env = tc.n8n_env({})
    env["YT_COMMENT_JOB"] = json.dumps({"videoId": video_id, "text": text, "checkOnly": check_only}, ensure_ascii=False)
    with RUN_OUT.open("w", encoding="utf-8", errors="replace") as out:
        proc = subprocess.Popen([tc.n8n_command(), "execute", f"--id={WORKFLOW}"], env=env, stdout=out,
                                stderr=subprocess.STDOUT, cwd=tc.REPO, creationflags=tc.NO_WINDOW)
        try:
            proc.wait(timeout=RUN_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            tc.kill_tree(proc.pid)
            return {"outcome": "failed", "reason": "n8n took too long and was stopped"}
    return read_result(RUN_OUT.read_text(encoding="utf-8", errors="replace"))


def reminder(name: str, video_id: str, r: dict) -> str:
    link = f"https://www.youtube.com/watch?v={video_id}"
    if r.get("commentId"):
        link += f"&lc={r['commentId']}"
    return (f"📌 Comment is up, please pin it: {r.get('title') or name}\n“{r.get('text', '')}”\n\n"
            f"{link}\nOpen it, hold the comment (or ⋮) and choose Pin.\n"
            f"In Studio: https://studio.youtube.com/video/{video_id}/comments")


def wait_for_lock():
    until = time.time() + LOCK_WAIT_S
    while (lock := tc.acquire_lock()) is None and time.time() < until:
        time.sleep(15)
    return lock


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="show what is due, start nothing")
    ap.add_argument("--check", metavar="VIDEO_ID", help="read-only n8n run for one video, writes nothing")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if stream:
            stream.reconfigure(encoding="utf-8")
    tc.load_env()
    if os.environ.get("COMMENTS", "on").strip().lower() in ("off", "false", "no", "0", "aus"):
        print("COMMENTS=off in .env") if sys.stdout else None
        return 0
    if args.check:
        if not re.fullmatch(r"[A-Za-z0-9_-]{11}", args.check):
            ap.error("not a YouTube video id")
        print(json.dumps(run_n8n(args.check, "(check only)", True), ensure_ascii=False, indent=1))
        return 0

    try:
        ledger, state = qr.load_ledger(), load_state()
    except ValueError as e:
        tc.log(f"comments: logs/queue.json or logs/comments.json cannot be read: {e}")
        return 1
    now = datetime.now()
    if not state.get("since") and not args.dry_run:
        state = {"since": now.isoformat(timespec="seconds"), "videos": {}}
        save_state(state)
        tc.log("comments: first run; only videos published from now on get a comment")
    items = due(ledger, state, now)
    if not items:
        if args.dry_run:
            print("nothing due")
        return 0
    try:
        root = qr.queue_root()
    except qr.QueueError as e:
        tc.log(f"comments: {e}")
        return 1
    if args.dry_run:
        for i in items:
            print(f"{i['slot']:%d.%m. %H:%M}  {i['video_id']}  {i['name']}: {comment_for(root, i)!r}")
        return 0

    token, chat_id = (os.environ.get(k, "").strip() for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"))
    if not token or not chat_id:
        tc.log("comments: TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID missing in .env")
        return 2
    lock = wait_for_lock()  # shared with queue_run.py and telegram_check.py: one n8n run at a time
    if lock is None:
        tc.log("comments: an upload is still running; next time")
        return 0
    tg = tc.Telegram(token, os.environ.get("TELEGRAM_API_BASE", "https://api.telegram.org"))
    state = load_state()  # another run may have finished while this one waited
    for item in due(ledger, state, datetime.now()):
        vid, name = item["video_id"], item["name"]
        entry = state["videos"].setdefault(vid, {"name": name, "tries": 0})
        entry["at"] = datetime.now().isoformat(timespec="seconds")
        try:
            text = comment_for(root, item)
        except (OSError, intake.IntakeError) as e:
            tc.log(f"comments: {name}: {e}")
            text = None
        if text is None:
            entry.update(state="no_folder", tries=entry["tries"] + 1)
            tc.log(f"comments: {name}: its folder in done/ was not found")
        elif not text:
            entry["state"] = "no_text"
            tc.log(f"comments: {name}: its text file names no comment")
        elif len(text) > COMMENT_MAX:
            entry["state"] = "no_text"
            tc.log(f"comments: {name}: the comment is longer than {COMMENT_MAX} characters")
        else:
            entry.update(state="running", tries=entry["tries"] + 1)
            save_state(state)
            since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - 2))
            r = run_n8n(vid, text, False)
            tc.Batch(tg, chat_id, WORKFLOW).clean_up({}, since)
            entry.update(state=r.get("outcome") or "failed", reason=r.get("reason"), comment_id=r.get("commentId"))
            tc.log(f"comments: {name} ({vid}): {entry['state']}" + (f", {r['reason']}" if r.get("reason") else ""))
            if entry["state"] == "posted":
                save_state(state)
                tc.notify(tg, chat_id, None, reminder(name, vid, r))
            elif entry["state"] == "failed" and entry["tries"] in (1, MAX_TRIES):
                again = "It will be tried again." if entry["tries"] < MAX_TRIES else "It will not be tried again."
                tc.notify(tg, chat_id, None, f"⚠️ No comment under {name}: {str(r.get('reason'))[:300]}. {again}")
        save_state(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
