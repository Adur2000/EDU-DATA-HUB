# Production deployment — Railway behind Cloudflare

Architecture: `Users → Cloudflare → Railway → Django (Gunicorn) → PostgreSQL`

---

## 1. Railway service configuration

| Setting | Value |
| --- | --- |
| Builder | Nixpacks (Python 3.12 via `runtime.txt`) |
| Install | `pip install -r requirements.txt` (automatic) |
| Build command | `python manage.py collectstatic --noinput` |
| Pre-deploy command | `python manage.py migrate --noinput` |
| Start command | `gunicorn srms.wsgi:application --config gunicorn.conf.py` |
| Health check path | `/healthz` |

These are declared in `railway.json`; `Procfile` carries the same `release` +
`web` commands for buildpack-style deploys. The release step also runs
`ensure_deploy_admin`, which creates the first superuser from
`DEPLOY_ADMIN_USERNAME` / `DEPLOY_ADMIN_PASSWORD` when both are set and does
nothing otherwise. A fresh database therefore has a working sign-in without an
interactive shell, and a redeploy never resets a password that has since been
changed in the app. Gunicorn binds `0.0.0.0:$PORT`,
which Railway injects.

Add the **PostgreSQL** plugin — it provides `DATABASE_URL`, which the settings
module parses with `dj_database_url` (persistent connections, health checks).
Without `DATABASE_URL` the project falls back to local SQLite (development only).

### Media volume

Uploads (`profile_pics/`, `school_logos/`, `learning_materials/`, generated
files) are stored on the local filesystem. Railway containers have an ephemeral
filesystem, so **mount a volume** (e.g. at `/data`) and set
`DJANGO_MEDIA_ROOT=/data/media`. Without a volume every deploy/restart deletes
all uploaded files. See "Media strategy" below for the object-storage path.

---

## 2. Environment variables (Railway → Variables)

Required:

| Variable | Example / note |
| --- | --- |
| `DJANGO_SECRET_KEY` | `python -c "import secrets;print(secrets.token_urlsafe(64))"` |
| `DJANGO_DEBUG` | `False` (default when unset) |
| `DJANGO_ALLOWED_HOSTS` | `edudatahub.app,www.edudatahub.app` |
| `DATABASE_URL` | provided automatically by the Railway PostgreSQL plugin |
| `DJANGO_MEDIA_ROOT` | `/data/media` (path of the mounted volume) |
| `DEPLOY_ADMIN_USERNAME` | First superuser's username (optional; created on release) |
| `DEPLOY_ADMIN_PASSWORD` | That account's password, at least 8 characters (optional) |
| `DEPLOY_ADMIN_EMAIL` | Optional email for that account |

Optional / tuning:

| Variable | Default | Purpose |
| --- | --- | --- |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | derived from `DJANGO_ALLOWED_HOSTS` | extra origins |
| `DJANGO_COOKIE_SAMESITE` | `Lax` | advanced override; preview hosts (`*.freebuff.site`, `*.style.dev`, …) get `SameSite=None; Secure` automatically — no variable required |
| `DJANGO_PREVIEW_HOSTS` | built-in preview suffixes | extra comma-separated host suffixes that should receive cross-site cookies |
| `DJANGO_SECURE_SSL_REDIRECT` | `True` in production | disable only while debugging redirects |
| `DJANGO_SECURE_HSTS_SECONDS` | `31536000` | HSTS max-age |
| `DJANGO_DB_CONN_MAX_AGE` | `600` | persistent DB connections |
| `DJANGO_DB_SSL_REQUIRE` | `False` | set `True` for external Postgres over the internet |
| `DJANGO_LOG_LEVEL` | `INFO` | root/console log level |
| `DJANGO_SQL_LOG_LEVEL` | `WARNING` | set `DEBUG` to log SQL temporarily |
| `WEB_CONCURRENCY`, `GUNICORN_THREADS` | `2`–`4`, `4` | worker sizing |
| `DJANGO_STATIC_MAX_AGE` | `2592000` | `Cache-Control` max-age for static files |
| `DJANGO_SERVE_MEDIA_FILES` | `True` | set `False` after moving media to object storage |
| `DJANGO_TRUSTED_PROXY_IPS` | – | extra CIDRs allowed to set `CF-Connecting-IP` |
| `RESEND_API_KEY`, `DEFAULT_FROM_EMAIL` | – | real email delivery (otherwise console backend) |
| `DJANGO_ADMINS` | `support@edudatahub.app` | comma-separated recipients of public-form notifications |
| `EMAIL_TIMEOUT` | `10` | seconds to wait on the mail provider before giving up |
| `BACKUP_S3_BUCKET` | – | off-site backup bucket (Cloudflare R2 / S3). Unset = local-only |
| `BACKUP_S3_PREFIX` | `db` | key prefix inside that bucket |
| `BACKUP_S3_ENDPOINT_URL` | – | R2/S3 endpoint (e.g. `https://<account>.r2.cloudflarestorage.com`) |
| `BACKUP_S3_REGION` | – | region (`auto` for R2) |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | – | credentials for the backup bucket, read by boto3 |
| `WHATSAPP_APP_SECRET` | – | Meta app secret — **enforces webhook signatures** (X-Hub-Signature-256) when set |
| `GPS_DEVICE_TOKEN` | – | shared secret for GPS trackers (**enforced** when set: `X-Device-Token` header) |

