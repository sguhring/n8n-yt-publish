"""Post a video to your TikTok account through Buffer (https://buffer.com).

TikTok's own API needs an app that TikTok has reviewed, and it does not approve apps for personal
use. Buffer is an approved app: connect the TikTok account there once, and Buffer's API posts for
you, with the caption, at once or at a set time. The API is part of Buffer's free plan, and the
file goes straight from this PC to Buffer (no public video URL, Google Sheet or Zapier needed).

One-time setup (docs/setup.md, section 6):
  1. buffer.com: create an account and connect your TikTok account as a channel
  2. publish.buffer.com/settings/api: create an API key with all scopes offered for account, posts
     and assets (assets:write is what uploads need)
  3. .env: BUFFER_API_KEY=...   (paste it yourself; .env is never committed)
  4. python scripts/tiktok.py status

Usage:
    python scripts/tiktok.py status                 # key valid? which TikTok accounts? (posts nothing)
    python scripts/tiktok.py post --video C:/path/video.mp4 --caption "Text #hashtag" [--draft]
                                  [--at 2026-11-18T18:00:00Z] [--account my_tiktok_name]
    python scripts/tiktok.py post --job-hex <hex>   # what the workflow runs: UTF-8 JSON with video,
                                                    # caption or caption_file, mode, publish_at, account

`post` prints one JSON object on stdout ({"ok": true, "status", "message", "post_id", "account", "url"}
or {"ok": false, "error"}) and always exits 0, so n8n can put the outcome into the reply. Progress
goes to stderr. The API key is never printed.

A post is created exactly once: if the connection drops while Buffer is creating it, the script
reports that instead of trying again, because a second try could post the video twice.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
TYPES = {".mp4", ".mov", ".webm"}   # what both Buffer and TikTok take
MAX_BYTES = 1024 ** 3               # Buffer: 1 GB per video
SINGLE_MAX = 90_000_000             # up to this size in one request (Buffer allows 100 MB per request)
CHUNK = 48 * 1024 * 1024            # bigger files in parts (tus protocol)
CAPTION_MAX = 2200                  # TikTok, counted in UTF-16 units
STATUS_WAITS = (5, 10, 20, 30, 45)  # seconds between looks at a post sent right away

ACCOUNTS = """query Accounts { account { organizations { id name } } }"""
CHANNELS = """query Channels($org: OrganizationId!) {
  channels(input: { organizationId: $org }) {
    id name displayName service isDisconnected isLocked isQueuePaused
  }
}"""
CREATE = """mutation CreatePost($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess { post { id status dueAt } }
    ... on MutationError { message }
  }
}"""
POST = """query Post($id: PostId!) { post(input: { id: $id }) { status externalLink error { message } } }"""


class TikTokError(Exception):
    pass


class NoConnection(TikTokError):
    """No answer: whether the server acted on the request is unknown."""


def log(msg: str) -> None:
    if sys.stderr:
        print(msg, file=sys.stderr, flush=True)


def load_env() -> None:
    """KEY=VALUE lines from .env; variables already set (e.g. by a test) win."""
    env_file = REPO / ".env"
    if not env_file.exists():
        return
    for raw in env_file.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key.isidentifier() and key not in os.environ:
            os.environ[key] = value.strip().strip('"')


def api_url() -> str:
    return os.environ.get("BUFFER_API_BASE", "https://api.buffer.com").rstrip("/")  # override: tests only


def upload_url() -> str:
    return os.environ.get("BUFFER_UPLOAD_BASE", "https://uploads.buffer.com").rstrip("/")


def api_key() -> str:
    key = os.environ.get("BUFFER_API_KEY", "").strip()
    if not key:
        raise TikTokError("TikTok is not set up: BUFFER_API_KEY is missing in .env (docs/setup.md, section 6).")
    return key


def call(method: str, url: str, *, body: bytes | None = None, headers: dict | None = None,
         timeout: float = 60) -> tuple[int, dict, bytes]:
    hdrs = {"Authorization": f"Bearer {api_key()}", "User-Agent": "n8n-yt-publish", **(headers or {})}
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, e.read()
    except OSError as e:  # URLError, timeouts and dropped connections
        raise NoConnection(f"No connection to Buffer: {getattr(e, 'reason', e)}") from None


def as_json(raw: bytes) -> dict:
    try:
        j = json.loads(raw.decode("utf-8") or "{}")
        return j if isinstance(j, dict) else {}
    except (ValueError, UnicodeDecodeError):
        return {}


def wait_hint(headers: dict) -> str:
    try:
        seconds = int(headers.get("retry-after", ""))
    except ValueError:
        return "Try again later."
    return f"Try again in {max(1, round(seconds / 60))} minutes."


BAD_KEY = "Buffer does not accept the API key. Create a new one at publish.buffer.com/settings/api and put it into .env."


def graphql(query: str, variables: dict | None = None) -> dict:
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    status, headers, raw = call("POST", api_url(), body=body, headers={"Content-Type": "application/json"})
    j = as_json(raw)
    errors = j.get("errors") or []
    codes = {str((e.get("extensions") or {}).get("code", "")) for e in errors if isinstance(e, dict)}
    if status == 401 or codes & {"UNAUTHENTICATED", "UNAUTHORIZED"}:
        raise TikTokError(BAD_KEY)
    if status == 429 or "RATE_LIMIT_EXCEEDED" in codes:
        raise TikTokError(f"Buffer's request limit for your plan is used up. {wait_hint(headers)}")
    if errors:
        raise TikTokError(f"Buffer refused the request: {str(errors[0].get('message') or errors[0])[:300]}")
    if status != 200 or not isinstance(j.get("data"), dict):
        raise TikTokError(f"Buffer answered with HTTP {status}.")
    return j["data"]


# ---------------------------------------------------------------- the TikTok account in Buffer
def tiktok_channels() -> list[dict]:
    found = []
    for org in (graphql(ACCOUNTS).get("account") or {}).get("organizations") or []:
        for ch in graphql(CHANNELS, {"org": org["id"]}).get("channels") or []:
            if ch.get("service") == "tiktok":
                found.append({**ch, "org": org["id"]})
    return found


def label(ch: dict) -> str:
    return str(ch.get("name") or ch.get("displayName") or ch["id"])


def pick_channel(channels: list[dict], wanted: str = "") -> dict:
    """The account named in channels/<id>.json ("tiktok_account"), else the only one there is."""
    if not channels:
        raise TikTokError("No TikTok account is connected in Buffer. Connect it at buffer.com (New Channel, TikTok).")
    names = ", ".join(label(c) for c in channels)
    if wanted:
        key = wanted.strip().lstrip("@").casefold()
        hits = [c for c in channels
                if key in {str(c.get(k) or "").lstrip("@").casefold() for k in ("id", "name", "displayName")}]
        if len(hits) != 1:
            raise TikTokError(f"tiktok_account '{wanted}' matches {len(hits)} TikTok accounts in Buffer (there: {names}).")
        ch = hits[0]
    elif len(channels) > 1:
        raise TikTokError(f"Buffer has several TikTok accounts ({names}). Name the right one as \"tiktok_account\" "
                          "in the channel file in channels/.")
    else:
        ch = channels[0]
    if ch.get("isDisconnected"):
        raise TikTokError(f"Buffer has lost the connection to {label(ch)}. Reconnect the account at buffer.com.")
    if ch.get("isLocked"):
        raise TikTokError(f"{label(ch)} is locked in Buffer (more channels than the plan allows).")
    return ch


# ---------------------------------------------------------------- upload
def upload_problem(status: int, headers: dict, raw: bytes) -> str:
    if status == 401:
        return BAD_KEY
    if status == 403:
        if as_json(raw).get("error") == "insufficient_scope":
            return ("The Buffer API key may not upload files (scope assets:write). Create a key with that scope at "
                    "publish.buffer.com/settings/api and put it into .env.")
        return "This Buffer account may not upload files to that organization."
    if status == 429:
        return f"Too many uploads to Buffer. {wait_hint(headers)}"
    why = {413: "the file is too large", 415: "the format is not supported",
           422: "Buffer could not read the video"}.get(status, "")
    text = as_json(raw).get("error") or raw.decode("utf-8", errors="replace")
    return f"Buffer refused the video (HTTP {status}{', ' + why if why else ''}): {str(text).strip()[:200]}"


def upload(video: Path, org: str) -> str:
    """Send the file to Buffer's upload service (tus protocol); returns the asset id."""
    size = video.stat().st_size

    def b64(s: str) -> str:
        return base64.b64encode(s.encode()).decode()

    tus = {"Tus-Resumable": "1.0.0"}
    octets = {**tus, "Content-Type": "application/offset+octet-stream"}
    start = {"Upload-Length": str(size),
             "Upload-Metadata": f"filename {b64('video' + video.suffix.lower())},organizationId {b64(org)}"}
    log(f"sending {size / 1e6:.1f} MB to Buffer")
    if size <= SINGLE_MAX:
        status, headers, raw = call("POST", f"{upload_url()}/uploads", body=video.read_bytes(),
                                    headers={**octets, **start}, timeout=900)
        if status not in (200, 201):
            raise TikTokError(upload_problem(status, headers, raw))
    else:
        status, headers, raw = call("POST", f"{upload_url()}/uploads", headers={**tus, **start})
        if status != 201 or not headers.get("location"):
            raise TikTokError(upload_problem(status, headers, raw))
        target = urllib.parse.urljoin(f"{upload_url()}/uploads", headers["location"])
        if urllib.parse.urlparse(target)[:2] != urllib.parse.urlparse(upload_url())[:2]:
            raise TikTokError("Buffer named an upload address on another server; stopped, so the key is not sent there.")
        offset = failures = 0
        with video.open("rb") as f:
            while offset < size:
                f.seek(offset)
                part = f.read(CHUNK)
                try:
                    status, headers, raw = call("PATCH", target, body=part, timeout=900,
                                                headers={**octets, "Upload-Offset": str(offset)})
                except NoConnection:
                    status = 0
                if status in (200, 204):
                    offset += len(part)
                    failures = 0
                    log(f"{offset / 1e6:.0f} of {size / 1e6:.0f} MB sent")
                    continue
                failures += 1
                if failures > 3 or (status and status < 500 and status != 409):
                    raise TikTokError(upload_problem(status, headers, raw) if status
                                      else "The connection to Buffer broke off during the upload.")
                time.sleep(3 * failures * wait_factor())
                try:  # how much arrived? go on from there
                    st, h, _ = call("HEAD", target, headers=tus)
                    if st in (200, 204):
                        offset = int(h.get("upload-offset", offset))
                        if offset >= size:
                            raise TikTokError("The upload finished, but Buffer's answer got lost. Please start it again.")
                except NoConnection:
                    pass
    asset = as_json(raw)
    if not asset.get("id") or asset.get("status") not in (None, "ready"):
        raise TikTokError(f"Buffer did not store the video (status {asset.get('status') or 'unknown'}).")
    return str(asset["id"])


