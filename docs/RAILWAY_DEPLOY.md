# Railway deploy — what is ready, what you must do

The repository is already set up for Railway. This page lists the exact steps
you do in the Railway dashboard and the values you set yourself.

Read `docs/DEPLOYMENT.md` for the full picture (Cloudflare, media bucket,
backups). This page is the short path to a working site with debug off.

## What is already done in the code

| Piece | Where | What it does |
| --- | --- | --- |
| Build + start + pre-deploy | `railway.json`, `Procfile` | `collectstatic` on build, `migrate` and `ensure_deploy_admin` before start, Gunicorn on `0.0.0.0:$PORT`, health check `/healthz` |
| Debug off | `srms/settings.py` | `DEBUG` is false unless `DJANGO_DEBUG` says otherwise. With no `DJANGO_SECRET_KEY` and debug off, the app refuses to start |
| PostgreSQL | `srms/settings.py` | Reads `DATABASE_URL` with `dj_database_url` (persistent connections, health checks). No `DATABASE_URL` means local SQLite |
| Fixed address | `srms/settings.py` | `DJANGO_ALLOWED_HOSTS` plus the Railway domain; CSRF origins are built from the hosts; `PUBLIC_SITE_URL` sets canonical links |
| First sign-in | `results/management/commands/ensure_deploy_admin.py` | Creates one superuser from three variables, once |
| HTTPS | `gunicorn.conf.py`, settings | Trusts the proxy protocol header, redirects to HTTPS, sends HSTS |

## The fixed address

Railway gives every service one address that does not change:

- the Railway domain: `https://<service>-production.up.railway.app`
- or your own domain, for example `https://edudatahub.app`

Both are fixed. They change only if you delete the domain or the service.
Set `DJANGO_ALLOWED_HOSTS` and `PUBLIC_SITE_URL` to that address, then the app
answers on it with debug off.

## Step 1 — Create the project and the database

1. Go to <https://railway.com/new>.
2. Choose **Deploy from GitHub repo** and pick `Adur2000/EDU-DATA-HUB`.
3. Open the service → **Settings → Source** → branch `main` (or the branch you
   want live).
4. In the project, select **+ New → Database → PostgreSQL**. Wait until it says
   **Active**.
5. On the Django service → **Variables → Raw Editor**, add the line
   `DATABASE_URL=${{Postgres.DATABASE_URL}}`. This connects the app to that
   database. The internal address needs no SSL, so keep
   `DJANGO_DB_SSL_REQUIRE=False`.

Note: the app falls back to SQLite when `DATABASE_URL` is missing. A site that
opens but loses data after a restart has no `DATABASE_URL`.

## Step 2 — Give the app a disk for uploads

School logos, profile pictures and documents are written to the disk.

1. Select **+ New → Volume** (or the service → **Volumes**).
2. Mount it at `/data`.
3. Keep `DJANGO_MEDIA_ROOT=/data/media` in the variables below.

Without a volume, every deploy removes the uploaded files. For files that must
also survive a lost volume, use the R2 bucket in `docs/DEPLOYMENT.md` §4.

## Step 3 — Generate the fixed address

1. Service → **Settings → Networking → Generate Domain**.
2. Copy the address, for example
   `edudatahub-production.up.railway.app`.
3. Optional: **+ Custom Domain** and add `edudatahub.app` (one CNAME at your
   DNS provider). Use it in the two variables below instead of the Railway
   address.

## Step 4 — Set the variables

Service → **Variables → Raw Editor**. Paste this block, then replace the three
`CHANGE-ME` values and the two admin values.

```
DJANGO_SECRET_KEY=CHANGE-ME-64-random-characters
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=CHANGE-ME.up.railway.app
PUBLIC_SITE_URL=https://CHANGE-ME.up.railway.app
DATABASE_URL=${{Postgres.DATABASE_URL}}
DJANGO_DB_SSL_REQUIRE=False
DJANGO_MEDIA_ROOT=/data/media
DJANGO_SERVE_MEDIA_FILES=True
DJANGO_LOG_LEVEL=INFO
WEB_CONCURRENCY=2
GUNICORN_THREADS=4
DEPLOY_ADMIN_USERNAME=CHANGE-ME
DEPLOY_ADMIN_PASSWORD=CHANGE-ME-at-least-8-characters
DEPLOY_ADMIN_EMAIL=CHANGE-ME@example.com
```

