import os
import sys
from pathlib import Path

# Base directory
BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {'1', 'true', 'yes', 'on'}


def env_list(name, default=()):
    value = os.environ.get(name)
    if not value:
        return list(default)
    return [item.strip() for item in value.split(',') if item.strip()]


def env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


# SECURITY WARNING: don't run with debug turned on in production!
# Production (Railway) must leave DJANGO_DEBUG unset or set it to False.
DEBUG = env_bool('DJANGO_DEBUG', False)

# SECURITY WARNING: keep the secret key used in production secret!
# SESSION_SECRET is kept as an accepted name for backwards compatibility.
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY') or os.environ.get('SESSION_SECRET') or ''
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = 'insecure-development-key-do-not-use-in-production'
    else:
        raise RuntimeError(
            'DJANGO_SECRET_KEY environment variable must be set when DEBUG is False.'
        )

# Hosts. In production set DJANGO_ALLOWED_HOSTS to your Cloudflare domain(s),
# e.g. "edudatahub.app,www.edudatahub.app". Railway's own domain is added
# automatically so health checks and *.up.railway.app keep working.
ALLOWED_HOSTS = env_list('DJANGO_ALLOWED_HOSTS')
RAILWAY_PUBLIC_DOMAIN = os.environ.get('RAILWAY_PUBLIC_DOMAIN')
if RAILWAY_PUBLIC_DOMAIN:
    ALLOWED_HOSTS.append(RAILWAY_PUBLIC_DOMAIN)
if os.environ.get('RAILWAY_ENVIRONMENT') or os.environ.get('RAILWAY_PROJECT_ID'):
    ALLOWED_HOSTS.append('.up.railway.app')
    ALLOWED_HOSTS.append('healthcheck.railway.app')
if DEBUG:
    ALLOWED_HOSTS.append('*')  # local / preview development only
# With no host configuration at all Django rejects every request with a blank
# "Bad Request (400)" page. Keep a working loopback default instead of that
# dead end; production always supplies DJANGO_ALLOWED_HOSTS explicitly.
if not ALLOWED_HOSTS:
    ALLOWED_HOSTS = ['localhost', '127.0.0.1', '[::1]']
ALLOWED_HOSTS = list(dict.fromkeys(ALLOWED_HOSTS))

# Final production domain used for canonical URLs, Open Graph tags and the
# sitemap — always the public site, never a temporary development/preview
# host. Override with PUBLIC_SITE_URL if the domain ever changes.
PUBLIC_SITE_URL = os.environ.get(
    'PUBLIC_SITE_URL', 'https://edudatahub.app').rstrip('/')

# The app runs behind TLS-terminating proxies (Cloudflare -> Railway), so trust
# the forwarded protocol header to detect HTTPS correctly and avoid redirect
# loops caused by Django believing the request is plain HTTP.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
USE_X_FORWARDED_HOST = True
USE_X_FORWARDED_PORT = True

# ── Tuition Room subdomain support (Type B standalone tenants) ──────────
# The Tuition Room is reachable at BOTH /tuition/ (path prefix, Type A
# schools) and tuition.<domain> (subdomain, Type B centers). Sessions and
# CSRF must span the subdomain, so when a parent domain is configured the
# cookies are widened to it. DISABLED by default — enabling this changes
# cookie scope for every module, so only set it once DNS for the tuition
# subdomain is live (e.g. TUITION_COOKIE_DOMAIN=.edudatahub.com).
TUITION_COOKIE_DOMAIN = os.environ.get('TUITION_COOKIE_DOMAIN', '')
if TUITION_COOKIE_DOMAIN:
    SESSION_COOKIE_DOMAIN = TUITION_COOKIE_DOMAIN
    CSRF_COOKIE_DOMAIN = TUITION_COOKIE_DOMAIN

