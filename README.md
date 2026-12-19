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
settings module and virtualenv detection.

### Off-site copy (the one that survives a redeploy)

The local `backups/` directory lives on the container's ephemeral filesystem.
Set `BACKUP_S3_BUCKET` (Cloudflare R2, AWS S3 or any S3-compatible store) plus
`AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` and the verified dump is uploaded
after the integrity check. A failed upload exits non-zero and is recorded as a
failed `BackupLog`, so the cron cannot look successful while the only copy is
on a disk the next deploy erases. See `docs/DEPLOYMENT.md` §4b.

### Uploaded pictures

News pictures, profile pictures and every other upload are written to the
container disk unless a bucket is set, and that disk is erased on every
redeploy. Set `MEDIA_S3_BUCKET` (Cloudflare R2, AWS S3 or any S3-compatible
store) with `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`, then run
`python manage.py upload_media` once to copy the pictures that are still on
the old disk. See `docs/DEPLOYMENT.md` §4.

### Preserve the database and uploaded pictures together

The database backup alone does not include profile pictures, school logos or
photos: those live under `media/`. `snapshot_data` writes both in one step to
`backups/` (git-ignored — never commit live school data or pictures to GitHub,
the repository is public).

```bash
python manage.py snapshot_data            # database backup + media-*.tar.gz
python manage.py snapshot_data --keep 30 --keep-media 30
```

`scripts/dev_preview.sh` runs it automatically every time the preview server
starts, and again before the server stops. Before starting Django it runs
`ensure_live_data`: if `db.sqlite3` is missing or has 0 users, it restores the
newest valid backup with users; if any uploaded file is missing from `media/`,
it restores it from the newest media archive. It never overwrites a database
that has users or an existing file.

If an account record points at a profile picture that is still missing from
`media/`, `python manage.py placeholder_photos` writes a neutral temporary
picture at that path. It never overwrites an existing file and never changes
the database field, so uploading the real photo later replaces the
placeholder normally. The preview supervisor runs it after migrations and
before `snapshot_data`.

- Database: `backups/db-YYYY-MM-DD-HHMM.sqlite3` (or `.dump` on PostgreSQL).
- Media: `backups/media-YYYY-MM-DD-HHMM.tar.gz`, paths relative to the project
  root.
- Restore the database with `restore_database --file backups/db-...`, then
  extract the pictures at the project root:
  `tar -xzf backups/media-YYYY-MM-DD-HHMM.tar.gz -C .`
- With `BACKUP_S3_BUCKET` set, both files are copied to the private bucket
  (`<prefix>/` and `<prefix>/media/`), so they also survive a lost workspace
  or server. The archive is written with owner-only permissions.

### Rehearse a restore

```bash
python manage.py backup_database --drill
```

Restores the new dump into a temporary database, re-checks integrity and counts
users/schools/students. The live database is never touched.

### Prove the backup left the server

```bash
python manage.py verify_backup
```

Lists the newest object under `BACKUP_S3_PREFIX`, reads its header back from the
bucket, compares its size with `BackupLog`, and fails when the newest copy is
older than 30 hours (`--max-age-hours`). Use `--key` to check one named dump.

### Readiness

`/healthz` reports database, cache and mailer state as JSON (always HTTP 200, so
a misconfigured mailer can never make a monitor restart a healthy worker).
`manage.py check --deploy` warns when email would only be printed to the log
(`results.W010`) or `ADMINS` is empty (`results.W011`).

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

## Tuition Room — online assessments

Students sit a paper in the portal (`/tuition/learn/assessments/`), one question
at a time: the next question unlocks only when the open one is answered, and the
server refuses any attempt to answer ahead or reopen a locked answer. The total
question count, marks, time allowed and a countdown are shown on the page.

**Sitting rules are editable at any time** by the admin *or* a tutor holding the
`assessment` section flag — from the assessment page (**Sitting rules**) or the
pencil beside the Time column on the Assessments list:

