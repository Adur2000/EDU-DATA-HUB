# EDU-DATA-HUB

[![Open in Bolt](https://bolt.new/static/open-in-bolt.svg)](https://bolt.new/~/github-kqpettwq)

Multi-tenant school management SaaS — Django backend (`srms` project, `results` app plus `modules/*` feature apps).

## Database backups (SQLite)

Backups are automated via a Django management command and stored on the local
filesystem under `backups/`. Every attempt is recorded in the
`results.BackupLog` model (filename, size, status, error message).

### Create a backup

```bash
python manage.py backup_database            # default: keep 30 daily + 12 weekly
python manage.py backup_database --keep 45  # custom daily retention
```

- Uses `sqlite3.Connection.backup()` (the online backup API), **not** a raw
  file copy, so it is safe to run while the application is live.
- Files are named `backups/db-YYYY-MM-DD-HHMM.sqlite3`.
- Retention keeps the newest 30 daily backups plus the oldest-in-week backup
  for the last 12 ISO weeks; everything older is deleted.
- Each copy is verified with `PRAGMA integrity_check` before being kept.

### Restore a backup

```bash
python manage.py restore_database --list                 # list available backups
python manage.py restore_database                        # interactive prompt
python manage.py restore_database --file backups/db-2026-09-23-0200.sqlite3 --yes
```

- Always creates a **safety backup of the current database first**
  (`db-pre-restore-*.sqlite3`), so a restore can itself be undone.
- Verifies the chosen backup's integrity before overwriting the live DB.
- The swap is atomic; restart the application afterwards so all connections
  reopen.

### Schedule the daily 2 AM backup (cron)

Use the provided script (never call the management command with a raw copy):

```cron
0 2 * * * cd /path/to/edudatahub && sh ./scripts/backup_db.sh >> backups/backup.log 2>&1
```

`scripts/backup_db.sh` invokes `backup_database --keep 30` with the correct
settings module and virtualenv detection. Off-site backup (S3/R2) is planned
after the PostgreSQL migration.

## Password self-service (students, parents & staff)

- `/portal/forgot-password/` — enter an email **or** username; a reset link is
  sent via the configured email backend (console backend in development).
- `/portal/reset-password/<uidb64>/<token>/` — set a new password.
  Tokens expire after **1 hour** (`PASSWORD_RESET_TIMEOUT`).
- Built on Django's stock `PasswordResetView` machinery (no custom token
  logic). Requests are rate-limited to **3 per hour per IP**, every request is
  written to `results.PasswordResetLog`, and responses never reveal whether an
  account exists. Emails carry EdudataHub branding and the support contact
  from `HelpReachoutSettings`.
- "Forgot password?" links are available on the main login page and the
  portal login page.

Live verification: `python scripts/verify_password_reset.py`