# CSRF trusted origins: development proxies plus every configured production
# host (scheme required by Django 4+).
CSRF_TRUSTED_ORIGINS = env_list('DJANGO_CSRF_TRUSTED_ORIGINS')
for host in ALLOWED_HOSTS:
    if host in ('*', 'healthcheck.railway.app'):
        continue
    origin = f"https://{host}" if not host.startswith('.') else f"https://*{host}"
    if origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(origin)
if DEBUG:
    CSRF_TRUSTED_ORIGINS += [
        'https://*.replit.dev',
        'https://*.repl.co',
        'https://*.replit.app',
        'https://*.daytonaproxy01.net',
        'http://*.daytonaproxy01.net',
        'https://*.e2b.app',   # Freebuff sandbox preview proxies
        'http://*.e2b.app',
        'https://*.style.dev',  # Freebuff Cloud preview proxies
        'http://localhost:5000',
        'http://127.0.0.1:5000',
    ]
CSRF_TRUSTED_ORIGINS = list(dict.fromkeys(CSRF_TRUSTED_ORIGINS))

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'django.contrib.humanize',
    'results.apps.ResultsConfig',  # your custom app
    # Feature modules (see docs/ARCHITECTURE.md)
    'modules.example.apps.ExampleConfig',
    'modules.transport.apps.TransportConfig',
    'modules.health.apps.HealthConfig',
    'modules.communication.apps.CommunicationConfig',
    'modules.boardroom.apps.BoardroomConfig',
    'modules.erp.apps.ErpConfig',
    'modules.library.apps.LibraryConfig',
    'modules.sports.apps.SportsConfig',
    'modules.edusport.apps.EdusportConfig',
    'modules.alumni.apps.AlumniConfig',
    'modules.curriculum.apps.CurriculumConfig',
    'modules.payments.apps.PaymentsConfig',
    'modules.sms.apps.SmsConfig',
    'modules.email.apps.EmailConfig',
    'modules.billing.apps.BillingConfig',
    'modules.accommodation.apps.AccommodationConfig',
    'modules.discipline.apps.DisciplineConfig',
    'modules.admissions.apps.AdmissionsConfig',
    'modules.promotion.apps.PromotionConfig',
    'modules.documentation.apps.DocumentationConfig',
    'modules.onboarding.apps.OnboardingConfig',
    'modules.funzone.apps.FunzoneConfig',
    # Issue reports: schools report a problem, Control Tower tracks it.
    'modules.issues.apps.IssuesConfig',
    # Public marketing website + Control Tower website-management module
    'website.apps.WebsiteConfig',
]

MIDDLEWARE = [
    # Re-emit the CSRF cookie with the right SameSite attribute when the app
    # runs inside a cross-site preview iframe (must precede CsrfViewMiddleware).
    'results.middleware.PreviewCookieMiddleware',
    'django.middleware.security.SecurityMiddleware',
    # Resolves the real visitor IP from Cloudflare / Railway proxy headers.
    'srms.middleware.CloudflareRealIPMiddleware',
    # Compresses HTML/CSS/JS on the fly (typically 70-80% smaller responses),
    # the single biggest perceived-speed win on slow/mobile connections.
    # It must sit *before* WhiteNoise: WhiteNoise answers static requests
    # without calling get_response, so a later GZipMiddleware never sees
    # (and never compresses) CSS/JS payloads.
    'django.middleware.gzip.GZipMiddleware',
    # Serves collected static files with far-future cache headers.
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',   # required
    'django.middleware.common.CommonMiddleware',
    # ETag / Last-Modified support: repeat visits and static assets are
    # served as 304 Not Modified instead of re-downloading full responses.
    'django.middleware.http.ConditionalGetMiddleware',
    # A proxy can make the browser's Origin (https, public host) disagree with
    # what Django sees (http, rewritten host), which rejected every form post
    # with the "session was refreshed" page. Must run before the CSRF check.
    'results.middleware.CsrfOriginToleranceMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',  # required
    # Group logins pick one campus of their own group for this request, so the
    # campus dashboards and portals work unchanged across the whole group.
    'results.middleware.GroupCampusMiddleware',
    # Per-request cache for the signed-in school's feature/plan row: the
    # sidebar, module locks, Elections and tuition checks all ask for it.
    'results.middleware.FeatureAccessCacheMiddleware',
    # Authenticated HTML must never be replayed from a cache with an old
    # CSRF token (mobile back-forward cache / CDN HTML caching).
    'results.middleware.NoStoreHTMLMiddleware',
    'results.middleware.AuditMiddleware',
    # Live presence heartbeat for Control Tower real-time tracking.
    'results.middleware.ActiveUserMiddleware',
    # First-login privacy: users flagged must_change_password are held on
    # the change-password page until they pick a new one.
    'results.password_policy.ForcePasswordChangeMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',     # required
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    # The store, finance and kitchen logins keep their own desks and never
    # open the school office pages (records, exams, library, mail).
    'results.middleware.OfficeDeskMiddleware',
    # Subscription enforcement: expired plans get redirected to Payment
    # Settings; request.school_plan is attached for module gating.
    'modules.billing.middleware.plan_limit.PlanLimitMiddleware',
    
]

