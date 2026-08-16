INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'results',  # <-- your app must be here
]
AUTH_USER_MODEL = "results.User"   # replace 'results' with your app name
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