Make the secret key with this command on your computer:

```bash
python -c "import secrets;print(secrets.token_urlsafe(64))"
```

### What each variable does

| Variable | Required | Note |
| --- | --- | --- |
| `DJANGO_SECRET_KEY` | yes | 64+ random characters. Never reuse the old one, never commit it |
| `DJANGO_DEBUG` | yes | Keep `False`. Unset also means false |
| `DJANGO_ALLOWED_HOSTS` | yes | The fixed address only, no `https://`, comma-separate more than one |
| `PUBLIC_SITE_URL` | yes | Same address with `https://`. Canonical links, sitemap and payment callbacks use it |
| `DATABASE_URL` | yes | Reference to the PostgreSQL plugin |
| `DJANGO_DB_SSL_REQUIRE` | yes | `False` for the internal database, `True` only for the public proxy URL |
| `DJANGO_MEDIA_ROOT` | yes | `/data/media` when the volume is mounted at `/data` |
| `DJANGO_SERVE_MEDIA_FILES` | yes | `True` while uploads stay on the volume |
| `DEPLOY_ADMIN_USERNAME` | first deploy | Superuser name, for example `owner` |
| `DEPLOY_ADMIN_PASSWORD` | first deploy | At least 8 characters. You may remove both variables after the first deploy |
| `DEPLOY_ADMIN_EMAIL` | no | Address for that account |
| `DJANGO_LOG_LEVEL` | no | `INFO` is right for production |
| `WEB_CONCURRENCY`, `GUNICORN_THREADS` | no | Keep the small defaults until traffic says otherwise |

Add these when you are ready for real email (see step 6):

| Variable | Why |
| --- | --- |
| `RESEND_API_KEY`, `DEFAULT_FROM_EMAIL` | Real email. Without it password resets only go to the log, and `/healthz` says `"email": false` |
| `BACKUP_S3_BUCKET` + `AWS_ACCESS_KEY_ID` + `AWS_SECRET_ACCESS_KEY` | Off-site database backup |
| `MEDIA_S3_BUCKET` + `MEDIA_S3_ENDPOINT_URL` + the same AWS keys | Uploads in R2 instead of the volume |
| `PAYMENT_ENCRYPTION_KEY`, `SMS_ENCRYPTION_KEY` | Needed before you save M-Pesa or SMS keys in the app. Keep them stable |

## Step 5 — Deploy and check

1. Select **Deploy** (or push to the linked branch). Watch **Deploy Logs**.
2. The pre-deploy step must print `Applying …` lines and then
   `ensure_deploy_admin: created superuser …`. A skipped admin means
   `DEPLOY_ADMIN_USERNAME` or `DEPLOY_ADMIN_PASSWORD` is missing or too short.
3. Open `https://<your-address>/healthz`. The answer must contain
   `"database": {"ok": true` and a Postgres backend.
4. Open the site. Sign in with the deploy admin. Debug must be off: a bad page
   shows a plain error page, never a code trace.
5. Upload a school logo, restart the service (**Deployments → Restart**), then
   check the logo is still there.
6. Run `python manage.py check --deploy` in a Railway shell (Service →
   **⋮ → Shell**). Only `results.W010` (no email) and `results.W011` (no
   ADMINS) should remain, and both go away with `RESEND_API_KEY` and
   `DJANGO_ADMINS`.

## Step 6 — Real email (password resets and notifications)

The app already sends all mail through Django's mailer. It uses AnyMail's
Resend backend as soon as `RESEND_API_KEY` is set; without the key it only
prints each message to the log.

1. Sign in at <https://resend.com> and add your domain under **Domains**.
   Copy the DNS records it shows into your domain provider. Wait for
   **Verified**.
