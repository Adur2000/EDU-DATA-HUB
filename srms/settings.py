import os
from pathlib import Path

# Base directory
BASE_DIR = Path(__file__).resolve().parent.parent

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.environ.get('SESSION_SECRET', 'replace-this-with-your-own-secret-key')

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = True

ALLOWED_HOSTS = ['*']  # allow all hosts for Replit preview

# The preview is served through a TLS-terminating proxy, so trust its
# forwarded protocol header to detect HTTPS requests correctly.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# Trust Replit preview and deployed domains for CSRF. The wildcard keeps
# working even when the preview subdomain changes between sessions.
CSRF_TRUSTED_ORIGINS = [
    'https://*.replit.dev',
    'https://*.repl.co',
    'https://*.replit.app',
    'https://*.daytonaproxy01.net',
    'http://*.daytonaproxy01.net',
]

# Application definition
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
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
    'modules.alumni.apps.AlumniConfig',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',   # required
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',  # required
    'results.middleware.AuditMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',     # required
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    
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
            ],
        },
    },
]

WSGI_APPLICATION = 'srms.wsgi.application'

# Database (default: SQLite)
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}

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

# Static files
STATIC_URL = 'static/'

# Media files
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# Redirect users after login
LOGIN_REDIRECT_URL = '/dashboard/'
# ------------------------------------------------------------------
# Email (library reminders, borrowing receipts, etc.)
# Add RESEND_API_KEY to the project's API Keys to enable real delivery.
# Without a key we fall back to the console backend (prints to the log).
# ------------------------------------------------------------------
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "EduData Hub <noreply@edudatahub.app>")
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

class SchoolAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        return response

