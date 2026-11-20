"""Measure the whole app: one line per page with status, time, queries, size."""
import os, sys, time, django
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'srms.settings')
os.environ.setdefault('DJANGO_DEBUG', '0')
django.setup()
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.db import connection
from django.contrib.auth import get_user_model

U = get_user_model()


def pick(role):
    return U.objects.filter(role=role).order_by('-last_login').first()


PAGES = [
    ('admin', '/school-admin/dashboard/'),
    ('admin', '/dashboard/'),
    ('admin', '/students/'),
    ('admin', '/school-admin/teachers/'),
    ('admin', '/fees/report/'),
    ('admin', '/receipts/'),
    ('admin', '/academic-hub/'),
    ('admin', '/exams/manage/'),
    ('admin', '/discipline/'),
    ('admin', '/hr/'),
    ('admin', '/hr/workspace/'),
    ('admin', '/hr/payroll-runs/'),
    ('admin', '/finance/'),
    ('admin', '/school-admin/activity-log/'),
    ('admin', '/school-admin/teacher-workload/'),
    ('ceo', '/ceo/school-control/'),
    ('ceo', '/ceo/users/'),
    ('teacher', '/teacher/dashboard/'),
    ('teacher', '/teacher/marks-entry/'),
    ('teacher', '/teacher/report-cards/'),
    ('teacher', '/teacher/attendance/'),
    ('parent', '/parent/dashboard/'),
    ('parent', '/parent/fees/'),
    ('parent', '/parent/results/'),
    ('student', '/student/dashboard/'),
    ('student', '/student/results/'),
    ('student', '/student/fees/'),
    ('staff', '/staff/dashboard/'),
]

clients = {}
rows = []
for role, path in PAGES:
    if role not in clients:
        c = Client(raise_request_exception=False)
        user = U.objects.get(pk=2) if role == 'admin' else pick(role)
        if user is None:
            clients[role] = None
        else:
            c.force_login(user)
            clients[role] = c
    c = clients[role]
    if c is None:
        print(f'{role:8} {path:38} (no user)')
        continue
    c.get(path, secure=True)  # warm caches
    with CaptureQueriesContext(connection) as ctx:
        t0 = time.perf_counter()
        r = c.get(path, secure=True)
        ms = (time.perf_counter() - t0) * 1000
    size = len(r.content) if getattr(r, 'content', None) else 0
    print(f'{role:8} {path:38} {r.status_code} {ms:7.1f}ms {len(ctx):4d}q {size/1024:7.1f}KB')
    rows.append((path, ms, len(ctx), size))

print('\nslowest by time:')
for p, ms, q, s in sorted(rows, key=lambda x: -x[1])[:6]:
    print(f'  {ms:7.1f}ms {q:4d}q {s/1024:6.1f}KB {p}')
print('most queries:')
for p, ms, q, s in sorted(rows, key=lambda x: -x[2])[:6]:
    print(f'  {q:4d}q {ms:7.1f}ms {s/1024:6.1f}KB {p}')
