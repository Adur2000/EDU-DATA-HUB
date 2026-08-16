"""Gunicorn configuration for Railway (behind Cloudflare)."""

import multiprocessing
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"

# Railway containers are small; 2 workers x 4 threads handles IO-bound Django
# views (PDF generation, DB queries) without exhausting memory.
workers = int(os.environ.get('WEB_CONCURRENCY', min(4, multiprocessing.cpu_count() * 2 + 1)))
threads = int(os.environ.get('GUNICORN_THREADS', 4))
worker_class = os.environ.get('GUNICORN_WORKER_CLASS', 'gthread')

timeout = int(os.environ.get('GUNICORN_TIMEOUT', 120))  # PDF/report exports can be slow
graceful_timeout = int(os.environ.get('GUNICORN_GRACEFUL_TIMEOUT', 30))
keepalive = int(os.environ.get('GUNICORN_KEEPALIVE', 65))  # > Cloudflare/Railway idle keepalive

max_requests = int(os.environ.get('GUNICORN_MAX_REQUESTS', 1000))
max_requests_jitter = int(os.environ.get('GUNICORN_MAX_REQUESTS_JITTER', 100))

# Trust the proxy chain in front of the app for X-Forwarded-* headers.
forwarded_allow_ips = os.environ.get('FORWARDED_ALLOW_IPS', '*')

accesslog = '-'
errorlog = '-'
loglevel = os.environ.get('GUNICORN_LOG_LEVEL', 'info')
# Log the real client IP forwarded by Cloudflare instead of the proxy address.
access_log_format = '%({cf-connecting-ip}i)s %({x-forwarded-for}i)s "%(r)s" %(s)s %(b)s %(M)sms "%(f)s" "%(a)s"'

preload_app = os.environ.get('GUNICORN_PRELOAD', 'true').lower() in {'1', 'true', 'yes'}
