# Deployment (Docker / Unraid)

## Image

The `Dockerfile` builds in two stages. The first stage builds the frontend with Node 22. The second is a Python 3.13 slim runtime with
`ffmpeg` and `tini` added. The app runs as UID 99 / GID 100 (`nobody:users`, the Unraid convention) and listens on port **8000**.

```bash
docker build -t open-p25:latest .
```

## Volumes

| Container path | Purpose | Suggested Unraid host path |
|---|---|---|
| `/data` (required) | SQLite database, settings, VAPID keys, export files, temp files | `/mnt/user/appdata/open-p25` (preferably on cache/SSD) |
| `/recordings` | Original audio. Set **Admin → Storage → Recordings directory** to `/recordings` | `/mnt/user/recordings/open-p25` |
| `/backups` | Database backup destination. Set **Admin → Storage → Backup destination** to `/backups` | `/mnt/user/backups/open-p25` |

If you do not set a recordings directory, audio is stored in `/data/recordings` (inside appdata). That is a valid choice. To use a share instead,
map it to `/recordings` and set **Admin → Storage → Recordings directory** to `/recordings`. The Storage page shows the path in use,
free space and write access. Changing the directory affects **new** recordings only: existing files are not moved and stay where the
database expects them, so keep the old location mapped until you migrate it deliberately. Backups are refused when the destination is inside
`/data`, because a backup on the same disk as the database does not protect you.

The host directories must be writable by UID 99 / GID 100:

```bash
mkdir -p /mnt/user/appdata/open-p25 /mnt/user/recordings/open-p25 /mnt/user/backups/open-p25
chown -R 99:100 /mnt/user/appdata/open-p25 /mnt/user/recordings/open-p25 /mnt/user/backups/open-p25
```

## Environment variables

These are read only at startup. Everything else is configured in the admin panel.

| Variable | Default | Meaning |
|---|---|---|
| `OPEN_P25_DATA_DIR` | `/data` | Location of the database and working files |
| `OPEN_P25_ADMIN_USERNAME` | `admin` | Username of the first admin. Used only when the database is new |
| `OPEN_P25_ADMIN_PASSWORD` | *(random)* | Password of the first admin. If unset, a random one is written to `/data/INITIAL_ADMIN_PASSWORD.txt` |
| `TZ` | `UTC` | Container timezone, used for log timestamps. Report timestamps use **Admin → Settings → Timezone** |
| `OPEN_P25_TRUSTED_PROXIES` | `127.0.0.1,::1,172.16.0.0/12` | Addresses allowed to set `X-Forwarded-For` / `X-Forwarded-Proto` (comma-separated IPs or CIDRs). The default covers loopback and Docker bridge networks, where a cloudflared or reverse-proxy container normally connects from. Add your proxy's address if it runs elsewhere (for example on a `br0` LAN IP). Use `*` only if port 8000 is reachable from nothing but your proxy |
| `OPEN_P25_PORT` | `8000` | Listen port inside the container |

## Unraid

* **Template:** copy `unraid/open-p25.xml` to `/boot/config/plugins/dockerMan/templates-user/`. Then go to **Docker → Add Container** and pick
  *open-p25*. Set the repository to the image you built or pushed to your registry.
* **Compose Manager plugin:** use `docker-compose.yml` from this repository and adjust the host paths.

## Operational notes

* **Run a single container (one replica, one worker).** SQLite and the in-process workers (transcription queue, scheduler,
  live WebSocket hub) assume a single process. Do not scale it horizontally.
* The health check calls `GET /api/health`.
* Sessions never expire on their own. An administrator can revoke one session, or all of a user's sessions, under **Admin → Users**.
* Device accounts can hold one session only. To move a device account to new hardware, choose **Release device** in **Admin → Users**.
* The container starts with `python -m app` (see `backend/app/__main__.py`). That runs uvicorn with the h11 HTTP parser, which
  SDRTrunk's uploads need (see [SDRTRUNK.md](SDRTRUNK.md)), with one worker and with proxy headers trusted only from
  `OPEN_P25_TRUSTED_PROXIES`. If you override the command, keep these settings.
* If you put a reverse proxy in front, it must pass `Host`, `X-Forwarded-For` and `X-Forwarded-Proto`, and it must allow WebSocket upgrades
  on `/api/live`. Do not publish port 8000 directly to the internet.
* The client address Open-P25 sees is used for the SDRTrunk allow-list, login throttling and the audit log. SDRTrunk on the LAN
  uploading to the published port is seen with its real LAN address. A request that arrives through a trusted proxy is seen with the
  address that proxy reports.
