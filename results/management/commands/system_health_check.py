"""Read-only system health check for EduData Hub.

Run from the project root:

    python manage.py system_health_check          # human-readable report
    python manage.py system_health_check --json   # machine-readable (CI)

Checks (none mutate data):
  1. Django system checks (``manage.py check`` equivalent).
  2. Pending database migrations.
  3. Database connectivity + core table row counts.
  4. Subscription / entitlement summary (source of truth tables).
  5. Query latency probe on the hottest dashboard querysets.

Exit code is 1 when any FAIL is reported, so it can gate deployments.
"""
import json
import time

from django.core.checks import run_checks
from django.core.management.base import BaseCommand
from django.core.management import call_command
from django.db.utils import DatabaseError as DbConnectionError
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone


def _result(name, status, detail=""):
    return {"check": name, "status": status, "detail": detail}


def _count(model):
    try:
        return model.objects.count()
    except Exception as exc:  # pragma: no cover - defensive
        return f"error: {exc}"


def _latency(label, fn, budget_ms=400.0):
    """Run a callable, return a dict with elapsed ms and a rough verdict."""
    start = time.perf_counter()
    try:
        fn()
        elapsed = (time.perf_counter() - start) * 1000.0
        verdict = "ok" if elapsed <= budget_ms else "slow"
        return {"probe": label, "ms": round(elapsed, 1), "verdict": verdict,
                "budget_ms": budget_ms}
    except Exception as exc:  # pragma: no cover - defensive
        return {"probe": label, "ms": None, "verdict": "error",
                "budget_ms": budget_ms, "detail": str(exc)}


