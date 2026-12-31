<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/banner-dark.svg">
    <img src="docs/banner-light.svg" width="100%" alt="n8n-yt-publish: folder from Telegram, the app or Drive, transcribe, write text, upload, publish on YouTube and TikTok">
  </picture>
</p>

<p align="center">
  <img alt="n8n 2.47" src="https://img.shields.io/badge/n8n-2.47-EA4B71?logo=n8n&logoColor=white">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white">
  <img alt="Local LLM with Ollama" src="https://img.shields.io/badge/LLM-Ollama%20(local)-1F2328?logo=ollama&logoColor=white">
  <img alt="YouTube Data API v3" src="https://img.shields.io/badge/YouTube%20Data%20API-v3-FF0000?logo=youtube&logoColor=white">
  <img alt="TikTok through Buffer" src="https://img.shields.io/badge/TikTok-through%20Buffer-000000?logo=tiktok&logoColor=white">
  <img alt="Telegram bot" src="https://img.shields.io/badge/Telegram-bot-26A5E4?logo=telegram&logoColor=white">
  <img alt="Windows" src="https://img.shields.io/badge/platform-Windows-0078D4">
</p>

<p align="center">
  <b>Send a folder path to a Telegram bot, and the video in it ends up on YouTube with a title, description, tags and thumbnail, and on TikTok if you want.</b><br>
  Or fill a Google Drive folder, and one Short a day goes out on both by itself.<br>
  n8n runs the workflow; transcription and the LLM run on your own machine, and n8n itself only runs while a job runs.
</p>

<p align="center">
  <a href="#features">Features</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#usage">Usage</a> ·
  <a href="#tiktok-through-buffer">TikTok</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="docs/how-it-works.md">Full documentation</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/desktop-app-dark.png">
    <img src="docs/desktop-app-light.png" width="100%" alt="The desktop app after 'Write missing text with AI': folder check on the left, the AI draft in the text fields, the workflow steps with their timings on the right">
  </picture>
  <br>
  <sub>The desktop app after <b>Write missing text with AI</b> on a 24-second Short of a made-up demo channel. The title came from the folder's <code>meta.txt</code>; the local LLM wrote the description and 12 tags from the transcript; <code>Related: none</code> turned the linked video off. 115 s, nothing uploaded.</sub>
</p>

## Features

