# Task: update Open-P25 on my Unraid server from 0.2.0 to 0.3.0

You are updating an existing, working deployment of Open-P25, a self-hosted SDRTrunk scanner and recall app, on my Unraid server. It runs version 0.2.0 now, and that version works. Work carefully and explain each step before you run it. Show me the exact output of anything that fails.

## Environment
- Unraid server IP: `192.168.1.182`
- How you reach it: the **Unraid web terminal**. Open `http://192.168.1.182` in the browser and click the terminal icon (`>_`) in the top bar. You are root there.
  - Run one command (or a short `&&` chain) at a time and read the output before the next one.
  - Never run anything that waits for input or runs forever in the foreground (for example `docker logs -f`). Use `--tail` instead.
  - The terminal can close or time out. Before a long build, start it in the background with its output going to a log file, for example `nohup docker build ... > /tmp/op25-build.log 2>&1 &`, then check the log with `tail -n 20 /tmp/op25-build.log`.
- SDRTrunk runs on the same machine: `192.168.1.182`
- Whisper (wyoming-faster-whisper) runs on the same machine: `tcp://192.168.1.182:10300`
- Open-P25 web port: find it in step 1. It is normally `8000`. Wherever this prompt says `<port>`, use that number.
- Source code: https://github.com/coopertoy/open-p25 (public, branch `main`)
- During the 0.2.0 update, the old image was tagged `open-p25:0.1.0-rollback` and the new one was built as `open-p25:0.2.0`.

## Ground rules
- **Ask me before** deleting any file or folder, overwriting an existing folder, stopping or removing any container other than `open-p25`, or changing network or router settings.
- **Never touch** `/mnt/user/appdata/open-p25` (database and settings), the recordings share, or the backups share, except to read them or make the backup copy described below.
- If an `open-p25-upload-proxy` container still exists, leave it exactly as it is. Do not stop or remove it.
- Never print passwords, API keys or the contents of `INITIAL_ADMIN_PASSWORD.txt`.
- Put each finding in one of three groups: observed on the server, confirmed from the code or docs, or not tested.

## What changed in 0.3.0 (for context)
- **Recall continuous playback now runs oldest to newest**, like radio traffic was heard, whatever the list's sort order is. "Play results continuously" starts at the oldest matching call. A new **▶▶ Play from here** button on each row (and in the call details) plays that call, then every newer call.
- New **Newest first / Oldest first** sort switch above the Recall results.
- New export type **Combined MP3**: all matching calls joined into one MP3, oldest first, with a 1-second pause after each call, a chapter per call, and a call index (`call-index.txt` / `.csv`) giving where each call starts in the MP3. The **bundle** export now includes it too, in `combined/`.
- **No database changes** in this version. Settings, users, recordings and the database format are unchanged, so rolling back to 0.2.0 needs only the old image.
- Reference: `CHANGELOG.md` in the repo.

## Steps

### 1. Inventory (read only)
- `docker ps -a --format '{{.Names}}\t{{.Image}}\t{{.Status}}\t{{.Ports}}'`
- Run `docker inspect open-p25`. Record the image, volume mounts, environment variables (names only for secrets), port mappings, network, restart policy, and the command (`.Config.Cmd`). Note whether it was created from the Unraid template (`/boot/config/plugins/dockerMan/templates-user/`), a compose file or a plain `docker run`.
- `docker image ls open-p25` to list the existing tags.
- Find the source checkout (probably `/mnt/user/appdata/open-p25-src`). Run `git -C <dir> log --oneline -1` and `git -C <dir> status`.
- `curl -s http://localhost:<port>/api/health` should show `"version":"0.2.0"`.

### 2. Back up and tag the rollback image
- If a backup destination is configured, ask me to click **Admin → Storage & Backups → Run backup now**, or tell me none is configured.
- Copy the database while the app is running (no downtime needed for this version):
  `mkdir -p /mnt/user/backups/open-p25/pre-0.3.0 && cp -a /mnt/user/appdata/open-p25/open-p25.db* /mnt/user/backups/open-p25/pre-0.3.0/`
  Show me the copied file sizes. (This copy is only a safety net. 0.3.0 does not change the database.)