`SESSION_SECRET` is still accepted as an alias for `DJANGO_SECRET_KEY`
(backwards compatibility with the Replit deployment).

---

## 3. Cloudflare configuration

### DNS

| Type | Name | Content | Proxy |
| --- | --- | --- | --- |
| CNAME | `@` (or `edudatahub.app`) | `<service>.up.railway.app` | Proxied (orange cloud) |
| CNAME | `www` | `<service>.up.railway.app` | Proxied (orange cloud) |

Add the custom domain in Railway first; Railway issues its own origin
certificate for the domain.

### SSL/TLS

- Mode: **Full (strict)** — Railway serves a valid certificate.
  *Never use “Flexible”*: Cloudflare would speak HTTP to the origin while
  Django (with `SECURE_SSL_REDIRECT=True`) redirects to HTTPS → infinite
  redirect loop.
- Enable **Always Use HTTPS**, **Automatic HTTPS Rewrites**, and TLS 1.2 minimum.
- Enable HSTS at the edge only after verifying the site works over HTTPS
  (Django already sends `Strict-Transport-Security`; enabling it in both places
  is harmless but the edge setting must match `includeSubDomains`/`preload`).

### Cache rules

The app is authenticated and mostly dynamic. Recommended rules:

1. **Cache static assets** — `URI Path starts with "/static/"` → Cache
   eligible, Edge TTL "Respect origin" (WhiteNoise sends
   `Cache-Control: max-age=2592000, immutable` for hashed files).
2. **Cache media** — `URI Path starts with "/media/"` → Cache eligible,
   Edge TTL 1 day. Only if uploaded files are not privacy-sensitive; school
   logos are fine, student documents are not — restrict to `/media/school_logos/`
   if unsure.
3. **Bypass everything else** — default. Never cache `/admin/`, `/login/`,
   dashboards, reports or PDF exports (they are per-user).

### Security recommendations

- WAF: enable the Cloudflare Managed Ruleset.
- Rate limiting: `/login/` — 10 requests / minute / IP, and
  `/modules/transport/api/location/` if GPS devices post frequently.
- Bot Fight Mode: on (exclude any device/webhook API paths such as the M-Pesa
  callback and the GPS endpoint).
- Enable "Browser Integrity Check"; leave "Email Obfuscation" on.
- Do **not** enable Rocket Loader or "Auto Minify" for JS on dashboards with
  inline Chart.js configuration — it can break the chart scripts.
- Real client IPs: Cloudflare sends `CF-Connecting-IP`;
  `srms.middleware.CloudflareRealIPMiddleware` maps it onto `REMOTE_ADDR`
  (only when the request comes from a Cloudflare/Railway address), so audit
  logs, `SystemEvent.ip_address` and Gunicorn access logs record the visitor IP.