# ---------------------------------------------------------------- post
def wait_factor() -> float:
    return float(os.environ.get("TIKTOK_WAIT_FACTOR", "1"))  # tests set 0


def utc(text: str) -> datetime:
    try:
        when = datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
    except ValueError:
        raise TikTokError(f"Publish time not understood: {text}") from None
    return when.astimezone(timezone.utc)


def post(video: Path, caption: str, mode: str = "post", publish_at: str | None = None, account: str = "") -> dict:
    if not video.is_file():
        raise TikTokError(f"Video not found: {video}")
    if video.suffix.lower() not in TYPES:
        raise TikTokError(f"TikTok takes MP4, MOV or WebM, not {video.suffix}.")
    size = video.stat().st_size
    if not 0 < size <= MAX_BYTES:
        raise TikTokError(f"The video has {size / 1e9:.2f} GB; Buffer takes at most 1 GB.")
    units = len(caption.encode("utf-16-le")) // 2
    if units > CAPTION_MAX:
        raise TikTokError(f"The TikTok caption has {units} characters; TikTok allows {CAPTION_MAX}.")
    when = utc(publish_at) if publish_at else None

    ch = pick_channel(tiktok_channels(), account)
    asset = upload(video, ch["org"])

    if when and (when - datetime.now(timezone.utc)).total_seconds() < 60:
        when = None  # the time passed while the video was uploading: post now
    entry = {"channelId": ch["id"], "text": caption, "schedulingType": "automatic",
             "assets": [{"video": {"id": asset}}]}
    if when:
        entry.update(mode="customScheduled", dueAt=when.strftime("%Y-%m-%dT%H:%M:%S.000Z"))
    else:
        entry["mode"] = "addToQueue" if mode == "draft" else "shareNow"
    if mode == "draft":
        entry["saveToDraft"] = True
    try:
        answer = graphql(CREATE, {"input": entry}).get("createPost") or {}
    except NoConnection:
        raise TikTokError("The connection broke off while Buffer was creating the post. It may exist: check "
                          "publish.buffer.com before you send it again.") from None
    if not (answer.get("post") or {}).get("id"):
        raise TikTokError(f"Buffer did not create the post: {answer.get('message') or answer.get('__typename') or 'no reason given'}")
    post_id = answer["post"]["id"]
    out = {"ok": True, "post_id": post_id, "account": label(ch), "url": None}
    log(f"Buffer created post {post_id}")

    if mode == "draft":
        return {**out, "status": "draft", "message": f"Draft for {label(ch)} saved in Buffer; publish it at publish.buffer.com."}
    if when:
        local = when.astimezone().strftime("%d.%m.%Y %H:%M")
        paused = " ⚠️ The queue of this channel is paused in Buffer; resume it, or nothing is posted." if ch.get("isQueuePaused") else ""
        return {**out, "status": "scheduled", "message": f"Scheduled for {label(ch)}: {local}.{paused}"}

    for seconds in STATUS_WAITS:
        time.sleep(seconds * wait_factor())
        try:
            state = graphql(POST, {"id": post_id}).get("post") or {}
        except TikTokError as e:  # the post exists; only looking at it failed
            log(str(e))
            break
        if state.get("status") == "sent":
            return {**out, "status": "sent", "url": state.get("externalLink"), "message": f"Posted on {label(ch)}."}
        if state.get("status") == "error":
            why = (state.get("error") or {}).get("message") or "no reason given"
            raise TikTokError(f"TikTok did not take the post: {why} (it is still in Buffer, where you can try again)")
    return {**out, "status": "sending", "message": f"Handed to Buffer for {label(ch)}; it should be on TikTok in a few minutes. "
                                                  "Buffer shows it if something goes wrong."}


