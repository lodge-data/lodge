# Backups

The Backups page manages Lodge-created `pg_dump` snapshots. It does not show
Azure PostgreSQL Flexible Server's provider-managed backups. Restore is not
exposed in the UI; on a managed deployment, contact the Lodge operations team
for a restore. The operations team verifies the deployment's provider backups
and restores to an isolated database before any production cutover.
Lodge-managed Azure deployments use provider backups as the primary database
recovery path; a snapshot shown on this page is a separate logical copy.

## Creating a backup

1. Go to **Admin → Backups**.
2. Click **Create backup**.
3. Lodge runs `pg_dump` from the API runtime and writes the dump to its
   configured `LODGE_BACKUP_STORE`: local `/backups`, an S3-compatible store,
   or an Azure Blob container (streamed, with no local copy).
4. The backup appears in the list with its timestamp and file
   size.

The dump excludes the optional provider-managed PostGIS tiger-geocoder and
topology extensions, which Lodge does not use. Core PostGIS and all Lodge
application data remain included.

Backups are also created automatically by the `backup_daily`
scheduled task (see
[scheduled-tasks.md](scheduled-tasks.md)). The default cron
is `0 3 * * 0` (weekly, Sunday at 03:00 UTC). Scheduled dumps are written to
the configured snapshot store and appear
in this page alongside manually created backups.

## Downloading a backup

Click the download icon on a backup row. The browser downloads
the `.dump` file directly; S3 and Azure dumps are streamed through the
API rather than loaded into memory. With the local store, copy the downloaded
file to an off-site backup system (S3, NFS, etc.); the S3 and Azure stores are
already off-host.

## Uploading a backup

Click **Upload** to import a previously created backup file. This
stores it in the configured snapshot store but does NOT restore it — restores are
performed out-of-band by the operations team.

## Retention

Scheduled backup policies enforce their configured `retention_count`
after a successful run and delete older policy-managed backup files.
Uploaded backups and manually retained files are not purged by that
policy; delete them from this page when no longer needed.

## Why is restore not in the UI?

A UI-driven restore would need to stop the running services, wipe
the database, restore the snapshot, and bring everything back up —
all without a functioning admin panel to drive the process. The
risk of corruption from a half-completed restore through a web UI
is too high, so restores are performed out-of-band by the
operations team.

## Validating recovery objectives

The **Disaster recovery** page tracks the Lodge recovery features that are
configured on this deployment, including WAL-G readiness, restore-drill
outcomes, and optional tenant export validation. It is not evidence of Azure
Flexible Server backup freshness or a successful Azure restore. Operators
must check provider backups, object storage, and an isolated restore for each
dedicated deployment before stating a recovery objective.
