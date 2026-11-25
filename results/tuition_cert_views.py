"""Certificate Management — tuition admin, portals and public verification.

All management pages are tenant-scoped from the caller's own record
(``resolve_school``) and registered behind ``tuition_guard("admin")`` in
:mod:`results.tuition_urls`; portal pages resolve their owner through the
existing link tables. Nothing here trusts a school id or a student id from
the browser.
"""

import csv
import os
import re

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date

from . import tuition_certificates as engine
from .audit import (
    EVENT_TYPE_CREATE,
    EVENT_TYPE_DOWNLOAD,
    EVENT_TYPE_UPDATE,
    log_event,
)
from .models import (
    TuitionCertificate,
    TuitionCertificateType,
    TuitionRoomStudent,
    TuitionRoomSubject,
)
from .tuition_auth import resolve_school
from .tuition_portals import _student_identity, _tutor_identity

ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_IMAGE_BYTES = 2 * 1024 * 1024


# ── helpers ────────────────────────────────────────────────────────────────

def _school_or_404(user):
    school = resolve_school(user)
    if school is None:
        raise Http404()
    return school


def _certificates_for(school):
    return (TuitionCertificate.objects.filter(school=school)
            .select_related("student", "subject", "certificate_type",
                            "issued_by", "revoked_by"))


def _clean_image(upload):
    """Validate an uploaded image. SVG is deliberately rejected (it cannot be
    safely sanitised without an extra dependency)."""
    if not upload:
        return None, ""
    ext = os.path.splitext(upload.name or "")[1].lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        return None, "Only PNG, JPG/JPEG or WebP images are accepted."
    if upload.size > MAX_IMAGE_BYTES:
        return None, "Images must be 2 MB or smaller."
    try:
        from PIL import Image

        Image.open(upload).verify()
    except Exception:
        return None, "That file is not a valid image."
    upload.seek(0)
    return upload, ""


def _filtered(request, qs):
    q = (request.GET.get("q") or "").strip()
    if q:
        qs = qs.filter(
            Q(student_name__icontains=q)
            | Q(serial__icontains=q)
            | Q(subject_name__icontains=q)
            | Q(student__name__icontains=q)
        )
    type_id = request.GET.get("type")
    if type_id and str(type_id).isdigit():
        qs = qs.filter(certificate_type_id=int(type_id))
    subject_id = request.GET.get("subject")
    if subject_id and str(subject_id).isdigit():
        qs = qs.filter(subject_id=int(subject_id))
    status = request.GET.get("status")
    if status in dict(TuitionCertificate.STATUS_CHOICES):
        qs = qs.filter(status=status)
    date_from = parse_date(request.GET.get("from") or "")
    date_to = parse_date(request.GET.get("to") or "")
    if date_from:
        qs = qs.filter(award_date__gte=date_from)
    if date_to:
        qs = qs.filter(award_date__lte=date_to)
    return qs


def _querystring(request, drop=("page",)):
    params = request.GET.copy()
    for key in drop:
        params.pop(key, None)
    return params.urlencode()


def _verify_url(request, cert):
    return request.build_absolute_uri(
        reverse("tuition_certificate_verify", args=[cert.verification_ref]))


def _draft_context(request, school, student_name, type_name, subject_name,
                   statement, award_date):
    """Live preview context — real branding, provisional serial."""
    snap = engine.branding_snapshot(school)
    year = (award_date or timezone.localdate()).year
    return {
        "institution_name": school.name,
        "tagline": snap.get("tagline") or "",
        "location": snap.get("location") or "",
        "logo_uri": engine.asset_data_uri(snap.get("logo") or ""),
        "seal_uri": engine.asset_data_uri(snap.get("seal") or ""),
        "serial": f"{engine.certificate_prefix(school)}-{year}-PREVIEW",
        "type_name": type_name,
        "student_name": student_name,
        "subject_name": subject_name,
        "statement": statement,
        "award_date": award_date or timezone.localdate(),
        "status": "issued",
        "signatories": engine.build_signatories(snap),
        "verify_url": "",
        "qr_uri": "",
        "award_date_input": award_date,
    }


# ── dashboard ──────────────────────────────────────────────────────────────

