# Upgrading and rolling back

## Upgrade

1. Take a backup: **Admin → Storage & Backups → Run backup now**. Make sure your recordings backup is current too.
2. Pull or build the new image (`git pull && docker compose build`, or update the image tag).
3. Restart the container. Database migrations (Alembic) run automatically at startup. Check the logs for
   `Running upgrade ...` lines and confirm `/api/health` reports the new version.
4. Read `CHANGELOG.md` for notes that need action.

## Rollback

Migrations are forward-only in normal operation. To roll back:

1. Stop the container.
2. Restore the database backup taken **before** the upgrade (see [BACKUP_RESTORE.md](BACKUP_RESTORE.md)).
3. Start the **previous** image tag.

Calls recorded between the upgrade and the rollback stay on disk as audio files but are not in the restored database. SDRTrunk does not
resend them. Keep rollback windows short, and tag images (`open-p25:0.1.0`) rather than relying on `latest`.