def status() -> None:
    channels = tiktok_channels()
    print("Buffer API key: works")
    for c in channels:
        notes = [n for k, n in (("isDisconnected", "NOT CONNECTED, reconnect it at buffer.com"), ("isLocked", "locked"),
                                ("isQueuePaused", "queue paused")) if c.get(k)]
        print(f"TikTok account: {label(c)}{' (' + ', '.join(notes) + ')' if notes else ''}")
    if not channels:
        print("TikTok account: none connected in Buffer yet")
    if len(channels) > 1:
        print('Several accounts: name one as "tiktok_account" in each channels/<id>.json.')
    print("Whether the key may upload (assets:write) shows at the first post; try it with --draft.")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream:
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="key valid? which TikTok accounts are connected?")
    p = sub.add_parser("post", help="post one video")
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--video", help="path of the video")
    src.add_argument("--job-hex", help="job as UTF-8 hex JSON (what the workflow passes)")
    p.add_argument("--caption", default="")
    p.add_argument("--draft", action="store_true", help="only save a draft in Buffer")
    p.add_argument("--at", help="publish time, ISO 8601 (e.g. 2026-11-18T18:00:00Z)")
    p.add_argument("--account", default="", help="TikTok account, if Buffer has several")
    args = ap.parse_args()
    load_env()

    if args.cmd == "status":
        try:
            status()
        except TikTokError as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    try:
        if args.job_hex:
            job = json.loads(bytes.fromhex(args.job_hex).decode("utf-8"))
        else:
            job = {"video": args.video, "caption": args.caption, "mode": "draft" if args.draft else "post",
                   "publish_at": args.at, "account": args.account}
        caption = (Path(job["caption_file"]).read_text(encoding="utf-8") if job.get("caption_file")
                   else str(job.get("caption") or ""))
        if job.get("mode") not in ("post", "draft"):
            raise TikTokError(f"Unknown mode: {job.get('mode')}")
        result = post(Path(job["video"]), caption.strip(), job["mode"], job.get("publish_at"), str(job.get("account") or ""))
    except TikTokError as e:
        result = {"ok": False, "error": str(e)}
    except Exception as e:  # unexpected: report it in the reply instead of a bare stack trace
        result = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