ROOT_URLCONF = 'srms.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],   # add template folders here if needed
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'results.context_processors.permission_context',
                'results.context_processors.system_banners',
                'results.context_processors.whatsapp_widget',
                'results.context_processors.portal_shell',
                'results.context_processors.school_branding',
                'results.tuition_context.tuition_context',
                'results.tuition_context.tuition_library_shell',
                'results.context_processors.help_reachout_context',
                'modules.edusport.context_processors.edusport_entry',
                # Live register/pipeline counts for the two Admissions tabs
                # (student register + the Admissions Centre inside it).
                'modules.admissions.context.admissions_surface',
            ],
        },
    },
]

# Production pages reuse compiled templates instead of re-reading and
# re-parsing every include from disk on each request. Development keeps the
# live-reloading loaders so edits show up immediately, unless
# DJANGO_CACHE_TEMPLATES=1 asks for the cached loaders anyway (the preview
# server does: it restarts after template edits, and re-parsing dozens of
# includes on every page load is what made the preview feel slow).
# The default follows DEBUG (cached in production, live-reloading in local
# development). DJANGO_CACHE_TEMPLATES=1 explicitly enables the cached loaders
# even in DEBUG; the preview script sets it so pages do not re-parse templates
# on every request. Restart the preview server after a template edit when it
# is on.
if env_bool('DJANGO_CACHE_TEMPLATES', not DEBUG):
    # APP_DIRS and an explicit 'loaders' list are mutually exclusive; the
    # app-directories loader below takes over what APP_DIRS used to do.
    TEMPLATES[0].pop('APP_DIRS', None)
    TEMPLATES[0]['OPTIONS']['loaders'] = [
        ('django.template.loaders.cached.Loader', [
            'django.template.loaders.filesystem.Loader',
            'django.template.loaders.app_directories.Loader',
        ]),
    ]

WSGI_APPLICATION = 'srms.wsgi.application'

# Database. Railway injects DATABASE_URL for the PostgreSQL plugin; without it
# the project keeps using the local SQLite database used in development.
DATABASE_URL = os.environ.get('DATABASE_URL')
if DATABASE_URL:
    import dj_database_url

    DATABASES = {
        'default': dj_database_url.parse(
            DATABASE_URL,
            # Persistent connections: avoids a TCP+TLS handshake per request.
            conn_max_age=env_int('DJANGO_DB_CONN_MAX_AGE', 600),
            conn_health_checks=True,
            ssl_require=env_bool('DJANGO_DB_SSL_REQUIRE', False),
        )
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
            # WAL lets readers and the audit-log writer proceed concurrently
            # instead of every write briefly blocking all reads.
            'OPTIONS': {
                'init_command': (
                    'PRAGMA journal_mode=WAL;'
                    'PRAGMA synchronous=NORMAL;'
                    'PRAGMA busy_timeout=5000;'
                ),
                'transaction_mode': 'IMMEDIATE',
            },
        }
    }