| Rule | Effect |
| --- | --- |
| Time allowed (minutes) | Countdown starts when the student presses *Start*, not at the scheduled time |
| Extra time (minutes) | Added automatically once the main duration runs out; the total is the hard stop |
| No time limit | Stores no duration at all — the paper never expires |
| Pass mark (%) | Percentage needed for **Pass**; shown on the result and in My Results |

Edits are **live**, not frozen at creation. `results.tuition_exams.reschedule_attempts()`
re-bases every unfinished sitting on the new window from that student's own
`started_at`, so an extension takes effect immediately; a sitting that only
closed because the old window was shorter is reopened. Submitted papers and
their published results are never touched.

When duration + extra has elapsed the paper is closed: answers and submissions
are refused, the attempt is recorded as expired, and no result row is created.

Marking is automatic on submission — the chosen letter for multiple choice, the
normalised text (trimmed, caseless, `_`/`^` ignored) for written answers — and
`TuitionStudentResult` publishes score, percentage and pass/fail straight away.
A tutor can still override any score from the Assessment Room.

Questions, choices and answers accept chemistry/maths notation through
`results/templatetags/formula_tags.py` (`H_2O`, `x^2`, `\frac{a}{b}`, `\sqrt{x}`,
`->`). Input is HTML-escaped before formatting and there is no CDN dependency;
the question editor has an insert toolbar.

The student **Learning Resources** page (`/tuition/learn/library/`) lists the
centre's own books, e-books and resources read-only.

## Mobile layout & load speed

- The Tuition Room shell is responsive: below 768px the sidebar becomes an
off-screen drawer with a backdrop, heroes stack, grids collapse to one column,
schedule rows drop their time chip under the title, tables scroll horizontally
inside `.table-responsive`, and modals fit the viewport. A 420px breakpoint
covers small phones (compact topbar, narrower table cells, full-width buttons).
- Chart.js is loaded only on the Data Analytics page; every other tuition page
skips the 205 KB library.
- `_perm_record_for()` memoises the teacher/staff permission row on the request's
user, removing repeated lookups from sidebar, nav and guard code on every page.
- Bootstrap, Bootstrap Icons and brand tokens are vendored locally (no
third-party origin on first paint), and `GZipMiddleware` compresses HTML.

## SQLite → PostgreSQL migration toolkit

The migration is rehearsed end-to-end against a disposable PostgreSQL
cluster (`scripts/pg_rehearsal.sh`); the live SQLite database is never
modified. Proven findings baked into the tooling:

- **Use XML fixtures, not JSON.** Django's JSON serializer truncates
  datetimes to milliseconds; XML keeps full microsecond precision.
- **Dump with plain PKs** (no `--natural-*`): user ids and every FK stay
  identical, so the post-load snapshot matches byte-for-byte.
- **Signal handlers must no-op on `raw=True`** — `loaddata` fires
  pre/post_save with `raw=True`; mutating handlers crash or duplicate data
  otherwise (10 receivers guarded).
- XML writes FileField NULLs as `''` and can trim string edges;
  `scripts/pg_postload_fixup.py` converges both from the source values.

Key scripts (all read-only on the live DB unless stated):

| Script | Purpose |
| --- | --- |
| `scripts/migration_snapshot.py` | Per-model counts + SHA-256 content fingerprints |
| `scripts/compare_snapshots.py` | Diffs two snapshots; fails on any hard mismatch |
| `scripts/pg_rehearsal.sh` | Full rehearsal: spin up throwaway PG, migrate, load, verify |
| `scripts/pg_postload_fixup.py` | Source-driven file-field/whitespace convergence |
| `scripts/equivalence_test.py` | Same requests against both DBs; compares page hashes |
| `scripts/find_orphans.py` / `find_stale_refs.py` | FK integrity pre-flight |
| `scripts/pg_compatibility_scan.py` | Values PG would reject (length/positivity) |
| `scripts/diff_model_rows.py` | Field-level diff of one model between backends |
| `scripts/sync_last_login.py` | Re-syncs auth metadata after verification logins |

Verified results: **278 models, zero data loss; all 16 probed routes render
byte-identically on both backends; 255/255 tests pass on SQLite AND on
PostgreSQL.** Production cutover (Phase 2) reuses the same pipeline with the
Railway `DATABASE_URL`.
