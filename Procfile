release: python manage.py migrate --noinput
web: gunicorn srms.wsgi:application --config gunicorn.conf.py