2. Open **API Keys → Create API Key**. Permission **Sending access** is enough.
   Copy the key once; it starts with `re_`.
3. In Railway → service → **Variables**, add:

   ```
   RESEND_API_KEY=re_your_key_here
   DEFAULT_FROM_EMAIL=EduData Hub <no-reply@your-verified-domain.com>
   ```

   The address in `DEFAULT_FROM_EMAIL` must use the verified domain, or Resend
   rejects the message. For a first try, `onboarding@resend.dev` works but it
   only delivers to the address that owns the Resend account.
4. Redeploy, then open **⋮ → Shell** and run:

   ```bash
   python manage.py send_test_email you@your-inbox.com
   ```

   It prints the backend, the sender and the result. On failure it prints the
   provider's own error, for example a rejected sender address. Open the inbox
   to confirm the message arrived.
5. Open `/healthz`. `email` must now say `"ok": true` with a
   `ResendBackend` backend, and `manage.py check --deploy` must no longer warn
   `results.W010`.
6. Test a real reset: open `/portal/forgot-password/`, type a user's email and
   follow the link in the message.

## Step 7 — One bucket for uploads and database backups

A redeploy erases the container disk. Pictures and the nightly database dump
must leave that disk, so both go to one bucket (Cloudflare R2, AWS S3 or any
S3-compatible store). One bucket is enough: uploads use the `media/` folder and
backups use `db/`.

1. Sign in at <https://dash.cloudflare.com> → **Storage & databases → R2
   Object Storage**. Activate R2 once if asked.
2. **Create bucket** → name it `edudatahub`, keep it private, choose the region
   nearest your users.
3. **Manage → API Tokens → Create Account API token**. Name it
   `edudatahub-app`, permission **Object Read & Write**, scope **only this
   bucket**. Copy three values now (the secret shows once): **Access Key ID**,
   **Secret Access Key**, and the S3 endpoint
   `https://<account-id>.r2.cloudflarestorage.com`.
4. Railway → service → **Variables → Raw Editor**, add:

   ```
   MEDIA_S3_BUCKET=edudatahub
   MEDIA_S3_ENDPOINT_URL=https://<account-id>.r2.cloudflarestorage.com
   MEDIA_S3_REGION=auto
   BACKUP_S3_BUCKET=edudatahub
   BACKUP_S3_ENDPOINT_URL=https://<account-id>.r2.cloudflarestorage.com
   BACKUP_S3_REGION=auto
   BACKUP_S3_PREFIX=db
   AWS_ACCESS_KEY_ID=CHANGE-ME
   AWS_SECRET_ACCESS_KEY=CHANGE-ME
   ```

   `MEDIA_S3_PREFIX` already defaults to `media`. Do not set
   `DJANGO_SERVE_MEDIA_FILES` now: with a bucket it turns itself off.
5. Redeploy. Upload a school logo or a profile picture and open it. The bucket
   now shows `media/…`. Restart the service; the picture must still show.
6. Copy the pictures that are already on the volume into the bucket, while the
   old disk still exists (Railway → **⋮ → Shell**):

   ```bash
   python manage.py upload_media --dry-run
   python manage.py upload_media
   ```

7. Now add the nightly backup job:
   - Project → **+ New → GitHub Repo**, same repository, same branch. Name the
     service `backups`.
   - Settings → **Deploy → Custom Start Command**:
     `python manage.py backup_database`
   - Settings → **Cron Schedule**: `0 2 * * *` (02:00 every day).
   - Variables: copy `DATABASE_URL` and the five `BACKUP_S3_*` / `AWS_*` rows
     from the web service. Remove `DEPLOY_ADMIN_*` here.
   - No public domain and no health check are needed for this service.

   Each run writes `db/db-YYYY-MM-DD-HHMM.dump` in the bucket and a row in
   `BackupLog`. A failed upload exits non-zero, so the run shows as failed
   instead of looking green while the only copy sits on a disk that is gone.

### Issue reply reminders

The issue tracker emails the reporter and `DJANGO_ADMINS` when a school reports
a problem. It also emails the admins once when the first reply target passes
(1 hour for critical, 4 for high, 24 for medium, 48 for low).

