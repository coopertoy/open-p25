# Task: update Open-P25 on my Unraid server to version 0.2.0

You are updating an existing, working deployment of Open-P25, a self-hosted SDRTrunk scanner and recall app, on my Unraid server. Work carefully and explain each step before you run it. Show me the exact output of anything that fails.

## Environment
- Unraid server IP: `192.168.1.182`
- How you reach it: the **Unraid web terminal**. Open `http://192.168.1.182` in the browser and click the terminal icon (`>_`) in the top bar. You are root there.
  - Run one command (or a short `&&` chain) at a time and read the output before the next one.
  - Never run anything that waits for input or runs forever in the foreground (for example `docker logs -f`). Use `--tail` instead.
  - The terminal can close or time out. Before a long build, start it in the background with its output going to a log file, for example `nohup docker build ... > /tmp/op25-build.log 2>&1 &`, then check the log with `tail -n 20 /tmp/op25-build.log`.
- SDRTrunk runs on the **same machine**: `192.168.1.182`
- Whisper (wyoming-faster-whisper) runs on the same machine, port `10300`, so its address is `tcp://192.168.1.182:10300`
- Open-P25 web port: find it in step 1. It is normally `8000`. Wherever this prompt says `<port>`, use that number.
- Source code: https://github.com/coopertoy/open-p25 (public, branch `main`)

## Ground rules
- **Ask me before** deleting any file or folder, overwriting an existing folder, stopping or removing any container other than `open-p25`, or changing network or router settings.
- **Never touch** `/mnt/user/appdata/open-p25` (database and settings), the recordings share, or the backups share, except to read them or make the backup copy described below.
- **Do not remove or stop** the `open-p25-upload-proxy` container (port 18081). SDRTrunk currently sends calls through it. Keep it until step 7 proves direct uploads work and I agree to switch.
- A temporary test proxy may still be running on port 18080. Identify it and tell me what it is, but do not remove it without asking.
- A passing SDRTrunk connection test does **not** prove calls arrive. Judge success only by the "calls stored" count going up.
- Never print passwords, API keys or the contents of `INITIAL_ADMIN_PASSWORD.txt`.
- Put each finding in one of three groups: observed on the server, confirmed from the code or docs, or not tested.

## What changed in 0.2.0 (for context)
- Real SDRTrunk calls were rejected with `incomplete call data: no talkgroup`, even though the connection test passed. SDRTrunk's Java client asks to switch to HTTP/2 on each upload, and the old server setup dropped the call data when that happened. The container now starts with `python -m app`, which fixes this, so the proxy should no longer be needed.
- Whisper can now connect directly to a Wyoming service (`tcp://host:10300`).
- New talkgroups are checked for two-tone pages by default. Existing talkgroups are still switched off.
- `X-Forwarded-For` is now trusted only from `OPEN_P25_TRUSTED_PROXIES` (default `127.0.0.1,::1,172.16.0.0/12`).
- Reference docs in the repo: `CHANGELOG.md`, `docs/UPGRADE.md`, `docs/SDRTRUNK.md`, `docs/WHISPER.md`, `docs/DEPLOYMENT.md`.

## Steps

### 1. Inventory (read only)
- `docker ps -a --format '{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'`
- Find how `open-p25` was created:
  - Run `docker inspect open-p25`. Record the image, volume mounts, environment variables (names only for secrets), port mappings, network and restart policy.
  - Check whether it uses a compose file, the Unraid template (`/boot/config/plugins/dockerMan/templates-user/`), or a plain `docker run`.
  - **Check whether the container's command or entrypoint was overridden** (for example a `uvicorn ...` command). If it was, the fix will not apply until the override is removed. Tell me.
- Find the source checkout. It is probably `/mnt/user/appdata/open-p25-src`. Run `git -C <dir> log --oneline -1` and `git -C <dir> status`.
- Record the current version with `curl -s http://localhost:<port>/api/health`.
- Note which containers run on Docker bridge networks and which use their own LAN IP (`br0`), especially the cloudflared container if there is one.

### 2. Back up first
- Run a backup through the app if a backup destination is configured: **Admin → Storage & Backups → Run backup now**. I can click it if you tell me to.
- Also make a cold copy of the database. To do that, stop **only** `open-p25` briefly, then run:
  `mkdir -p /mnt/user/backups/open-p25/pre-0.2.0 && cp -a /mnt/user/appdata/open-p25/open-p25.db* /mnt/user/backups/open-p25/pre-0.2.0/`
  Show me the copied file sizes. SDRTrunk keeps calls in memory while Open-P25 is briefly down, so keep the downtime short.
- Tag the current image so we can roll back: `docker tag <current image> open-p25:0.1.0-rollback`.

### 3. Update the code and build
- `cd <source dir> && git fetch origin && git checkout main && git pull --ff-only`. If there are local changes, stop and show them to me. Do not discard them.
- Confirm that `git log --oneline -3` includes "Fix SDRTrunk uploads, add Wyoming Whisper…".
- Build in the background (it takes several minutes, and the web terminal may time out):
  `nohup docker build -t open-p25:0.2.0 -t open-p25:latest . > /tmp/op25-build.log 2>&1 &`
  Then repeat `tail -n 15 /tmp/op25-build.log` until it ends with "naming to ... open-p25" (success) or an error. Report the last lines.