---

## 4. Media strategy (current: local filesystem)

Today every `FileField`/`ImageField` (`School.logo`, `User.image`,
`UserProfile.image`, `LearningMaterial.file`, transport/health/library module
uploads) writes to `MEDIA_ROOT` via `FileSystemStorage`.

Limitations on Railway:

- The container filesystem is ephemeral — files vanish on redeploy/restart
  unless a volume is mounted.
- A volume is attached to a single service instance, so horizontal scaling
  (more than one replica) breaks uploads/downloads.
- Media is served by Django (Python) instead of a CDN origin.

Migration path (no application rewrite required):

1. `pip install django-storages[s3] boto3`.
2. Create a Cloudflare R2 bucket (S3-compatible) or an S3 bucket.
3. Point `STORAGES["default"]` at `storages.backends.s3.S3Storage` and set
   `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_STORAGE_BUCKET_NAME`,
   `AWS_S3_ENDPOINT_URL` (R2), `AWS_S3_CUSTOM_DOMAIN`, `AWS_QUERYSTRING_AUTH=True`
   for private files.
4. Copy existing files: `aws s3 sync media/ s3://<bucket>/ --endpoint-url ...`.
5. Set `DJANGO_SERVE_MEDIA_FILES=False`.

No model, view or template changes are needed — Django resolves storage through
the `STORAGES` setting.

---

## 4b. Backups and the restore drill

`python manage.py backup_database` writes a consistent online copy, verifies it
with `PRAGMA integrity_check`, applies retention (30 daily + 12 weekly) and
records the attempt in `results.BackupLog`.

That file is on the container's ephemeral filesystem, so **set
`BACKUP_S3_BUCKET`** (plus the `AWS_*` credentials and endpoint): the verified
dump is then uploaded as well, and the upload is what survives a redeploy. With
a bucket configured, a failed upload exits non-zero and is recorded as a failed
`BackupLog` — the nightly cron must never look successful while the only copy
is on a disk the next deploy erases.

Rehearse the restore every week, not only during an incident:

```bash
python manage.py backup_database --drill
```

`--drill` restores the new dump into a temporary database, re-runs
`PRAGMA integrity_check` and counts users/schools/students. The live database
is never touched (`restore_database` remains the real, confirmed restore).

Do not use `python manage.py backup_database --no-upload` in production; it
exists for tests and one-off local copies.

## 4c. `/healthz`

The endpoint always answers **200** so a monitor can never restart a healthy
worker because of an optional dependency. The JSON body reports readiness:

```json
{"status": "degraded", "degraded": ["email"],
 "checks": {"database": {"ok": true, "backend": "sqlite"},
            "email": {"ok": false, "backend": "EmailBackend",
                      "delivers_mail": false, "staff_recipients": 1},
            "cache": {"ok": true, "backend": "RedisCache", "shared": true}}}
```

Alert on `status != "ok"`. `manage.py check --deploy` also warns
(`results.W010` email not delivered, `results.W011` ADMINS empty).

## 5. Deployment checklist

- [ ] `DJANGO_SECRET_KEY` set (64+ random chars) and rotated away from the old default
- [ ] `DJANGO_DEBUG` unset or `False`
- [ ] `DJANGO_ALLOWED_HOSTS` lists the real domains
- [ ] PostgreSQL plugin attached (`DATABASE_URL` present)
- [ ] Volume mounted and `DJANGO_MEDIA_ROOT` pointing at it (or object storage configured)
- [ ] `python manage.py migrate` ran (pre-deploy command)
- [ ] `python manage.py collectstatic --noinput` ran during build
- [ ] `python manage.py check --deploy` reviewed (no `results.W010`/`W011` warnings)
- [ ] `/healthz` reports `"status": "ok"`
- [ ] `BACKUP_S3_BUCKET` set and `backup_database --drill` run once
- [ ] Cloudflare SSL mode = Full (strict), proxy enabled
- [ ] Login, dashboard, a PDF export and a file upload verified over the public domain
- [ ] Superuser created (`python manage.py createsuperuser` in a Railway shell)