@login_required
def certificate_dashboard(request):
    school = _school_or_404(request.user)
    base = TuitionCertificate.objects.filter(school=school)
    today = timezone.localdate()

    total = base.count()
    this_month = base.filter(
        issued_at__year=today.year, issued_at__month=today.month).count()
    this_year = base.filter(issued_at__year=today.year).count()
    revoked = base.filter(status="revoked").count()

    certified = set(
        base.filter(status="issued").values_list("student_id", flat=True))
    eligible = (TuitionRoomStudent.objects
                .filter(school=school, sessions__date__lt=today)
                .exclude(pk__in=certified)
                .distinct().count())

    qs = _filtered(request, _certificates_for(school))
    page = Paginator(qs, 12).get_page(request.GET.get("page"))

    log_event(request.user, school, "Opened certificate dashboard",
              module="tuition", model_name="Certificate", request=request)
    return render(request, "results/tuition/certificates/dashboard.html", {
        "section": "certificates",
        "school": school,
        "total": total,
        "this_month": this_month,
        "this_year": this_year,
        "revoked_count": revoked,
        "pending": eligible,
        "page": page,
        "qs_map": _querystring(request),
        "types": TuitionCertificateType.objects.filter(school=school),
        "subjects": TuitionRoomSubject.objects.filter(school=school),
        "has_any": total > 0,
    })


# ── create / preview / issue ───────────────────────────────────────────────

@login_required
def certificate_create(request):
    school = _school_or_404(request.user)
    engine.ensure_certificate_types(school)
    types = TuitionCertificateType.objects.filter(school=school, is_active=True)
    subjects = TuitionRoomSubject.objects.filter(school=school)
    students = TuitionRoomStudent.objects.filter(school=school).order_by("name")

    student_q = (request.GET.get("student_q") or "").strip()
    if student_q:
        students = students.filter(
            Q(name__icontains=student_q) | Q(grade_level__icontains=student_q))

    errors = []
    draft = None
    form_values = {
        "student": request.POST.get("student") or request.GET.get("student") or "",
        "certificate_type": request.POST.get("certificate_type") or "",
        "subject": request.POST.get("subject") or "",
        "programme_name": request.POST.get("programme_name") or "",
        "achievement_statement": "",
        "award_date": request.POST.get("award_date")
        or timezone.localdate().isoformat(),
    }
    statement_default = engine.DEFAULT_STATEMENT
    if request.method == "POST":
        action = request.POST.get("action") or "issue"
        student = students.filter(pk=request.POST.get("student") or 0).first()
        if student is None:
            errors.append("Select a tuition student.")
        ctype = types.filter(pk=request.POST.get("certificate_type") or 0).first()
        subject = subjects.filter(pk=request.POST.get("subject") or 0).first()
        programme_name = (request.POST.get("programme_name") or "").strip()[:120]
        statement = ((request.POST.get("achievement_statement") or "").strip()
                     [:800] or engine.DEFAULT_STATEMENT)
        award_date = parse_date(request.POST.get("award_date") or "")
        if ctype is None:
            errors.append("Select a certificate type.")
        if subject is None and not programme_name:
            errors.append("Choose a subject or type the programme / learning activity.")
        if award_date is None:
            errors.append("Choose a valid award date.")
        elif award_date > timezone.localdate():
            errors.append("The award date cannot be in the future.")

        form_values.update({
            "achievement_statement": request.POST.get("achievement_statement") or "",
        })

        if not errors and action == "preview":
            draft = _draft_context(
                request, school, student.name, ctype.name,
                subject.name if subject else programme_name,
                statement, award_date)

        elif not errors and action == "issue":
            with transaction.atomic():
                serial = engine.allocate_certificate_serial(
                    school, (award_date or timezone.localdate()).year)
                cert = TuitionCertificate.objects.create(
                    school=school,
                    student=student,
                    student_name=student.name,
                    certificate_type=ctype,
                    certificate_type_name=ctype.name,
                    subject=subject,
                    subject_name=subject.name if subject else programme_name,
                    achievement_statement=statement,
                    award_date=award_date,
                    serial=serial,
                    verification_ref=engine.new_verification_ref(),
                    issued_by=request.user,
                    branding_snapshot=engine.branding_snapshot(school),
                )
            log_event(request.user, school,
                      f"Issued certificate {cert.serial}",
                      action_type=EVENT_TYPE_CREATE, module="tuition",
                      model_name="Certificate", object_id=cert.pk,
                      request=request)
            messages.success(
                request,
                f"Certificate {cert.serial} issued to {cert.student_name}.")
            return redirect("tuition_certificate_detail", pk=cert.pk)

    for message in errors:
        messages.error(request, message)

    return render(request, "results/tuition/certificates/create.html", {
        "section": "certificates",
        "school": school,
        "types": types,
        "subjects": subjects,
        "students": students[:300],
        "student_q": student_q,
        "errors": errors,
        "draft": draft,
        "values": form_values,
        "statement_default": statement_default,
        "prefix": engine.certificate_prefix(school),
    })


