# Backup and restore

## What the built-in backup contains

**Admin → Storage & Backups** writes a consistent copy of the **SQLite database**, made with SQLite's online backup API while the app keeps
running. It is saved as `open-p25-backup-YYYYMMDD-HHMMSS.db` in the configured destination. The database holds everything except audio:

accounts and password hashes, devices, profiles and talkgroup permissions, the talkgroup/radio directory and aliases, categories,
tone pairs and paging settings, traffic groups, transcripts and corrections, protection flags, MCP tokens (hashed), push subscriptions,
VAPID keys, application settings (including the Whisper and SDRTrunk API keys) and the audit log.

**Original audio is NOT included.** Back up the recordings directory separately, for example with the Unraid
*Appdata Backup* plugin, `rsync`, or your NAS's snapshot or replication. Audio files never change after they are written, so
incremental copies are cheap.

The backup destination must be outside `/data`. Treat backup files as secrets, because they contain credential hashes and API keys.
The newest *Keep* backups are kept and older ones are pruned.

## Restore procedure

A restore needs **downtime** (a few minutes) and replaces the current database entirely. Any traffic recorded after the backup
was taken remains on disk as audio files but is not in the restored database.

1. **Stop the container:** `docker stop open-p25`. SDRTrunk queues calls while Open-P25 is down and sends them afterward.
2. Keep the current database aside so you can undo the restore:
   ```bash
   cd /mnt/user/appdata/open-p25
   mkdir -p pre-restore && mv open-p25.db open-p25.db-wal open-p25.db-shm pre-restore/ 2>/dev/null
   ```
3. Copy the backup into place under the exact name `open-p25.db`:
   ```bash
   cp /mnt/user/backups/open-p25/open-p25-backup-YYYYMMDD-HHMMSS.db /mnt/user/appdata/open-p25/open-p25.db
   chown 99:100 /mnt/user/appdata/open-p25/open-p25.db
   ```
4. If you are moving to new hardware, restore the **recordings directory** to the same path the database expects
   (the path shown under **Admin → Storage → Recordings directory**, for example `/recordings`) *before* starting the container.
5. **Start the container.** Any needed database migrations run automatically on startup, so a backup from an
   older Open-P25 version is upgraded in place.
6. Sign in and run **Admin → Diagnostics**. It checks the database, storage, the backup destination, SDRTrunk and Whisper.
   Sessions that existed when the backup was taken become valid again. Revoke them (Admin → Users) if the backup is old.

### Order when everything is lost

Restore the recordings first, then the database, then start the container. If the audio cannot be recovered, the database still
restores. Calls whose audio file is missing stay searchable with their transcripts, but playback returns *not found*.

## Retention and protected recordings

The nightly retention job deletes recordings (audio and database rows) older than **Retention → Recordings (days)**. Recordings
marked **protected** in Recall, or through MCP, are never deleted by retention. Recordings that belong to a traffic group are
not protected automatically. Protect them explicitly if they must be kept.
