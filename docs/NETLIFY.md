# Deploying EduDataHub with Netlify

Architecture: `Users → Netlify (public domain) → Railway → Django (Gunicorn) → PostgreSQL`

## Why Netlify doesn't run Django itself

EduDataHub is a Django (Python/WSGI) application. Netlify serves static sites
and runs serverless code written in JavaScript/TypeScript or Go. It cannot run
a long-lived Python process such as Gunicorn. The Django app keeps running on
Railway, exactly as described in [DEPLOYMENT.md](DEPLOYMENT.md). Netlify sits
in front of it and serves the public domain.

Every request reaches the `django-proxy` edge function
(`netlify/edge-functions/django-proxy.ts`), which forwards it to the Django
origin and passes the visitor's host, protocol and IP in `X-Forwarded-*`
headers. Django already honours these headers (`USE_X_FORWARDED_HOST`,
`SECURE_PROXY_SSL_HEADER`, `CloudflareRealIPMiddleware`), so login,
sessions, CSRF, redirects, uploads and static/media files all work on the
Netlify domain without any code changes.

## Setup

1. **Deploy Django on Railway** (see DEPLOYMENT.md) and note its public URL,
   e.g. `https://edudatahub-production.up.railway.app`. Check
   `https://<railway-url>/healthz` returns `ok`.

2. **Netlify → Project configuration → Environment variables**, add:

   | Variable | Value |
   | --- | --- |
   | `DJANGO_ORIGIN_URL` | the Railway URL from step 1 (no trailing path) |

   Until it is set, the site returns a friendly "temporarily unavailable" page.

3. **Railway → Variables**: add every Netlify hostname that visitors will use
   to `DJANGO_ALLOWED_HOSTS` (CSRF trusted origins are derived from it), e.g.

   ```
   DJANGO_ALLOWED_HOSTS=timely-raindrop-ba2e8f.netlify.app,edudatahub.app,www.edudatahub.app
   ```

   Without this Django answers `400 Bad Request` (unknown host).

4. Optional: set `PUBLIC_SITE_URL` on Railway to the final public URL
   (used for canonical links and the sitemap).

5. Deploy the Netlify site (git push to `main`). No build step is needed.
   `netlify.toml` publishes only the `netlify/public` fallback folder.

## Notes and limits

- **Never publish the repository root.** It contains source code, media
  uploads and (locally) the SQLite database. `netlify.toml` pins
  `publish = "netlify/public"`.
- Netlify installs `requirements.txt` during the build because it detects a
  Python project. This is harmless; nothing is executed from it.
- Edge functions must start sending a response within about 40 seconds.
  Exceptionally slow requests (very large PDF/report exports, big curriculum
  uploads) can time out through Netlify even though they succeed on Railway.
  For those, keep the Railway URL available as a direct fallback.
- Request bodies are buffered before forwarding (Django needs a
  `Content-Length`), so very large uploads use more edge memory.
- WebSockets are not proxied (the app does not use them).
- Database, media volume, backups and cron jobs stay on Railway. Netlify
  stores no data for this project.