# ── register / export ──────────────────────────────────────────────────────

@login_required
def certificate_register(request):
    school = _school_or_404(request.user)
    qs = _filtered(request, _certificates_for(school))
    page = Paginator(qs, 20).get_page(request.GET.get("page"))
    return render(request, "results/tuition/certificates/register.html", {
        "section": "certificates",
        "school": school,
        "page": page,
        "qs_map": _querystring(request),
        "types": TuitionCertificateType.objects.filter(school=school),
        "subjects": TuitionRoomSubject.objects.filter(school=school),
    })


@login_required
def certificate_export(request):
    """Certificate register export (?fmt=csv|xlsx|pdf).

    CSV stays a raw data file; Excel and PDF use the platform's client-branded
    report layout: school logo and name, report title, generation date, a
    status chart and the register table — no dashboard KPI cards.
    """
    school = _school_or_404(request.user)
    qs = _filtered(request, _certificates_for(school)).order_by("serial")
    stamp = timezone.localdate().isoformat()
    fmt = (request.GET.get("fmt") or "csv").lower()

    headers = ["Serial", "Student", "Certificate type", "Subject / programme",
               "Award date", "Status", "Issued by", "Issued at", "Revoked at",
               "Revocation reason"]
    rows, compact_rows, status_counts = [], [], {}
    for cert in qs:
        status = cert.get_status_display()
        status_counts[status] = status_counts.get(status, 0) + 1
        rows.append([
            cert.serial,
            cert.student_name,
            cert.certificate_type_name,
            cert.subject_name,
            cert.award_date.isoformat(),
            status,
            getattr(cert.issued_by, "username", "") if cert.issued_by else "",
            cert.issued_at.isoformat() if cert.issued_at else "",
            cert.revoked_at.isoformat() if cert.revoked_at else "",
            cert.revocation_reason,
        ])
        # Compact set for the printed report: the full audit columns do not
        # fit an A4 landscape page without unreadable wrapping.
        compact_rows.append([
            cert.serial, cert.student_name, cert.certificate_type_name,
            cert.subject_name, cert.award_date.isoformat(), status,
        ])

    log_event(request.user, school, "Exported certificate register",
              action_type=EVENT_TYPE_DOWNLOAD, module="tuition",
              model_name="Certificate", request=request)

    if fmt in ("pdf", "xlsx"):
        from results.report_exports import _excel_response, _pdf_response

        title = "Tuition Certificate Register"
        subtitle = f"{len(rows)} certificate{'' if len(rows) == 1 else 's'}"
        chart = {
            "title": "Certificates by status",
            "headers": ["Status", "Certificates"],
            "rows": [[name, count] for name, count in sorted(status_counts.items())],
        }
        if fmt == "xlsx":
            # The workbook carries the audit columns and its own status chart.
            return _excel_response(
                title, headers, rows, f"tuition-certificates-{stamp}",
                school=school, subtitle=subtitle,
            )
        return _pdf_response(
            request, title, ["Serial", "Student", "Certificate type",
                            "Subject / programme", "Award date", "Status"],
            compact_rows, f"tuition-certificates-{stamp}",
            school=school, subtitle=subtitle, chart=chart,
        )

    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = (
        f'attachment; filename="tuition-certificates-{stamp}.csv"')
    writer = csv.writer(response)
    writer.writerow(headers)
    writer.writerows(rows)
    return response


# ── detail / PDF / revocation ──────────────────────────────────────────────

@login_required
def certificate_detail(request, pk):
    school = _school_or_404(request.user)
    cert = get_object_or_404(_certificates_for(school), pk=pk)
    verify = _verify_url(request, cert)
    ctx = engine.certificate_context(cert, verify)
    ctx.update({"cert": cert, "section": "certificates"})
    return render(request, "results/tuition/certificates/detail.html", ctx)


@login_required
def certificate_pdf(request, pk):
    school = _school_or_404(request.user)
    cert = get_object_or_404(_certificates_for(school), pk=pk)
    pdf = engine.render_certificate_pdf(cert, _verify_url(request, cert))
    download = request.GET.get("download") == "1"
    response = HttpResponse(pdf, content_type="application/pdf")
    disposition = "attachment" if download else "inline"
    response["Content-Disposition"] = (
        f'{disposition}; filename="{cert.serial}.pdf"')
    log_event(request.user, school, f"Downloaded certificate {cert.serial}",
              action_type=EVENT_TYPE_DOWNLOAD, module="tuition",
              model_name="Certificate", object_id=cert.pk, request=request)
    return response