- Check the image:
  - `docker run --rm --entrypoint ffmpeg open-p25:0.2.0 -version | head -1`
  - `docker run --rm --entrypoint ffprobe open-p25:0.2.0 -version | head -1`
  - `docker image inspect open-p25:0.2.0 --format '{{json .Config.Cmd}}'` should show `["python","-m","app"]`.

### 4. Recreate the container with identical settings
- Recreate `open-p25` with the **same** volumes, ports, environment variables, network and restart policy as recorded in step 1. Use the new image and **no command override**. Use the same method that created it (compose, Unraid template or `docker run`).
- If a cloudflared or reverse-proxy container reaches Open-P25 from an address outside `127.0.0.1`, `::1` and `172.16.0.0/12` (for example a `br0` LAN IP), add `OPEN_P25_TRUSTED_PROXIES=127.0.0.1,::1,172.16.0.0/12,<that IP>`.
- Wait for the container to become healthy. Then check that `curl -s http://localhost:<port>/api/health` reports `"version":"0.2.0"`, and that `docker logs open-p25 --tail 60` shows no tracebacks. Migrations run automatically on start-up.
- Ask me to log in and confirm that my users, settings, talkgroups and old recordings are all still there.

### 5. Confirm the proxy path still works
- Calls still arrive through `open-p25-upload-proxy`. Wait for radio traffic, or ask me to key up. Confirm that **Admin → Integrations → SDRTrunk → "calls stored"** goes up.

### 6. Rollback plan (only if step 4 or 5 fails)
- Stop the new container. If the database changed, restore the `pre-0.2.0` copy. Recreate the container from `open-p25:0.1.0-rollback`. Report what failed.

### 7. Test direct SDRTrunk uploads (keep the proxy)
- SDRTrunk runs on the same Unraid machine. If it runs in a Docker container, note its network mode: `host`, `bridge` or `br0`. The direct URL below uses the server's LAN address and the published port, and that works from all three. If an **Allowed source addresses** list is set under Admin → Integrations → SDRTrunk, check that the address Open-P25 records for SDRTrunk uploads (the "Last source" field) is in that list.
- Guide me in SDRTrunk to add a **second** Rdio Scanner stream named `Open-P25 direct`:
  - URL: `http://192.168.1.182:<port>/api/call-upload`
  - API key and System ID: the same as the existing stream
  - Assign it to **one** busy talkgroup alias only.
- Click Test. It should pass, but that proves only the address and API key.
- Watch for several minutes of real traffic. Check:
  - "calls stored" goes up for that talkgroup.
  - "Recent ingest problems" shows **no** "Upload rejected: no talkgroup" entries.
  - SDRTrunk's error count for the direct stream stays at 0.
  - `docker logs open-p25` shows at most one line saying "Declined an HTTP/2 cleartext (h2c) upgrade…". That line is normal.
- Duplicates are expected while both streams send the same talkgroup. Open-P25 answers `duplicate call rejected` and stores each call once. Confirm that no duplicate recordings appear in Recall.
- Report the results and **ask me** whether to switch. Only if I agree:
  - point the main stream at the direct URL
  - remove the test stream
  - watch traffic for 10 more minutes
- After that, propose stopping (not deleting) `open-p25-upload-proxy`, and wait for my approval.

### 8. Connect Whisper (Wyoming)
- Whisper runs on the same Unraid machine. Check that the Open-P25 container can reach it on the LAN address. Use the LAN address, not `localhost`: inside a container, `localhost` means the container itself. `docker exec open-p25 python -c "import socket; socket.create_connection(('192.168.1.182',10300),5); print('ok')"`.
- Guide me through **Admin → Integrations → Whisper transcription**:
  - Service API: **Wyoming protocol**
  - Address: `tcp://192.168.1.182:10300`
  - Language: `en`
  - Leave the prompt empty, because Wyoming ignores it.
  - Click **Test connection**. It should list the models.
  - Then enable "Transcribe new recordings".
- Wait for a new call, and confirm it shows a transcript in Recall and that a word from it can be found with the transcript search.
- Optionally, select a few existing recordings and ask me whether to requeue them for transcription.
- Outage check, only with my approval: stop the Whisper container for about 1 minute.
  - Confirm that calls are still recorded.
  - Confirm the Whisper queue panel shows an "Outage pause" and that attempts stay at 0.
  - Start Whisper again and confirm the queue resumes on its own.

### 9. Paging
- Under **Admin → Two-Tone Paging → Detection & association**, check the "Monitored talkgroups" count. Ask me which talkgroups should be monitored. Use "Turn on for all" only if I agree.
- Confirm that tone pairs and radio ID groups exist, or note that none are configured yet. Do not claim detection works until a real page has been detected.

### 10. Final checks
- Admin → Diagnostics → **Run checks again**. Report each row.
- Check that scanner live audio plays in a browser, on desktop and on a phone.
- If Cloudflare Tunnel is used (check for a cloudflared container in step 1, and ask me for the public hostname), check that the public `https://` address loads and live audio works.
- Confirm the backup destination and that a backup ran. Remind me that backups do not include audio files.

## Final report
Give a table with one row per step: done, skipped or failed, with the reason. Then list:
- the current container settings (image, volumes, ports, environment variable names)
- whether SDRTrunk now uploads directly or still through the proxy
- the Whisper status
- the paging status
- the rollback image tag
- any leftover containers I need to decide about

Mark every claim as observed on the server, confirmed from the code or docs, or not tested.
