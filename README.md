# Open-P25

Open-P25 is a self-hosted scanner and recall platform for P25 trunked radio traffic. You run it in your browser, and it works alongside
[SDRTrunk](https://github.com/DSheirer/sdrtrunk). SDRTrunk decodes the system. Open-P25 receives each
call and records it. It also transcribes calls, detects two-tone pages and makes all of that available:

* **Scanner** – live audio in the browser for several talkgroups at once. Calls play in order from an automatic queue, and each user's queue and selections are separate. The last 25 calls stay in the history.
* **Recall** – search past traffic with any combination of filters (time, talkgroup, category, radio, transcript text, paging and more). Sort results newest or oldest first. Continuous playback always runs oldest to newest, the way the traffic was heard, either from the oldest result or from any call you pick (“Play from here”). You can also build traffic groups with an address and case number, protect recordings from retention, and export to PDF, XLSX, audio ZIP, a combined MP3 of all the traffic in order (with chapters and a call index), or a full bundle.
* **Transcripts** – calls go to your own Whisper server (Wyoming / `wyoming-faster-whisper`, an OpenAI-compatible API, or `whisper-asr-webservice`). Only administrators can correct a transcript.
* **Two-tone paging** – an FFT detector matches configured tone pairs. It can link the voice traffic that follows to a page, limited to radio ID groups you choose. Pages can trigger browser push notifications.
* **Administration** – users, single-device accounts, profiles (talkgroup permissions), the talkgroup and radio directory, categories, storage and retention, scheduled backups, audit log, diagnostics and a dashboard.
* **PWA** – you can install it to a phone or desktop, and it supports Web Push notifications.
* **Built-in MCP server** – external AI clients can search and organize traffic through `/mcp`. Access needs a token, is limited by scopes and is audited. Open-P25 has **no** built-in chatbot or agent.

## Quick start (Docker)

```bash
git clone https://github.com/coopertoy/open-p25.git
cd open-p25
docker compose up -d --build
```

Open `http://<host>:8000`. On first start an `admin` account is created. If you did not set `OPEN_P25_ADMIN_PASSWORD`,
the random password is written to `/data/INITIAL_ADMIN_PASSWORD.txt`. Sign in, change the password, then delete that file.

Next:

1. **Admin → Integrations → SDRTrunk**: copy the upload URL and set an API key. Then configure SDRTrunk as described in [docs/SDRTRUNK.md](docs/SDRTRUNK.md).
2. **Admin → Storage & Backups**: set the recordings directory (for example `/recordings`) and a backup destination (for example `/backups`).
3. **Admin → Profiles / Users**: create profiles that grant talkgroups, then create user and device accounts.
4. Optional: **Admin → Integrations → Whisper** for transcripts, **Admin → Paging** for tone pairs, **Admin → MCP** for AI client tokens.

## Documentation

| Topic | File |
|---|---|
| Unraid / Docker deployment | [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) |
| Cloudflare Tunnel | [docs/CLOUDFLARE_TUNNEL.md](docs/CLOUDFLARE_TUNNEL.md) |
| SDRTrunk configuration | [docs/SDRTRUNK.md](docs/SDRTRUNK.md) |
| Whisper transcription (Wyoming, OpenAI-compatible, ASR webservice) | [docs/WHISPER.md](docs/WHISPER.md) |
| Backup and restore | [docs/BACKUP_RESTORE.md](docs/BACKUP_RESTORE.md) |
| PWA, notifications and platform limits | [docs/PWA_AND_PLATFORMS.md](docs/PWA_AND_PLATFORMS.md) |
| MCP server and client setup | [docs/MCP.md](docs/MCP.md) |
| Upgrading and rollback | [docs/UPGRADE.md](docs/UPGRADE.md) |
| Development | [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) |

## Architecture at a glance

* One container runs one process: FastAPI and uvicorn, with SQLite in WAL mode stored under `/data`. Audio files are stored in the recordings directory as `YYYY/MM/DD/<timestamp>_<id>.<ext>`.
* The background workers (transcription queue, retention, backups, export jobs) run inside the same process. **Run exactly one replica.**
* The browser receives live events over a WebSocket at `/api/live`. Audio is served with range-request support at `/api/audio/{id}`.
* Settings are stored in the database and managed from the admin panel. Environment variables are used only for bootstrap; see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## License

No license has been chosen yet. Until one is added, all rights are reserved by the repository owner.