Add one more cron service, or an extra schedule on the same one, and run:

```bash
python manage.py issue_reminders
```

Every 10 minutes is enough. Each issue is reminded once; an issue that already
has a reply, or is closed, is skipped. Add `--dry-run` to see the list without
sending. Mail uses the same `RESEND_API_KEY` settings as password resets, so
check `send_test_email` first.

### The one restore rehearsal to run

Run this once now, and after any change to the database settings. Use the
web service shell:

```bash
python manage.py backup_database --drill
```

What a good run prints:

```
Backup created: /app/backups/db-2026-12-13-0200.dump (2,019,527 bytes, PostgreSQL)
Off-site copy: s3://edudatahub/db/db-2026-12-13-0200.dump
Restore drill OK: 12 users, 1 schools, 40 students in a temporary database.
```

The drill makes a fresh dump, uploads it, then restores that dump into a
throwaway database, counts users, schools and students, and drops it. The live
database is not touched.

### Prove the copy left the server

A restore drill proves the dump is readable. It does not prove the copy is in
the bucket. This command reads the bucket back:

```bash
python manage.py verify_backup
```

What a good run prints:

```
Bucket:   edudatahub
Key:      db/db-2026-12-13-0200.dump
Size:     2,019,527 bytes
Uploaded: 2026-12-13 02:00 UTC (1.4 hours ago)
Read back: 5 bytes, PostgreSQL custom-format archive header ok
Local log: matches the success row of 2026-12-13 02:00.
Off-site backup present: s3://edudatahub/db/db-2026-12-13-0200.dump. It is in the bucket, not only on this server.
```

It fails, with the fix in the message, when `BACKUP_S3_BUCKET` is unset, when
the bucket holds no backup, when the object cannot be read back, when its size
differs from the `BackupLog` row, or when the newest copy is older than 30
hours (`--max-age-hours`). A nightly backup that stopped shows up within a day.

Run it after the first nightly job, then when you want proof. Check
`--key db/<filename>` to inspect one named dump.

If it prints `Archive readable … full rehearsal was skipped`, the database user
cannot create a database. The archive is fine and the backup is safe; to get the
full drill, run once as the database owner:
`ALTER ROLE <user> CREATEDB;`

To restore for real, use the web service shell and type `RESTORE` when asked:

```bash
python manage.py restore_database --list
python manage.py restore_database --file backups/db-2026-12-13-0200.dump
```

It makes a safety dump first, checks the archive, then restores it over the
live data.

## PostgreSQL checklist

- [ ] PostgreSQL plugin is **Active**
- [ ] Django service has `DATABASE_URL=${{Postgres.DATABASE_URL}}`
- [ ] `DJANGO_DB_SSL_REQUIRE=False` for the internal address
- [ ] Deploy log shows `migrate` applied every migration (including
      `module_erp.0005_alter_exitrequest_staff` and `results.0110_user_gender`)
- [ ] `/healthz` reports a Postgres backend, not `sqlite`
- [ ] Data stays after **Deployments → Restart**
- [ ] `BACKUP_S3_BUCKET` set before real school data is entered

## What I checked, and what I could not check

Checked on the development copy and against a real PostgreSQL server:

- `manage.py check --deploy` with `DJANGO_DEBUG=0`, a fixed host and a
  `postgresql://` `DATABASE_URL`: no errors. The only warnings were the test
  secret being too short (use the 64-character one) and email not configured.
- All 219 migrations applied on an empty PostgreSQL database.
- The PostgreSQL backup wrote a 2 MB archive, the rehearsal restored it into a
  temporary database and counted 1 user and 1 school.
- A real restore replaced the live data with the dump, after a safety dump.
- The SQLite backup and rehearsal still work for development.

Not checked here: the bucket itself. No R2 account or keys were used, so the
upload path was tested with a fake S3 client in `results.tests_ops`. After you
set the bucket variables, the `upload_media --dry-run` count and the
`Off-site copy:` line in the drill are the real proof.