- Tag the image the container is running now: `docker tag <current image ID or tag> open-p25:0.2.0-rollback`. Confirm with `docker image ls open-p25` that `0.2.0-rollback` has the same image ID as the running container.

### 3. Update the code and build
- `cd <source dir> && git fetch origin && git checkout main && git pull --ff-only`. If there are local changes, stop and show them to me. Do not discard them.
- `git log --oneline -3` should include the 0.3.0 changes ("chronological Recall playback, combined MP3 export" or a merge of them). `grep APP_VERSION backend/app/config.py` should show `0.3.0`.
- Build in the background:
  `nohup docker build -t open-p25:0.3.0 . > /tmp/op25-build.log 2>&1 &`
  Repeat `tail -n 15 /tmp/op25-build.log` until it ends with "naming to ... open-p25:0.3.0" (success) or an error. Report the last lines.
- Check the image:
  - `docker image inspect open-p25:0.3.0 --format '{{json .Config.Cmd}}'` should show `["python","-m","app"]`.
  - `docker run --rm --entrypoint ffmpeg open-p25:0.3.0 -hide_banner -encoders 2>/dev/null | grep -i mp3lame` should list `libmp3lame` (the combined MP3 needs it).

### 4. Switch the container to 0.3.0
- Point the container at the new image without changing anything else (same volumes, ports, environment variables, network, restart policy, no command override). Use the same method that created it:
  - **Unraid template**: either change the template's Repository to `open-p25:0.3.0` and Apply, or run `docker tag open-p25:0.3.0 open-p25:latest` if the template uses `open-p25:latest`, then click **Force Update** / Apply. Tell me which one you chose.
  - **compose / docker run**: recreate with `open-p25:0.3.0`.
- Wait for the container to become healthy. Check that `curl -s http://localhost:<port>/api/health` reports `"version":"0.3.0"`, and that `docker logs open-p25 --tail 60` shows no tracebacks.
- Ask me to log in and confirm my users, settings, talkgroups and older recordings are all still there.

### 5. Check that calls still arrive
- Wait for radio traffic (or ask me to key up). Confirm **Admin → Integrations → SDRTrunk → "calls stored"** goes up, and that the new call appears in Recall.

### 6. Check the new features (ask me to click; you watch and report)
- **Recall → sort switch**: "Newest first" is selected by default; "Oldest first" reverses the list.
- **Play results continuously**: with the list on Newest first, playback should start with the **oldest** result and move forward in time. The player shows a "Continuous ▸ newer" badge.
- **▶▶ Play from here** on a row: plays that call, then the next newer one.
- **Export → "Combined MP3, oldest → newest + call index"** for a small search (for example one talkgroup over one hour). When it is done, download it. The ZIP should contain `radio-traffic.mp3`, `call-index.txt`, `call-index.csv` and `README.txt`. Ask me whether the MP3 plays in order. Optionally check on the server:
  `ls -la /mnt/user/appdata/open-p25/exports/ | tail -5`
- Optionally, export a **Bundle** and confirm it has a `combined/` folder.

### 7. Rollback plan (only if step 4, 5 or 6 fails badly)
- Point the container back at `open-p25:0.2.0-rollback` the same way as in step 4. No database restore is needed for this version. Report what failed.

### 8. Leftovers from earlier updates (report only)
- Tell me whether these exist and what they are, but **do not change them**: the `open-p25-upload-proxy` container, any test proxy on port 18080, and the `open-p25:0.1.0-rollback` image. Tell me how much disk space the old image uses (`docker image ls`). I will decide whether to remove them.
- Tell me whether Whisper is connected (Admin → Integrations → Whisper transcription) and whether a backup destination is set. Do not change these settings.

## Final report
Give a table with one row per step: done, skipped or failed, with the reason. Then list:
- the image the container runs and the version `/api/health` reports
- the rollback image tag
- the results of the feature checks in step 6
- any leftovers I need to decide about

Mark every claim as observed on the server, confirmed from the code or docs, or not tested.