- **Four ways in**: send a folder path to a Telegram bot, use the desktop app, fill a queue folder that publishes on fixed days, or drop a file into `inbox/<channel>/` and approve the result on Telegram.
- **Your text first, AI for the gaps**: title, description and tags from a `meta.txt` in the folder are used as written. Only what is missing is written by a local LLM ([Ollama](https://ollama.com), `gemma4` by default), from a transcript by [faster-whisper](https://github.com/SYSTRAN/faster-whisper). The audio, the transcript and the prompts stay on your machine; only the finished video and its texts go to YouTube and, if you ask for TikTok, to Buffer.
- **Checked output**: the LLM answers in JSON against a schema; code then enforces YouTube's limits (title 100 characters, description 5000 bytes, tags 500 characters), the channel's footer, hashtags and fixed tags.
- **Private first**: every video is uploaded private, gets its thumbnail, and only then turns public, unlisted or scheduled, so it never shows without its thumbnail.
- **Scheduling in plain words**: `18.11. 18:00`, `morgen 18 Uhr`, `Freitag 9:30`, `mañana a las 18:00`.
- **[TikTok too](#tiktok-through-buffer), if you ask**: the same video with its own caption, at once, at the same publish date or as a draft, through [Buffer](https://buffer.com)'s free plan. No Zapier, no Google Sheet, no public video link.
- **[On fixed days](#from-a-queue-folder-automatic)**: videos in a Google Drive folder get the next free slot, e.g. one Short a day on YouTube and TikTok and a long video on Wednesdays and Sundays.
- **Shorts link back**: the channel's newest long video is linked at the top of every Short's description.
- **Stop from your phone**: `/stop` ends a run and any n8n left running.
- **No server left running**: n8n starts for the job and exits; no tunnel and nothing reachable from the internet for the Telegram and desktop routes.
- **Audit trail**: one line per run in `logs/runs.csv`. Failures are reported in Telegram or in the app, never silently.

## How it works

```mermaid
flowchart TD
  A[Folder path sent<br/>to the Telegram bot] --> I
  B[Desktop app] --> I
  C[Video dropped into<br/>inbox/channel] --> T
  D[Queue folder, e.g. Google Drive<br/>queue_run.py: next free slot] --> I
  I[Check the folder<br/>intake.py: video, meta.txt, thumbnails] --> Q{Title, description<br/>and tags all given?}
  Q -- no --> T[Transcribe with faster-whisper<br/>local LLM writes what is missing]
  Q -- yes --> R
  T --> R[Channel rules<br/>limits, footer, tags, linked video]
  R --> U[Upload to YouTube as private<br/>then set the thumbnail]
  U --> V[Make it visible: as asked,<br/>at the scheduled time,<br/>or after approval on Telegram]
  V --> TK[TikTok through Buffer,<br/>only if asked for]
  TK --> G[(logs/runs.csv)]
```

The last part of the Telegram workflow in the n8n editor:

<p align="center">
  <a href="docs/n8n-upload-light.png"><picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/n8n-upload-dark.png">
    <img src="docs/n8n-upload-light.png" width="100%" alt="The upload section in the n8n editor: Final metadata, Upload to YouTube (private), Set thumbnail A, Set visibility, Post to TikTok (Buffer), Build reply, Send result">
  </picture></a>
  <br>
  <sub>Uploaded as private, thumbnail, visibility, then TikTok, the reply and the log. The red marks are nodes waiting for your own credentials. Click to enlarge.</sub>
</p>

n8n is the orchestrator: every step is a node you can open in the n8n editor. Python does only what n8n has no node for: reading the folder (`intake.py`), speech-to-text (`transcribe.py`), rendering a thumbnail when none is supplied (`thumbnail.py`), posting to TikTok through Buffer (`tiktok.py`) and giving queued videos their dates (`queue_run.py`). Each script prints one JSON object back to n8n.

Every step, the design choices and the test log are in **[docs/how-it-works.md](docs/how-it-works.md)**.

## Quick start

You need Windows 10 or 11 for the shortcuts and the desktop app (the workflows themselves run wherever n8n runs), plus:

| Tool | For | Install |
|---|---|---|
| Node.js 24+ and n8n 2.47 | the workflows | `npm install -g n8n` |
| Python 3.10+ | folder check, transcription, thumbnails | `pip install faster-whisper pillow` |
| ffmpeg | video frames and duration | `winget install Gyan.FFmpeg` |
| Ollama and a chat model | title, description, tags | `ollama pull gemma4` |
| Google Cloud project | upload through the YouTube Data API v3 | OAuth client, see [setup](docs/setup.md#youtube-upload-thumbnail-publish) |
| Buffer account (optional) | posting on TikTok too | free plan and API key, see [setup](docs/setup.md#6-tiktok-through-buffer-optional) |
| Telegram bot | the message route, alerts, approval | @BotFather, see [setup](docs/setup.md#telegram-preview-approval-alerts) |

```powershell
git clone https://github.com/sguhring/n8n-yt-publish.git
cd n8n-yt-publish
copy .env.example .env          # then fill in TELEGRAM_CHAT_ID, TELEGRAM_BOT_TOKEN, DEFAULT_CHANNEL
n8n import:credentials --input=setup/credential-stubs.json
n8n import:workflow --separate --input=workflows
.\setup\create-shortcut.ps1     # puts "YouTube upload (Telegram)" and "YouTube upload (Desktop)" on the desktop
```

Then open n8n once (`.\start-n8n.ps1`, <http://localhost:5678>) and fill in the Telegram and YouTube credentials. [docs/setup.md](docs/setup.md) walks through each one, including what Google enforces on new API projects.

## Usage

### From Telegram

1. In Explorer, select the folder, press **Ctrl+Shift+C** and paste the path into the chat with your bot. Words after the path change one upload:

   ```text
   "C:\Videos\short 12"                     private, the default
   "C:\Videos\short 12" public              or unlisted
   "C:\Videos\short 12" morgen 18 Uhr       private until then, then public
   "C:\Videos\short 12" no link             no linked video at the top
   "C:\Videos\short 12" public tiktok       on TikTok too (also with a date)
   "C:\Videos\short 12" tiktok draft        TikTok only as a draft in Buffer
   ```

2. Double-click **YouTube upload (Telegram)**. For each path the bot says what it found, then sends the result with a YouTube Studio link. Paths wait in Telegram for 24 hours, so you can send them from your phone and run the shortcut later.
3. Send `/stop` to end a run, any n8n still running on the PC, and the paths still waiting. This works while the shortcut's window is open.

### From the desktop app

Double-click **YouTube upload (Desktop)**. Choose the folder and press **Check**, then either type the texts yourself or press **Write missing text with AI** (a draft, nothing is uploaded). **Upload** runs the whole workflow, and the steps light up with their timings as n8n runs them.

### From a queue folder (automatic)

Put videos into `shorts/` and `long/` of one folder, for example in Google Drive. A scheduled task gives each one the next free time: by default one Short a day on YouTube and TikTok, and a long video on Wednesdays and Sundays on YouTube. Setup: [docs/setup.md, section 7](docs/setup.md#7-queue-folder-publish-on-fixed-days-optional).

Everything in `shorts/` and `long/` goes public on its date without another question. The bot reports each video and warns you about a day ahead when a slot is empty.

### TikTok through Buffer

n8n has no TikTok node, and TikTok opens its own posting API only to reviewed apps. [Buffer](https://buffer.com) is one, and its free plan includes an API key, so the video goes from your PC straight to Buffer, and Buffer posts it on TikTok.

<p align="center">
  <a href="docs/n8n-tiktok-light.png"><picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/n8n-tiktok-dark.png">
    <img src="docs/n8n-tiktok-light.png" width="100%" alt="The TikTok step in the n8n editor: Make it visible, Set visibility, TikTok too, Post to TikTok (Buffer), Parse TikTok, Build reply">
  </picture></a>
  <br>
  <sub>The TikTok step in n8n. It runs after YouTube, so a problem here never affects the YouTube upload.</sub>
</p>

Set it up once:

1. Create a Buffer account and connect your TikTok account there as a channel.
2. Create an API key at <https://publish.buffer.com/settings/api> with read and write access to account, posts and assets.
3. Put it into `.env` as `BUFFER_API_KEY=`.
4. Run `python scripts/tiktok.py status`. It names the connected TikTok account and posts nothing.

Then say what you want per video:

| You write | YouTube | TikTok |
|---|---|---|
| `tiktok` | private, unless you changed the default | posted right away, **public** |
| `public tiktok` | public | posted right away |
| `morgen 18 Uhr tiktok` | public at that time | posted at the same time |
| `tiktok draft` | private, unless you changed the default | only a draft in Buffer |

The same works with `TikTok: yes`, `draft` or `no` in `meta.txt` and with the TikTok field in the app. `TikTok caption:` sets the text; without it, TikTok gets the title and up to five hashtags. If TikTok fails, the YouTube upload is not affected, and the reply says what went wrong.

Start with `tiktok draft` and look at the result in Buffer. More on several accounts and limits: [docs/setup.md, section 6](docs/setup.md#6-tiktok-through-buffer-optional).

### The folder

```text
short 12/
├── video.mp4      the one video in the folder
├── meta.txt       optional, see below
├── thumb_a.jpg    optional: thumbnail A, set through the API
└── thumb_b.jpg    optional: thumbnail B, for A/B tests in YouTube Studio (long videos)
```

```text
Title: Soft-boiled eggs in 6½ minutes
Tags: eggs, breakfast, kitchen tips
Privacy: public
Publish: 18.11.2026 18:00
Related: https://youtu.be/VIDEO_ID
Prompt: Title as a question, mention the cooking time
TikTok: yes
TikTok caption: 6½ minutes, not 7 🥚 #eggs #kitchentips
Description:
Everything from here on is the description,
over as many lines as you like.
```

Every line is optional, and German and Spanish keys work too (`Titel`, `Beschreibung`, `Título`, `Descripción`, …). A file without keys is read as the description.

**Several videos in one folder** (Telegram): each video is uploaded on its own, in file-name order, and the words after the path apply to all of them. Each video gets only the files named after it:

```text
la hora/
├── hora-short1.mp4  hora-short1.txt  hora-short1-cover.jpg
├── hora-short2.mp4  hora-short2.txt  hora-short2-cover.jpg
└── hora-short3.mp4  hora-short3.txt  hora-short3-cover.jpg
```

Put a different `Publish:` line in each text file to spread them over several days. A video without its own text file gets all its text from the LLM. In the desktop app, choose the video file itself.

Ollama is started automatically before a run if it isn't running (`OLLAMA_AUTOSTART=false` in `.env` turns that off).

### Folder drop with approval

Start n8n with `.\start-n8n.ps1 -Tunnel`, activate the workflow "YouTube publish (approve before release)", and drop `clip.mp4` into `inbox/<channel>/`, optionally with `clip.jpg` and `clip.txt`. The workflow transcribes it, writes all the texts, uploads it privately and asks on Telegram: **Publish** or **Keep private**. This route keeps an n8n server and a tunnel running while you use it. See [how it works](docs/how-it-works.md#folder-drop-with-approval-workflowsyt-publishjson).

## Configuration

| You want… | Do this |
|---|---|
| the video public or unlisted at once | `public` or `unlisted` after the path, `Privacy:` in `meta.txt`, or the switch in the app |
| it to go public later | a date and time after the path, `Publish:` in `meta.txt`, or **publish at** in the app (at least 15 minutes ahead, PC clock) |
| another linked video, or none | a YouTube link after the path or in `Related:`; `no link` for none |
| it on TikTok too | `tiktok` or `tiktok draft` after the path, `TikTok: yes` in `meta.txt`, the TikTok field in the app, or `DEFAULT_TIKTOK=shorts` in `.env` |
| TikTok to get its own text | `TikTok caption:` in `meta.txt` |
| one Short a day, long videos on fixed days | `QUEUE_DIR`, `QUEUE_SHORTS=daily 20:00` and `QUEUE_LONG=wed,sun 17:00` in `.env`, then `.\setup\install-queue-task.ps1` |
| to steer the AI for one video | `Prompt:` in `meta.txt`, the app's **Prompt for the LLM** field, or `clip.txt` next to the video in `inbox/` |
| another default visibility | `DEFAULT_PRIVACY=private`, `unlisted` or `public` in `.env` |
| no linked video by default | `DEFAULT_RELATED=none` |
| another LLM | `OLLAMA_MODEL=` any model from `ollama list` (restart n8n if a server is running) |
| a faster or more exact transcript | `WHISPER_MODEL=tiny`, `base`, `small` (default) or `medium` |
| a second channel | copy `channels/example.json` to `channels/<id>.json` and edit language, tags, footer and style |
| only folders below one path accepted | `INTAKE_ROOT=C:/Users/you/Videos` |
| no 10-minute `/stop` window after a run | `STOP_LISTEN_MINUTES=0` |

All settings with comments: [.env.example](.env.example).

## Project structure

```text
app/              desktop app: server.py (local only, token-protected) + index.html
channels/         one JSON per YouTube channel; example.json is a made-up demo, your own stay local
docs/             setup.md, how-it-works.md, power-automate-mapping.md, images
scripts/          intake.py (folder check, visibility, dates, linked video), transcribe.py,
                  queue_run.py (queue folder: one Short a day, long videos on fixed days),
                  thumbnail.py, telegram_check.py (reads the bot, runs n8n once per path, /stop),
                  tiktok.py (posts to TikTok through Buffer),
                  comment_run.py (writes the comment to pin once a queue video is public)
setup/            credential-stubs.json (names and ids only, no secrets), shortcut and task scripts
workflows/        the seven n8n workflows: Telegram, desktop upload and draft, folder drop, comment, error handler, ping
start-n8n.ps1     starts n8n with the right settings (-Tunnel for the approval buttons)
upload-from-telegram.cmd   what the Telegram shortcut runs
queue-now.cmd     fills the free slots from the queue folder at once
```

`.env`, `credentials/`, your channel files, `inbox/` media, `work/` and `logs/` stay on your machine; `.gitignore` keeps them out of the repo.

## Known limits

- **Private until audited**: YouTube locks uploads from API projects that have not passed its API compliance audit to private. The workflow says so and links to Studio, where you publish by hand.
- **Thumbnails** need a verified channel.
- **Shorts "Related video"** has no API: the link goes into the description, and the reply names the video to pick in Studio.
- **Pinned comments**: the API can write a comment but not pin it. The bot sends the link, you pin it by hand.
- **TikTok** goes through Buffer, because TikTok's own API is only open to reviewed apps, not to personal tools. Videos up to 10 minutes and 1 GB; on the free plan, Buffer holds 10 scheduled posts per channel. A TikTok post is public as soon as it is sent. The folder-drop workflow does not post to TikTok.
- **Quota**: the default YouTube API quota allows only a handful of uploads per day.
- **`/stop` needs the shortcut's window**: nothing listens to the bot while it is closed. A `/stop` sent then acts on the next double-click.

## Built with

[n8n](https://n8n.io) · [faster-whisper](https://github.com/SYSTRAN/faster-whisper) · [Ollama](https://ollama.com) with Gemma · [Pillow](https://python-pillow.org) · [FFmpeg](https://ffmpeg.org) · [YouTube Data API v3](https://developers.google.com/youtube/v3) · [Buffer API](https://developers.buffer.com) · [Telegram Bot API](https://core.telegram.org/bots/api)

The same intake → AI → act → approve → log pattern maps onto Microsoft Power Automate: [docs/power-automate-mapping.md](docs/power-automate-mapping.md).

## License

No license chosen yet, so all rights are reserved. Please ask before reusing the code.