@login_required
def certificate_revoke(request, pk):
    school = _school_or_404(request.user)
    cert = get_object_or_404(_certificates_for(school), pk=pk)
    if request.method != "POST":
        return redirect("tuition_certificate_detail", pk=cert.pk)
    reason = (request.POST.get("revocation_reason") or "").strip()[:500]
    if len(reason) < 3:
        messages.error(request, "A revocation reason is required.")
        return redirect("tuition_certificate_detail", pk=cert.pk)
    if cert.status == "revoked":
        messages.info(request, "That certificate is already revoked.")
        return redirect("tuition_certificate_detail", pk=cert.pk)
    cert.status = "revoked"
    cert.revoked_by = request.user
    cert.revoked_at = timezone.now()
    cert.revocation_reason = reason
    cert.save(update_fields=["status", "revoked_by", "revoked_at",
                             "revocation_reason"])
    log_event(request.user, school, f"Revoked certificate {cert.serial}",
              action_type=EVENT_TYPE_UPDATE, module="tuition",
              model_name="Certificate", object_id=cert.pk,
              details=reason, request=request)
    messages.success(request, f"Certificate {cert.serial} revoked.")
    return redirect("tuition_certificate_detail", pk=cert.pk)


# ── branding / settings ────────────────────────────────────────────────────

def _save_branding(request, school, branding):
    """Apply the branding POST. Returns a list of error strings."""
    errors = []
    branding.tagline = (request.POST.get("tagline") or "").strip()[:160]
    branding.location = (request.POST.get("location") or "").strip()[:160]
    branding.certificate_prefix = re.sub(
        r"[^A-Z0-9]", "",
        (request.POST.get("certificate_prefix") or "").upper())[:12]
    for idx in (1, 2):
        setattr(branding, f"signatory{idx}_name",
                (request.POST.get(f"signatory{idx}_name") or "").strip()[:120])
        setattr(branding, f"signatory{idx}_designation",
                (request.POST.get(f"signatory{idx}_designation") or "").strip()[:120])

    if request.POST.get("logo_clear"):
        if school.logo:
            school.logo.delete(save=False)
        school.logo = None
    logo, err = _clean_image(request.FILES.get("logo"))
    if err:
        errors.append(f"Institution logo: {err}")
    elif logo:
        school.logo = logo

    for field in ("signature1", "signature2", "seal"):
        if request.POST.get(f"{field}_clear"):
            current = getattr(branding, field)
            if current:
                current.delete(save=False)
            setattr(branding, field, None)
        upload, err = _clean_image(request.FILES.get(field))
        if err:
            errors.append(f"{field.replace('_', ' ').title()}: {err}")
        elif upload:
            setattr(branding, field, upload)

    if errors:
        return errors
    school.save()
    branding.updated_by = request.user
    branding.save()
    return []


@login_required
def certificate_settings(request, school=None, ct=False):
    """Tenant branding + certificate types.

    ``ct=True`` is the Control Tower entry point (an operator editing a
    tenant's branding); it passes the target school explicitly and never
    trusts a posted school id.
    """
    school = school or _school_or_404(request.user)
    branding = engine.get_branding(school)
    engine.ensure_certificate_types(school)
    back_url = (reverse("ct_tuition_branding", args=[school.pk]) if ct
                else reverse("tuition_certificate_settings"))

    if request.method == "POST":
        action = request.POST.get("action") or ""
        if action == "branding":
            errors = _save_branding(request, school, branding)
            if errors:
                for err in errors:
                    messages.error(request, err)
            else:
                log_event(request.user, school, "Updated certificate branding",
                          action_type=EVENT_TYPE_UPDATE, module="tuition",
                          model_name="CertificateBranding", object_id=school.pk,
                          request=request)
                messages.success(request, "Certificate branding saved.")
            return redirect(back_url)
        if action == "add_type":
            name = (request.POST.get("name") or "").strip()[:80]
            if not name:
                messages.error(request, "Enter a certificate type name.")
            elif TuitionCertificateType.objects.filter(
                    school=school, name__iexact=name).exists():
                messages.info(request, "That certificate type already exists.")
            else:
                TuitionCertificateType.objects.create(school=school, name=name)
                messages.success(request, f"Certificate type “{name}” added.")
            return redirect(back_url)
        if action in ("toggle_type", "delete_type"):
            ctype = TuitionCertificateType.objects.filter(
                school=school, pk=request.POST.get("type_id") or 0).first()
            if ctype is None:
                messages.error(request, "That certificate type was not found.")
            elif action == "toggle_type":
                ctype.is_active = not ctype.is_active
                ctype.save(update_fields=["is_active"])
                messages.success(
                    request,
                    f"“{ctype.name}” is now "
                    f"{'active' if ctype.is_active else 'hidden'}.")
            elif ctype.certificates.exists():
                messages.error(
                    request,
                    "That type is used by issued certificates — hide it "
                    "instead of deleting it.")
            else:
                ctype.delete()
                messages.success(request, "Certificate type deleted.")
            return redirect(back_url)

    types = (TuitionCertificateType.objects.filter(school=school)
             .annotate(used=Count("certificates")).order_by("name"))
    sample = _draft_context(
        request, school, "Student Full Name", "Certificate of Achievement",
        "Subject / Programme Name", engine.DEFAULT_STATEMENT,
        timezone.localdate())
    return render(request, "results/tuition/certificates/settings.html", {
        "section": "certificate_settings",
        "base_template": (
            "results/tuition/certificates/ct_branding_base.html" if ct
            else "results/tuition/base.html"),
        "school": school,
        "branding": branding,
        "types": types,
        "sample": sample,
        "ct": ct,
        "back_url": back_url,
        "prefix_preview": engine.certificate_prefix(school),
        "year": timezone.localdate().year,
    })