# Tests use a persistent file database so repeated runs reuse the schema
# instead of creating an in-memory database and replaying every migration.
# The ReusableTestRunner keeps it between runs; delete the file to rebuild.
if DATABASES['default']['ENGINE'].endswith('sqlite3'):
    DATABASES['default'].setdefault('TEST', {})['NAME'] = os.environ.get(
        'DJANGO_TEST_DB_PATH', str(BASE_DIR / '.test_db.sqlite3')
    )
TEST_RUNNER = 'srms.test_runner.ReusableTestRunner'

# ------------------------------------------------------------------
# Caching. Local-memory by default (per-process, zero setup); set
# REDIS_URL on Railway to share cache across gunicorn workers.
# ------------------------------------------------------------------
REDIS_URL = os.environ.get('REDIS_URL')
CACHES = {
    'default': (
        {
            'BACKEND': 'django.core.cache.backends.redis.RedisCache',
            'LOCATION': REDIS_URL,
        }
        if REDIS_URL
        else {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
            'LOCATION': 'edudata-shared',
        }
    ),
}
CACHE_TTL = env_int('DJANGO_CACHE_TTL', 30)

# Password hashing. Argon2id first (memory-hard and ~10x faster to verify
# than PBKDF2 at Django's default iteration count, so signing in no longer
# stalls for a third of a second on the app server). The PBKDF2 and SHA1
# hashers stay listed so every existing password keeps working; Django
# upgrades each one to Argon2 on that user's next successful login.
PASSWORD_HASHERS = [
    'srms.password_hashers.Argon2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher',
    'django.contrib.auth.hashers.Argon2PasswordHasher',
    'django.contrib.auth.hashers.ScryptPasswordHasher',
]

# Password validation
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

# Internationalization
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Africa/Nairobi'
USE_I18N = True
USE_TZ = True

# Static files (WhiteNoise serves them in production)
STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
# Static filenames are fingerprinted in production, so a year-long browser
# cache is safe and removes repeat asset downloads on every page load.
WHITENOISE_MAX_AGE = env_int('DJANGO_STATIC_MAX_AGE', 60 * 60 * 24 * 365)

# Media files. A container disk is erased on every redeploy, so uploads go
# to an S3-compatible bucket whenever MEDIA_S3_BUCKET is set (Cloudflare R2,
# AWS S3, Backblaze B2, MinIO). Without a bucket the disk is used, which is
# fine for development and for a Railway volume that is really mounted.
MEDIA_URL = '/media/'
MEDIA_ROOT = Path(os.environ.get('DJANGO_MEDIA_ROOT', BASE_DIR / 'media'))

# Tests write uploads through default storage. Give each test run its own
# throw-away upload folder so a test can never add or change pictures in the
# live media/ directory or leak fixture files into the live backups.
if 'test' in sys.argv:
    import atexit
    import shutil
    import tempfile

    _test_media_root = tempfile.mkdtemp(prefix='edudata-test-media-')
    atexit.register(shutil.rmtree, _test_media_root, ignore_errors=True)
    MEDIA_ROOT = Path(_test_media_root)

from .media_storage import storage_config as _media_storage_config  # noqa: E402

MEDIA_STORAGE = _media_storage_config(os.environ)
MEDIA_STORAGE_BUCKET = (MEDIA_STORAGE or {}).get('OPTIONS', {}).get('bucket_name', '')

STORAGES = {
    'default': MEDIA_STORAGE or {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': (
            'whitenoise.storage.CompressedManifestStaticFilesStorage'
            if env_bool('DJANGO_STATIC_MANIFEST', not DEBUG and 'test' not in sys.argv)
            else 'whitenoise.storage.CompressedStaticFilesStorage'
        ),
    },
}

# Serve /media/ from Django when uploads live on the local filesystem/volume.
# With a bucket the files are fetched from the bucket instead, so this is off
# by default as soon as MEDIA_S3_BUCKET is set.
SERVE_MEDIA_FILES = env_bool('DJANGO_SERVE_MEDIA_FILES', not MEDIA_STORAGE_BUCKET)