class Command(BaseCommand):
    help = "Read-only health check: system checks, migrations, data, subscriptions, query latency."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true",
                            help="Emit a JSON report instead of text.")

    def handle(self, *args, **options):
        as_json = options["json"]
        results = []
        probes = []

        # 1. Django system checks -------------------------------------------------
        try:
            issues = run_checks()
            if issues:
                errors = [i for i in issues if i.level >= 40]     # ERROR/CRITICAL
                warnings = [i for i in issues if i.level < 40]
                status = "fail" if errors else "warn"
                detail = "; ".join(f"[{i.id}] {i.msg}" for i in (errors or warnings))[:500]
            else:
                status, detail = "pass", "no issues"
            results.append(_result("django_system_checks", status, detail))
        except Exception as exc:
            results.append(_result("django_system_checks", "fail", str(exc)))

        # 2. Pending migrations ---------------------------------------------------
        try:
            executor = MigrationExecutor(connection)
            plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
            if plan:
                detail = ", ".join(f"{m.app_label}.{m.name}" for m, _ in plan)[:500]
                results.append(_result("pending_migrations", "warn", detail))
            else:
                results.append(_result("pending_migrations", "pass", "none"))
        except Exception as exc:
            results.append(_result("pending_migrations", "fail", str(exc)))

        # 3. Database connectivity + core counts ---------------------------------
        try:
            with transaction.atomic():
                connection.cursor().execute("SELECT 1")
            results.append(_result("database", "pass", "reachable"))
        except DbConnectionError as exc:
            results.append(_result("database", "fail", str(exc)))
            self._emit(results, probes, as_json)
            return

        from django.contrib.auth import get_user_model
        from results.models import (AuditLog, School, SchoolFeatureAccess,
                                    SchoolSubscription, TuitionEntitlement)
        User = get_user_model()
        counts = {
            "schools": _count(School),
            "users": _count(User),
            "subscriptions": _count(SchoolSubscription),
            "feature_access_rows": _count(SchoolFeatureAccess),
            "tuition_entitlements": _count(TuitionEntitlement),
            "audit_log_entries": _count(AuditLog),
        }
        if isinstance(counts["schools"], str) or isinstance(counts["users"], str):
            results.append(_result("core_tables", "fail", str(counts)))
        else:
            results.append(_result("core_tables", "pass",
                                   ", ".join(f"{k}={v}" for k, v in counts.items())))

        # 4. Subscription / entitlement summary ----------------------------------
        today = timezone.localdate()
        try:
            active_subs = SchoolSubscription.objects.filter(is_active=True).count()
            expired = 0
            if hasattr(SchoolSubscription, "end_date"):
                expired = SchoolSubscription.objects.filter(
                    is_active=True, end_date__lt=today).count()
            detail = f"active={active_subs}, active_but_past_end_date={expired}"
            status = "warn" if expired else "pass"
            results.append(_result("subscriptions", status, detail))
        except Exception as exc:
            results.append(_result("subscriptions", "fail", str(exc)))

        try:
            ent = {}
            for value, label in (("active", "active"), ("trial", "trial"),
                                 ("suspended", "suspended"), ("expired", "expired"),
                                 ("disabled", "not_enabled")):
                ent[label] = TuitionEntitlement.objects.filter(status=value).count()
            total_schools = School.objects.count()
            legacy = max(total_schools - sum(ent.values()), 0)
            results.append(_result(
                "tuition_entitlements", "warn" if ent["suspended"] else "pass",
                f"{ent}, legacy_rule(no row)={legacy}"))
        except Exception as exc:
            results.append(_result("tuition_entitlements", "fail", str(exc)))

        # 5. Query latency probe on the hottest paths -----------------------------
        try:
            probes.append(_latency(
                "schools.list",
                lambda: list(School.objects.values_list("id", flat=True)[:50])))
            probes.append(_latency(
                "subscriptions.active",
                lambda: list(SchoolSubscription.objects.filter(is_active=True)[:50])))
            probes.append(_latency(
                "audit.recent",
                lambda: list(AuditLog.objects.order_by("-id")[:20])))
            probes.append(_latency(
                "entitlements.map",
                lambda: list(TuitionEntitlement.objects.select_related("school")[:50])))
        except Exception as exc:  # pragma: no cover - defensive
            probes.append({"probe": "latency_suite", "verdict": "error", "detail": str(exc)})

        slow = [p for p in probes if p.get("verdict") in ("slow", "error")]
        results.append(_result(
            "query_latency",
            "warn" if slow else "pass",
            ", ".join(f"{p['probe']}={p['ms']}ms" for p in probes)))

        self._emit(results, probes, as_json)

    # ------------------------------------------------------------------ output
    def _emit(self, results, probes, as_json):
        failed = [r for r in results if r["status"] == "fail"]
        warned = [r for r in results if r["status"] == "warn"]
        exit_code = 1 if failed else 0

        if as_json:
            payload = {
                "generated_at": timezone.now().isoformat(),
                "summary": {
                    "pass": len([r for r in results if r["status"] == "pass"]),
                    "warn": len(warned),
                    "fail": len(failed),
                },
                "checks": results,
                "probes": probes,
            }
            self.stdout.write(json.dumps(payload, indent=2, default=str))
        else:
            icon = {"pass": "✅", "warn": "⚠️", "fail": "❌"}
            self.stdout.write("── EduData Hub system health ──")
            for r in results:
                line = f"{icon[r['status']]} {r['check']}: {r['status'].upper()}"
                if r["detail"]:
                    line += f" — {r['detail']}"
                self.stdout.write(line)
            if probes:
                self.stdout.write("── latency probes ──")
                for p in probes:
                    mark = {"ok": "✅", "slow": "⚠️", "error": "❌"}.get(p["verdict"], "•")
                    self.stdout.write(f"{mark} {p['probe']}: {p['ms']}ms (budget {p['budget_ms']}ms)")
            summary = (f"\n{len([r for r in results if r['status'] == 'pass'])} passed, "
                       f"{len(warned)} warnings, {len(failed)} failures")
            self.stdout.write(summary)

        if exit_code:
            raise SystemExit(exit_code)