# ── verification (public, no login) ────────────────────────────────────────

def certificate_verify(request, ref):
    cert = (TuitionCertificate.objects
            .filter(verification_ref=ref)
            .select_related("school", "student").first())
    if cert is None:
        return render(request, "results/tuition/certificates/verify.html",
                      {"status": "not_found"}, status=404)
    ctx = engine.certificate_context(cert)
    ctx.update({
        "status": cert.status,
        "revoked_at": cert.revoked_at,
        "revocation_reason": cert.revocation_reason,
        "verify_ref": ref,
    })
    return render(request, "results/tuition/certificates/verify.html", ctx)


@login_required
def certificate_verify_lookup(request):
    """Admin helper: find a certificate by serial or verification reference."""
    school = _school_or_404(request.user)
    entry = (request.GET.get("entry") or "").strip()
    cert = None
    if entry:
        cert = _certificates_for(school).filter(
            Q(serial__iexact=entry) | Q(verification_ref=entry)).first()
        if cert is None:
            messages.error(request, "No certificate matches that serial or reference.")
        else:
            return redirect("tuition_certificate_verify",
                            ref=cert.verification_ref)
    return render(request, "results/tuition/certificates/verify_lookup.html", {
        "section": "certificate_verify",
        "entry": entry,
    })


# ── student portal ─────────────────────────────────────────────────────────

@login_required
def student_certificates(request):
    school, student = _student_identity(request)
    certs = (TuitionCertificate.objects
             .filter(school=school, student=student, status="issued")
             .select_related("subject", "certificate_type"))
    return render(request, "results/tuition/certificates/student_list.html", {
        "section": "student_certificates",
        "school": school,
        "student": student,
        "certificates": certs,
    })


@login_required
def student_certificate_pdf(request, pk):
    school, student = _student_identity(request)
    cert = get_object_or_404(
        TuitionCertificate,
        pk=pk, school=school, student=student, status="issued")
    pdf = engine.render_certificate_pdf(cert, _verify_url(request, cert))
    response = HttpResponse(pdf, content_type="application/pdf")
    disposition = "attachment" if request.GET.get("download") == "1" else "inline"
    response["Content-Disposition"] = (
        f'{disposition}; filename="{cert.serial}.pdf"')
    log_event(request.user, school, f"Student downloaded {cert.serial}",
              action_type=EVENT_TYPE_DOWNLOAD, module="portal",
              model_name="Certificate", object_id=cert.pk, request=request)
    return response


# ── tutor portal (read-only) ───────────────────────────────────────────────

@login_required
def tutor_certificates(request):
    school, tutor = _tutor_identity(request)
    my_students = (TuitionRoomStudent.objects
                   .filter(school=school)
                   .filter(Q(teacher=tutor) | Q(sessions__teacher=tutor))
                   .distinct())
    certs = (TuitionCertificate.objects
             .filter(school=school, student__in=my_students)
             .select_related("student", "subject")
             .order_by("-issued_at"))
    page = Paginator(certs, 20).get_page(request.GET.get("page"))
    return render(request, "results/tuition/certificates/tutor_list.html", {
        "section": "tutor_certificates",
        "school": school,
        "tutor": tutor,
        "page": page,
    })