# ── Off-site database backups ────────────────────────────────────────────
# backup_database writes the verified dump to the local filesystem first,
# which is ephemeral on Railway. When a bucket is configured (Cloudflare R2,
# AWS S3 or any S3-compatible store) the dump is also uploaded, and that copy
# is the one that survives a redeploy. Credentials come from the standard
# AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY environment variables; nothing is
# stored in the database. Unset BACKUP_S3_BUCKET keeps the previous
# local-only behaviour.
BACKUP_S3_BUCKET = os.environ.get('BACKUP_S3_BUCKET', '')
BACKUP_S3_PREFIX = os.environ.get('BACKUP_S3_PREFIX', 'db')
BACKUP_S3_ENDPOINT_URL = os.environ.get('BACKUP_S3_ENDPOINT_URL', '')
BACKUP_S3_REGION = os.environ.get('BACKUP_S3_REGION', '')

# SMS provider (Celcom Africa) credentials live in the DB, encrypted; this key
# must stay stable or stored secrets become unreadable. Shares PAYMENT_ENCRYPTION_KEY when unset.
SMS_ENCRYPTION_KEY = os.environ.get('SMS_ENCRYPTION_KEY', '')

# Payment provider credentials (M-Pesa Daraja & future providers). Secrets are
# stored encrypted at rest; this key must stay stable or stored secrets become
# unreadable. Falls back to a key derived from SECRET_KEY when unset.
PAYMENT_ENCRYPTION_KEY = os.environ.get('PAYMENT_ENCRYPTION_KEY', '')

# AI (RAG) layer for Curriculum Intelligence. When OPENAI_API_KEY is set,
# curriculum sections are embedded on upload and scheme/lesson generation is
# grounded via retrieval. Without a key the module falls back to deterministic
# keyword retrieval - everything keeps working.
OPENAI_API_KEY = os.environ.get('OPENAI_API_KEY')

# ── Inbound webhook security ─────────────────────────────────────────────────
# WhatsApp Cloud API: Meta signs every webhook POST with the Meta app secret
# (X-Hub-Signature-256 = HMAC-SHA256 of the raw body). When set, missing or
# invalid signatures are rejected; when unset the webhook keeps working
# (legacy) but logs a warning so the key gets configured.
WHATSAPP_APP_SECRET = os.environ.get('WHATSAPP_APP_SECRET', '')

# Transport GPS ingest: tracking devices authenticate with a shared token
# (X-Device-Token header, or a "token" field in the JSON body). When set,
# unauthenticated pings are rejected; when unset the endpoint keeps its
# legacy open behaviour and logs a warning — configure it before launch.
GPS_DEVICE_TOKEN = os.environ.get('GPS_DEVICE_TOKEN', '')

# GPS freshness thresholds (seconds) used by Driver Tracking Mode, the live
# map and the parent tracking page. "fresh" = confidently live, "stale" =
# delayed, anything older = not reporting. Operational settings, not claims
# about satellite connectivity.
TRACKING_FRESH_SECONDS = int(os.environ.get('TRACKING_FRESH_SECONDS', '30'))
TRACKING_STALE_SECONDS = int(os.environ.get('TRACKING_STALE_SECONDS', '180'))

# VehiclePosition is append-only history; keep this many days of pings.
# A cron/scheduler is deliberately NOT assumed — run the maintenance
# command below when the table grows:
#   python manage.py prune_vehicle_positions --days 90
VEHICLE_POSITION_RETENTION_DAYS = int(os.environ.get('VEHICLE_POSITION_RETENTION_DAYS', '90'))

# ------------------------------------------------------------------
# Live video conferencing — self-hosted La Suite Meet
# (replaces the public Jitsi service). Set LA_SUITE_MEET_URL to the
# instance base URL, e.g. https://meet.edudatahub.com. The API key/secret
# enable JWT-signed moderator tokens; without them rooms still work via
# the public meet.jit.si fallback so nothing breaks before go-live.
LA_SUITE_MEET_URL = os.environ.get('LA_SUITE_MEET_URL', '')
LA_SUITE_MEET_API_KEY = os.environ.get('LA_SUITE_MEET_API_KEY', '')
LA_SUITE_MEET_SECRET = os.environ.get('LA_SUITE_MEET_SECRET', '')

