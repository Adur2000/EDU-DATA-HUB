release: python manage.py migrate --noinput && python manage.py ensure_deploy_admin
web: gunicorn srms.wsgi:application --config gunicorn.conf.py