FILE_UPLOAD_MAX_MEMORY_SIZE = env_int('DJANGO_FILE_UPLOAD_MAX_MEMORY_SIZE', 5 * 1024 * 1024)
DATA_UPLOAD_MAX_MEMORY_SIZE = env_int('DJANGO_DATA_UPLOAD_MAX_MEMORY_SIZE', 10 * 1024 * 1024)
# Curriculum/textbook PDFs are uploads, not POST data, so DATA_UPLOAD_MAX_MEMORY_SIZE
# does not apply to them. This explicit ceiling lets an oversized scan fail at
# once with an explanation instead of travelling over the school's link for
# minutes and then yielding no text.
CURRICULUM_MAX_UPLOAD_MB = env_int('CURRICULUM_MAX_UPLOAD_MB', 80)
DATA_UPLOAD_MAX_NUMBER_FIELDS = env_int('DJANGO_DATA_UPLOAD_MAX_NUMBER_FIELDS', 5000)

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Redirect users after login
LOGIN_REDIRECT_URL = '/dashboard/'
# ------------------------------------------------------------------
# Email (library reminders, borrowing receipts, etc.)
# Add RESEND_API_KEY to the project's API Keys to enable real delivery.
# Without a key we fall back to the console backend (prints to the log).
# ------------------------------------------------------------------
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "EduData Hub <noreply@edudatahub.app>")
# Who receives staff notifications from the public forms (contact, demo,
# consultation, testimonial). Django defaults ADMINS to [], which silently
# disabled every one of them, so the team address is the default here and
# DJANGO_ADMINS (comma-separated) overrides it.
ADMINS = [
    ("EduData Hub team", address.strip())
    for address in os.environ.get(
        "DJANGO_ADMINS", "support@edudatahub.app"
    ).split(",")
    if address.strip()
]
# Bound the wait on the mail provider: a stalled SMTP/HTTP send must never hold
# a public submission open. The form views already treat a failure as non-fatal.
EMAIL_TIMEOUT = env_int("EMAIL_TIMEOUT", 10)
if os.environ.get("RESEND_API_KEY"):
    EMAIL_BACKEND = "anymail.backends.resend.EmailBackend"
    ANYMAIL = {"RESEND_API_KEY": os.environ["RESEND_API_KEY"]}
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"  # development fallback

# -----------------------
# Custom User Model
# -----------------------
AUTH_USER_MODEL = 'results.User'
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/dashboard/'

# Stock backend first (admin/teacher username logins), portal backend second
# (CODE:STUDENT-ID student logins, CODE:PHONE parent logins).
# SessionUserBackend loads the signed-in user with the school and profile rows
# in one query. Keep the older backend paths listed too: a cached login
# remembers which backend signed it in, and Django ignores paths that are no
# longer in this list. Removing them would sign those people out.
AUTHENTICATION_BACKENDS = [
    'results.auth_backends.SessionUserBackend',
    'django.contrib.auth.backends.ModelBackend',
    'results.portal.PortalBackend',
    # Case-insensitive username + email fallback: phone keyboards capitalise
    # the first letter, which used to reject a correct password.
    'results.auth_backends.TolerantUsernameBackend',
]

class SchoolAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        return response


# ------------------------------------------------------------------
# Security (production: Cloudflare -> Railway -> Django)
# ------------------------------------------------------------------
# Cloudflare terminates TLS at the edge and Railway terminates it again at the
# origin, so SECURE_SSL_REDIRECT is safe as long as SECURE_PROXY_SSL_HEADER
# (set above) is honoured; Cloudflare must run in "Full (strict)" SSL mode,
# otherwise a "Flexible" mode would create an infinite redirect loop.
RUNNING_TESTS = 'test' in sys.argv or bool(os.environ.get('PYTEST_CURRENT_TEST'))
SECURE_SSL_REDIRECT = env_bool(
    'DJANGO_SECURE_SSL_REDIRECT', not DEBUG and not RUNNING_TESTS
)
SECURE_REDIRECT_EXEMPT = [r'^healthz/?$']

SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = False  # templates read the token via {% csrf_token %}

# Cookie policy for embedded previews. A dev preview is served from a
# different site (for example an app origin embedding a *.freebuff.site
# iframe), and SameSite=Lax cookies are then not sent on the login POST — the
# CSRF check fails even though the form was freshly rendered.
# PreviewCookieMiddleware detects preview hosts automatically and emits those
# cookies as SameSite=None; Secure. DJANGO_COOKIE_SAMESITE=None remains an
# escape hatch for any other cross-site embedding.
COOKIE_SAMESITE = (os.environ.get('DJANGO_COOKIE_SAMESITE') or 'Lax').strip().lower()
if COOKIE_SAMESITE not in ('lax', 'strict', 'none'):
    COOKIE_SAMESITE = 'lax'
SESSION_COOKIE_SAMESITE = COOKIE_SAMESITE.capitalize()
CSRF_COOKIE_SAMESITE = COOKIE_SAMESITE.capitalize()
if COOKIE_SAMESITE == 'none':
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # Existing browsers may hold a Lax csrftoken; PreviewCookieMiddleware
    # re-emits it on every response so the embedded preview replaces it.
# Clear, recoverable page instead of Django's debug-style 403.
CSRF_FAILURE_VIEW = 'results.csrf_failure.csrf_failure'
SESSION_COOKIE_AGE = env_int('DJANGO_SESSION_COOKIE_AGE', 60 * 60 * 12)
SESSION_EXPIRE_AT_BROWSER_CLOSE = env_bool('DJANGO_SESSION_EXPIRE_AT_BROWSER_CLOSE', False)

SECURE_HSTS_SECONDS = env_int('DJANGO_SECURE_HSTS_SECONDS', 0 if DEBUG else 31536000)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool('DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS', not DEBUG)

# Portal password self-service: reset tokens are valid for 1 hour.
PASSWORD_RESET_TIMEOUT = env_int('DJANGO_PASSWORD_RESET_TIMEOUT', 60 * 60)
SECURE_HSTS_PRELOAD = env_bool('DJANGO_SECURE_HSTS_PRELOAD', not DEBUG)

SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'same-origin'
SECURE_CROSS_ORIGIN_OPENER_POLICY = 'same-origin'
X_FRAME_OPTIONS = 'DENY'

# ------------------------------------------------------------------
# Logging (structured console output; Railway captures stdout/stderr)
# ------------------------------------------------------------------
LOG_LEVEL = os.environ.get('DJANGO_LOG_LEVEL', 'INFO').upper()
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '[{asctime}] {levelname} {name} {message}',
            'style': '{',
        },
    },
    'filters': {
        'require_debug_false': {
            '()': 'django.utils.log.RequireDebugFalse',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'verbose',
        },
        'mail_admins': {
            'level': 'ERROR',
            'class': 'django.utils.log.AdminEmailHandler',
            'filters': ['require_debug_false'],
        },
    },
    'root': {
        'handlers': ['console'],
        'level': LOG_LEVEL,
    },
    'loggers': {
        'django': {
            'handlers': ['console'],
            'level': LOG_LEVEL,
            'propagate': False,
        },
        'django.request': {
            'handlers': ['console', 'mail_admins'],
            'level': 'ERROR',
            'propagate': False,
        },
        'django.security': {
            'handlers': ['console'],
            'level': 'WARNING',
            'propagate': False,
        },
        'django.db.backends': {
            'handlers': ['console'],
            'level': os.environ.get('DJANGO_SQL_LOG_LEVEL', 'WARNING').upper(),
            'propagate': False,
        },
    },
}

