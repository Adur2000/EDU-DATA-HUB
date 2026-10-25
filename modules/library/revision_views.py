"""Revision Centre (school-facing) + Control Tower Revision Materials.

Central workflow — one shared set of RevisionMaterial rows:

    Control Tower → Upload → Save Draft → Review → Publish
                  → School Revision Centre → Preview / Download

Drafts, unpublished and archived materials never appear in school-facing
queries, and their files are only ever served through the permission-checked
views below (direct /media/ access is blocked in srms/urls.py).
"""
import functools
import os

from django.contrib import messages
from django.core.files.storage import default_storage
from django.core.paginator import Paginator
from django.db.models import Count, F, Q, Sum
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from results.audit import (
    EVENT_TYPE_DOWNLOAD,
    EVENT_TYPE_UPDATE,
    EVENT_TYPE_UPLOAD,
    log_event,
)
from results.decorators import control_tower_required
from results.models import AcademicYear, Exam, School, SchoolClass, Subject, Term
from results.utils.school import get_school
from results.views import _perm_record_for, has_perm_flag

from .models import RevisionMaterial
from .views import library_gate

# ── Upload constraints (server-side — never trust the browser) ──────────────
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
ALLOWED_EXTENSIONS = {
    ".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx",
    ".txt", ".csv", ".png", ".jpg", ".jpeg", ".webp", ".zip",
}
_SNIFF_BYTES = 16
_SCHOOL_PAGE_SIZE = 12
_CT_PAGE_SIZE = 15
_CT_TABS = {"overview", "all", "upload", "drafts", "published", "archived"}
_CT_ORDERS = {"-updated_at", "updated_at", "-created_at", "title",
              "-published_at", "examination_year"}
_SCHOOL_ORDERS = {"-published_at", "published_at", "-created_at", "title"}


def _filter_qs(request):
    """Current querystring minus the page number — keeps filters across pages."""
    params = request.GET.copy()
    params.pop("page", None)
    return params.urlencode()


# ═════════════════════════════════════════════════════════════════════════
# ACCESS HELPERS
# ═════════════════════════════════════════════════════════════════════════
def _is_ct(user):
    """Same rule as results.decorators.control_tower_required."""
    return bool(user) and (
        user.is_superuser or getattr(user, "role", None) in ("ceo", "super_admin"))


#: Students and parents consume materials; they never add to school records.
_UPLOAD_BLOCKED_ROLES = {"student", "parent"}


def _may_upload(user):
    """School-side upload right: staff of an actual school (school admins,
    teachers, staff). Students/parents are blocked, and Control Tower users
    — who have no school of their own — keep using the CT workflow."""
    if not user or not user.is_authenticated:
        return False
    if getattr(user, "school", None) is None:
        return False
    return (getattr(user, "role", None) or "") not in _UPLOAD_BLOCKED_ROLES


def revision_gate(view_func):
    """School-side gate: login + active subscription (library_gate — the rest
    of Library Management uses exactly this) plus the existing per-staff
    library permission when the user has a teacher/staff permission record.
    Admins/CEO/superusers pass (``_perm_value`` semantics); students and
    parents are handled the same way as every other library page.

    This NEVER grants management rights — Control Tower management stays
    behind ``control_tower_required``.
    """
    gated = library_gate(view_func)

    @functools.wraps(gated)
    def wrapper(request, *args, **kwargs):
        user = request.user
        if _is_ct(user):
            # Control Tower users are not bound to a school subscription —
            # they preview/manage materials as platform operators.
            return view_func(request, *args, **kwargs)
        if _perm_record_for(user) is not None and not has_perm_flag(
                user, "can_access_library"):
            messages.error(
                request,
                "You do not have permission to access the Revision Centre. "
                "Ask your school admin to enable Library access for you.",
            )
            if getattr(user, "role", None) == "teacher":
                return redirect("teacher_dashboard")
            return redirect("login")
        return gated(request, *args, **kwargs)

    return wrapper


def _visible_materials(school):
    """Published materials this school is entitled to see.

    Blank availability scope = global (default). Targeted materials only
    match their own schools, and a material uploaded BY a school is never
    shown to any other school. Drafts/unpublished/archived never get in.
    """
    qs = RevisionMaterial.objects.all()
    if school is None:
        # No school context (superuser/CT) — only globally scoped material.
        return qs.filter(status="published", schools__isnull=True,
                         school__isnull=True)
    return (qs.filter(status="published")
              .filter(Q(schools__isnull=True) | Q(schools=school))
              .filter(Q(school__isnull=True) | Q(school=school))
              .distinct())


def _may_open(request, material):
    """Server-side file-access rule for preview/download."""
    if _is_ct(request.user):
        return True  # Control Tower manages/audits every status
    return material.available_to(get_school(request.user))


# ═════════════════════════════════════════════════════════════════════════
# SCHOOL-FACING REVISION CENTRE
# ═════════════════════════════════════════════════════════════════════════
def _clean_filters(request):
    keys = ("q", "class", "subject", "type", "exam", "year", "ay", "term",
            "order")
    out = {}
    for key in keys:
        out[key] = (request.GET.get(key) or "").strip()
    return out


def _apply_school_filters(qs, f):
    if f["q"]:
        term = Q(title__icontains=f["q"]) | Q(description__icontains=f["q"]) \
            | Q(examination_name__icontains=f["q"]) \
            | Q(subject_name__icontains=f["q"])
        qs = qs.filter(term)
    if f["class"]:
        qs = qs.filter(class_name=f["class"])
    if f["subject"]:
        qs = qs.filter(subject_name=f["subject"])
    if f["type"]:
        qs = qs.filter(material_type=f["type"])
    if f["exam"]:
        qs = qs.filter(examination_name=f["exam"])
    if f["year"]:
        try:
            qs = qs.filter(examination_year=int(f["year"]))
        except ValueError:
            pass  # non-numeric year → treated as no filter
    if f["ay"]:
        qs = qs.filter(academic_year_name=f["ay"])
    if f["term"]:
        qs = qs.filter(term_name=f["term"])
    return qs


@revision_gate
def revision_centre(request):
    """School-facing resource library: search, filters, browse-by-class /
    subject, cards, recently added and pagination — all DB-backed."""
    school = get_school(request.user)
    visible = _visible_materials(school)
    f = _clean_filters(request)

    results = _apply_school_filters(visible, f)
    order = f["order"] if f["order"] in _SCHOOL_ORDERS else "-published_at"
    results = results.order_by(order, "-id")

    page_obj = Paginator(results, _SCHOOL_PAGE_SIZE).get_page(
        request.GET.get("page"))

    thirty_days_ago = timezone.now() - timezone.timedelta(days=30)
    stats = {
        "available": visible.count(),
        "subjects": visible.values("subject_name").distinct().count(),
        "classes": visible.values("class_name").distinct().count(),
        "recent": visible.filter(
            published_at__gte=thirty_days_ago).count(),
    }
    class_chips = list(
        visible.values("class_name")
        .annotate(n=Count("pk", distinct=True))
        .order_by("class_name"))
    subject_chips = list(
        visible.exclude(subject_name="")
        .values("subject_name")
        .annotate(n=Count("pk", distinct=True))
        .order_by("subject_name"))
    exam_chips = list(
        visible.exclude(examination_name="")
        .values_list("examination_name", flat=True).distinct()
        .order_by("examination_name"))
    year_chips = [y for y in visible.exclude(examination_year=None)
                  .values_list("examination_year", flat=True).distinct()
                  .order_by("-examination_year")]
    ay_chips = [a for a in visible.exclude(academic_year_name="")
                .values_list("academic_year_name", flat=True).distinct()
                .order_by("-academic_year_name")]
    term_chips = [t for t in visible.exclude(term_name="")
                  .values_list("term_name", flat=True).distinct()
                  .order_by("term_name")]
    recently_added = list(
        visible.order_by("-published_at", "-created_at")[:6])

    return render(request, "library/revision_centre.html", {
        "stats": stats,
        "page_obj": page_obj,
        "results": page_obj.object_list,
        "filters": f,
        "has_filters": any(f[k] for k in
                           ("q", "class", "subject", "type", "exam", "year",
                            "ay", "term")),
        "class_chips": class_chips,
        "subject_chips": subject_chips,
        "exam_chips": exam_chips,
        "year_chips": year_chips,
        "ay_chips": ay_chips,
        "term_chips": term_chips,
        "recently_added": recently_added,
        "filter_qs": _filter_qs(request),
        "material_types": RevisionMaterial.MATERIAL_TYPES,
        "can_upload": _may_upload(request.user),
    })


def _school_upload_context(school, base=None):
    """Form context for the school-side upload page. Same academic
    suggestions as the CT form, but class/grade choices come from the
    school's OWN classes — falling back to the system-wide list when the
    school has not registered any classes yet, so uploading never blocks."""
    def distinct(qs):
        return list(qs.order_by().values_list("name", flat=True).distinct())

    own_classes = list(
        SchoolClass.objects.filter(school=school).exclude(name="")
        .order_by("name").values_list("name", flat=True).distinct())
    ctx = _ct_filter_values()
    ctx.update({
        "class_options": own_classes or ctx["class_options"],
        "subject_options": distinct(Subject.objects.filter(school=school)),
        "errors": {},
        "values": {},
        "material": None,
        "school": school,
    })
    if base:
        ctx.update(base)
    return ctx


@revision_gate
def revision_upload(request):
    """School staff upload their OWN revision material for their school's
    records. The row is owned by their school (``school`` FK) and scoped to
    it, so it only ever appears in that school's Revision Centre — never in
    another school's, and never as a platform-wide resource.

    Control Tower users keep using the CT Revision Materials workflow.
    """
    user = request.user
    if not _may_upload(user):
        messages.error(
            request,
            "Only school staff can upload revision materials for a school. "
            "Control Tower resources are uploaded from the Control Tower.")
        return redirect("module_library:revision_centre")
    school = user.school

    if request.method == "POST":
        cleaned, errors = _validate_submission(request)
        if errors:
            return render(request, "library/revision_upload.html",
                          _school_upload_context(school, {
                              "errors": errors,
                              "values": _values_from_post(request.POST),
                          }), status=400)
        now = timezone.now()
        material = RevisionMaterial(
            title=cleaned["title"],
            description=cleaned["description"],
            material_type=cleaned["material_type"],
            class_name=cleaned["class_name"],
            subject_name=cleaned["subject_name"],
            examination_name=cleaned["examination_name"],
            examination_year=cleaned["examination_year"],
            academic_year_name=cleaned["academic_year_name"],
            term_name=cleaned["term_name"],
            source=cleaned["source"],
            original_filename=_clean_original_name(cleaned["file"].name),
            file=cleaned["file"],
            created_by=user,
            school=school,
            # School uploads go live in the school's own centre immediately.
            status="published",
            published_at=now,
            published_by=user,
        )
        material.save()
        # Availability scope: this school only — never leaks to others.
        material.schools.set([school])
        log_event(
            user, school,
            f"School revision material uploaded: {material.title}",
            action_type=EVENT_TYPE_UPLOAD, module="library",
            model_name="RevisionMaterial", object_id=material.pk,
            details=f"{material.get_material_type_display()} | "
                    f"{material.class_name} | {material.subject_name} | "
                    f"{material.original_filename}",
            request=request,
        )
        messages.success(
            request,
            f"'{material.title}' uploaded — it is now in your school's "
            "Revision Centre.")
        return redirect("module_library:revision_centre")

    return render(request, "library/revision_upload.html",
                  _school_upload_context(school))


@revision_gate
def revision_detail(request, material_id):
    """Full metadata + description for one material the viewer may see."""
    material = get_object_or_404(RevisionMaterial, pk=material_id)
    if not _may_open(request, material):
        raise Http404("No revision material found.")
    return render(request, "library/revision_detail.html",
                  {"material": material})


def _serve(material, *, inline):
    try:
        handle = material.file.open("rb")
    except (FileNotFoundError, ValueError, OSError):
        return None
    name = material.original_filename or os.path.basename(material.file.name)
    if inline:
        return FileResponse(handle, as_attachment=False, filename=name)
    return FileResponse(handle, as_attachment=True, filename=name)


@revision_gate
def revision_preview(request, material_id):
    """Inline document viewer with an explicit fallback for formats the
    browser cannot render (never a broken preview frame)."""
    material = get_object_or_404(RevisionMaterial, pk=material_id)
    if not _may_open(request, material):
        raise Http404("No revision material found.")
    if not material.preview_supported:
        messages.warning(
            request,
            "Preview is not available for this file format — use Download "
            "instead.",
        )
        return redirect("module_library:revision_detail", material_id)
    response = _serve(material, inline=True)
    if response is None:
        messages.error(request, "The file for this material is missing.")
        return redirect("module_library:revision_detail", material_id)
    return response


@revision_gate
def revision_download(request, material_id):
    """Protected server-side download — access checked here, never by an
    unguessable URL alone. Increments the reliable download counter."""
    material = get_object_or_404(RevisionMaterial, pk=material_id)
    if not _may_open(request, material):
        raise Http404("No revision material found.")
    response = _serve(material, inline=False)
    if response is None:
        messages.error(request, "The file for this material is missing.")
        return redirect("module_library:revision_detail", material_id)
    RevisionMaterial.objects.filter(pk=material.pk).update(
        download_count=F("download_count") + 1)
    log_event(
        request.user, getattr(request.user, "school", None),
        f"Downloaded revision material: {material.title}",
        action_type=EVENT_TYPE_DOWNLOAD, module="library",
        model_name="RevisionMaterial", object_id=material.pk,
        details=f"{material.get_material_type_display()} | "
                f"{material.class_name} | {material.subject_name}",
        request=request,
    )
    return response


# ═════════════════════════════════════════════════════════════════════════
# CONTROL TOWER — REVISION MATERIALS
# ═════════════════════════════════════════════════════════════════════════
def _ct_filter_values():
    """Dropdown suggestions come from the existing academic structure —
    no second class/subject system is invented. Class/grade choices are
    collected across **every** school in the system, deduplicated and
    sorted, so the picker only offers classes that actually exist."""

    def distinct(qs):
        return list(qs.order_by().values_list("name", flat=True).distinct())

    return {
        "class_options": list(
            SchoolClass.objects.exclude(name="")
            .order_by("name").values_list("name", flat=True).distinct()),
        "subject_options": distinct(Subject.objects.all()),
        "academic_year_options": distinct(AcademicYear.objects.all()),
        "term_options": distinct(Term.objects.all()),
        "exam_options": list(
            Exam.objects.order_by().values_list("name", flat=True)
            .distinct()),
        "schools": list(School.objects.order_by("name")),
        "material_types": RevisionMaterial.MATERIAL_TYPES,
    }


def _filtered_ct_list(request, tab):
    qs = RevisionMaterial.objects.select_related(
        "created_by", "published_by")
    _TAB_STATUS = {"drafts": "draft", "published": "published",
                   "archived": "archived"}
    if tab in _TAB_STATUS:
        qs = qs.filter(status=_TAB_STATUS[tab])
    q = (request.GET.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(title__icontains=q)
                       | Q(examination_name__icontains=q)
                       | Q(subject_name__icontains=q)
                       | Q(class_name__icontains=q))
    for get_key, field in (("class", "class_name"),
                           ("subject", "subject_name"),
                           ("type", "material_type")):
        value = (request.GET.get(get_key) or "").strip()
        if value:
            qs = qs.filter(**{field: value})
    year = (request.GET.get("year") or "").strip()
    if year:
        try:
            qs = qs.filter(examination_year=int(year))
        except ValueError:
            pass
    order = request.GET.get("order") or "-updated_at"
    if order not in _CT_ORDERS:
        order = "-updated_at"
    return qs.order_by(order, "-id")


@control_tower_required
def ct_revision_materials(request):
    """Management home: Overview / All / Drafts / Published / Archived with
    DB-backed statistics, search, filters, sorting and pagination."""
    tab = (request.GET.get("tab") or "overview").strip()
    if tab not in _CT_TABS or tab == "upload":
        tab = "overview"

    everything = RevisionMaterial.objects.all()
    stats = {
        "total": everything.count(),
        "published": everything.filter(status="published").count(),
        "draft": everything.filter(status="draft").count(),
        "archived": everything.filter(status="archived").count(),
        "downloads": everything.aggregate(t=Sum("download_count"))["t"] or 0,
        "classes": everything.values("class_name").distinct().count(),
    }

    qs = _filtered_ct_list(request, tab)
    page_obj = Paginator(qs, _CT_PAGE_SIZE).get_page(request.GET.get("page"))
    recent = list(RevisionMaterial.objects.select_related(
        "created_by", "published_by").order_by("-created_at")[:8])

    ctx = {
        "title": "🎓 Revision Materials",
        "subtitle": "Central publishing point — upload a draft, review it, "
                    "publish it to eligible schools.",
        "active": "revision_materials",
        "tab": tab,
        "stats": stats,
        "page_obj": page_obj,
        "rows": page_obj.object_list,
        "filters": {k: (request.GET.get(k) or "").strip()
                    for k in ("q", "class", "subject", "type", "year",
                              "order")},
        "recent": recent,
        "total_rows": qs.count(),
        "filter_qs": _filter_qs(request),
    }
    ctx.update(_ct_filter_values())
    return render(request, "library/ct_revision_materials.html", ctx)


def _clean_original_name(name):
    """Strip any path components a hostile client may have sent."""
    return os.path.basename((name or "").replace("\\", "/"))[:255]


def _content_looks_valid(upload, ext):
    """Light magic-byte check so a renamed executable cannot slip through."""
    try:
        head = upload.read(_SNIFF_BYTES)
        upload.seek(0)
    except Exception:
        return False
    if not head:
        return False
    if ext == ".pdf":
        return head.startswith(b"%PDF")
    if ext in (".docx", ".xlsx", ".pptx", ".zip"):
        return head.startswith(b"PK")
    if ext in (".doc", ".xls", ".ppt"):
        return head.startswith(b"\xd0\xcf\x11\xe0")
    if ext == ".png":
        return head.startswith(b"\x89PNG")
    if ext in (".jpg", ".jpeg"):
        return head.startswith(b"\xff\xd8\xff")
    if ext == ".webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if ext in (".txt", ".csv"):
        return b"\x00" not in head
    return True


def _validate_submission(request, *, material=None):
    """Server-side validation shared by upload and edit.

    Returns ``(cleaned, errors)``. ``cleaned`` is None when invalid.
    """
    post = request.POST
    cleaned = {
        "title": (post.get("title") or "").strip(),
        "description": (post.get("description") or "").strip(),
        "material_type": (post.get("material_type") or "").strip(),
        "class_name": (post.get("class_name") or "").strip(),
        "subject_name": (post.get("subject_name") or "").strip(),
        "examination_name": (post.get("examination_name") or "").strip(),
        "examination_year": (post.get("examination_year") or "").strip(),
        "academic_year_name": (post.get("academic_year_name") or "").strip(),
        "term_name": (post.get("term_name") or "").strip(),
        "source": (post.get("source") or "").strip(),
        "status": (post.get("status") or "draft").strip(),
        "schools": [],
        "file": request.FILES.get("file"),
    }
    # ``schools`` filled below from getlist().
    errors = {}

    if not cleaned["title"]:
        errors["title"] = "Material title is required."
    elif len(cleaned["title"]) > 255:
        errors["title"] = "Title must be 255 characters or fewer."
    if not cleaned["class_name"]:
        errors["class_name"] = "Class or grade is required."
    if not cleaned["subject_name"]:
        errors["subject_name"] = "Subject is required."
    valid_types = dict(RevisionMaterial.MATERIAL_TYPES)
    if cleaned["material_type"] not in valid_types:
        errors["material_type"] = "Choose a valid material type."

    if cleaned["examination_year"]:
        try:
            year = int(cleaned["examination_year"])
            current = timezone.now().year
            if not (1900 <= year <= current + 1):
                raise ValueError
            cleaned["examination_year"] = year
        except (TypeError, ValueError):
            errors["examination_year"] = (
                f"Examination year must be between 1900 and {current + 1}.")
    else:
        cleaned["examination_year"] = None

    for field, limit in (("title", 255), ("class_name", 100),
                         ("subject_name", 100), ("examination_name", 150),
                         ("academic_year_name", 20), ("term_name", 20),
                         ("source", 150)):
        if len(cleaned[field]) > limit:
            errors[field] = f"Maximum {limit} characters."

    if cleaned["status"] not in ("draft", "published"):
        cleaned["status"] = "draft"

    school_ids = []
    for raw in post.getlist("schools"):
        raw = (raw or "").strip()
        if raw.isdigit():
            school_ids.append(int(raw))
    cleaned["schools"] = school_ids

    upload = cleaned["file"]
    if upload is None:
        if material is None:
            errors["file"] = "A file is required."
    else:
        ext = os.path.splitext(upload.name or "")[1].lower()
        if ext not in ALLOWED_EXTENSIONS:
            errors["file"] = (
                "Unsupported file type. Allowed: "
                + ", ".join(sorted(ALLOWED_EXTENSIONS)) + ".")
        elif upload.size is not None and upload.size > MAX_UPLOAD_BYTES:
            errors["file"] = "File is too large (maximum 25 MB)."
        elif not _content_looks_valid(upload, ext):
            errors["file"] = (
                "The file content does not match its extension — upload was "
                "rejected.")

    if errors:
        return None, errors
    return cleaned, errors


def _form_context(base_ctx=None):
    ctx = _ct_filter_values()
    ctx.update({
        "title": "🎓 Revision Materials",
        "active": "revision_materials",
        "errors": {},
        "values": {},
        "material": None,
    })
    if base_ctx:
        ctx.update(base_ctx)
    return ctx


def _values_from_material(material):
    return {
        "title": material.title,
        "description": material.description,
        "material_type": material.material_type,
        "class_name": material.class_name,
        "subject_name": material.subject_name,
        "examination_name": material.examination_name,
        "examination_year": material.examination_year or "",
        "academic_year_name": material.academic_year_name,
        "term_name": material.term_name,
        "source": material.source,
        "status": material.status,
        "schools": list(material.schools.values_list("pk", flat=True)),
    }


def _values_from_post(post):
    return {
        "title": (post.get("title") or "").strip(),
        "description": (post.get("description") or "").strip(),
        "material_type": (post.get("material_type") or ""),
        "class_name": (post.get("class_name") or "").strip(),
        "subject_name": (post.get("subject_name") or "").strip(),
        "examination_name": (post.get("examination_name") or "").strip(),
        "examination_year": (post.get("examination_year") or "").strip(),
        "academic_year_name": (post.get("academic_year_name") or "").strip(),
        "term_name": (post.get("term_name") or "").strip(),
        "source": (post.get("source") or "").strip(),
        "status": (post.get("status") or "draft"),
        "schools": [int(s) for s in post.getlist("schools") if s.isdigit()],
    }


@control_tower_required
def ct_revision_upload(request):
    """Upload Material tab: create a draft or publish immediately."""
    if request.method == "POST":
        cleaned, errors = _validate_submission(request)
        if errors:
            return render(request, "library/ct_revision_form.html",
                          _form_context({
                              "subtitle": "Upload a new revision resource.",
                              "tab": "upload",
                              "errors": errors,
                              "values": _values_from_post(request.POST),
                          }), status=400)
        material = RevisionMaterial(
            title=cleaned["title"],
            description=cleaned["description"],
            material_type=cleaned["material_type"],
            class_name=cleaned["class_name"],
            subject_name=cleaned["subject_name"],
            examination_name=cleaned["examination_name"],
            examination_year=cleaned["examination_year"],
            academic_year_name=cleaned["academic_year_name"],
            term_name=cleaned["term_name"],
            source=cleaned["source"],
            original_filename=_clean_original_name(cleaned["file"].name),
            file=cleaned["file"],
            created_by=request.user,
            status="draft",
        )
        if cleaned["status"] == "published":
            material.status = "published"
            material.published_at = timezone.now()
            material.published_by = request.user
        material.save()
        material.schools.set(cleaned["schools"])
        log_event(
            request.user, None,
            f"Revision material uploaded: {material.title}",
            action_type=EVENT_TYPE_UPLOAD, module="library",
            model_name="RevisionMaterial", object_id=material.pk,
            details=f"{material.get_status_display()} | "
                    f"{material.class_name} | {material.subject_name} | "
                    f"{material.original_filename}",
            request=request,
        )
        messages.success(
            request,
            f"'{material.title}' saved as {material.get_status_display().lower()}"
            + (" and published to eligible schools."
               if material.status == "published" else "."))
        return redirect(
            reverse("module_library:ct_revision_materials")
            + ("?tab=published" if material.status == "published"
               else "?tab=drafts"))
    return render(request, "library/ct_revision_form.html",
                  _form_context({
                      "subtitle": "Upload a new revision resource.",
                      "tab": "upload",
                      "subtitle_label": "Upload Material",
                  }))


@control_tower_required
def ct_revision_edit(request, material_id):
    """Edit metadata and optionally replace the file (published identity and
    relationships are preserved; the old file is only removed when no other
    record references it)."""
    material = get_object_or_404(RevisionMaterial, pk=material_id)

    if request.method == "POST":
        cleaned, errors = _validate_submission(request, material=material)
        if errors:
            return render(request, "library/ct_revision_form.html",
                          _form_context({
                              "subtitle": "Edit revision resource.",
                              "tab": "all",
                              "material": material,
                              "errors": errors,
                              "values": _values_from_post(request.POST),
                          }), status=400)

        before = {
            "title": material.title,
            "class": material.class_name,
            "subject": material.subject_name,
            "type": material.material_type,
            "status": material.status,
        }
        old_file = material.file.name if material.file else ""

        material.title = cleaned["title"]
        material.description = cleaned["description"]
        material.material_type = cleaned["material_type"]
        material.class_name = cleaned["class_name"]
        material.subject_name = cleaned["subject_name"]
        material.examination_name = cleaned["examination_name"]
        material.examination_year = cleaned["examination_year"]
        material.academic_year_name = cleaned["academic_year_name"]
        material.term_name = cleaned["term_name"]
        material.source = cleaned["source"]

        if cleaned["file"] is not None:
            material.original_filename = _clean_original_name(
                cleaned["file"].name)
            material.file = cleaned["file"]

        # Publication transitions from the form (Publish / Save as Draft).
        requested = cleaned["status"]
        if requested == "published" and material.status != "published":
            if not material.file:
                errors["file"] = "A file is required before publishing."
            else:
                material.status = "published"
                material.published_at = timezone.now()
                material.published_by = request.user
        elif requested == "draft" and material.status == "published":
            material.status = "draft"
            material.published_at = None
            material.published_by = None

        if not errors:
            material.save()
            material.schools.set(cleaned["schools"])
            # Storage lifecycle: drop the replaced file only when nothing
            # else points at it (defence against shared/duplicate keys).
            if (cleaned["file"] is not None and old_file
                    and old_file != material.file.name
                    and not RevisionMaterial.objects
                           .filter(file=old_file).exists()):
                try:
                    default_storage.delete(old_file)
                except OSError:
                    pass
            after = {
                "title": material.title,
                "class": material.class_name,
                "subject": material.subject_name,
                "type": material.material_type,
                "status": material.status,
            }
            changed = [
                f"{label}: '{before[key]}' → '{after[key]}'"
                for key, label in (("title", "title"), ("class", "class"),
                                   ("subject", "subject"),
                                   ("type", "type"),
                                   ("status", "status"))
                if str(before[key]) != str(after[key])
            ]
            log_event(
                request.user, None,
                f"Revision material edited: {material.title}",
                action_type=EVENT_TYPE_UPDATE, module="library",
                model_name="RevisionMaterial", object_id=material.pk,
                details=("; ".join(changed)[:200] or "metadata"),
                request=request,
            )
            messages.success(request, f"'{material.title}' updated.")
            return redirect(
                reverse("module_library:ct_revision_materials") + "?tab=all")

        return render(request, "library/ct_revision_form.html",
                      _form_context({
                          "subtitle": "Edit revision resource.",
                          "tab": "all",
                          "material": material,
                              "errors": errors,
                              "values": _values_from_post(request.POST),
                      }), status=400)

    return render(request, "library/ct_revision_form.html",
                  _form_context({
                      "subtitle": "Edit revision resource.",
                      "tab": "all",
                      "material": material,
                      "values": _values_from_material(material),
                  }))


@control_tower_required
@require_POST
def ct_revision_action(request, material_id):
    """Publish / unpublish / archive / restore — audit-logged, file-guarded."""
    material = get_object_or_404(RevisionMaterial, pk=material_id)
    action = (request.POST.get("action") or "").strip()
    next_tab = request.POST.get("next_tab") or "all"
    if next_tab not in _CT_TABS:
        next_tab = "all"
    back = redirect(
        reverse("module_library:ct_revision_materials") + "?tab=" + next_tab)

    if action == "publish":
        if not material.file:
            messages.error(request, "Add a file before publishing.")
            return back
        material.status = "published"
        material.published_at = timezone.now()
        material.published_by = request.user
        verb = "published"
    elif action == "unpublish":
        # Removed from the school-facing library; record preserved as draft.
        material.status = "draft"
        material.published_at = None
        material.published_by = None
        verb = "unpublished"
    elif action == "archive":
        material.status = "archived"
        verb = "archived"
    elif action == "restore":
        material.status = "draft"
        material.published_at = None
        material.published_by = None
        verb = "restored as draft"
    else:
        messages.error(request, "Unknown action.")
        return back

    material.save(update_fields=["status", "published_at", "published_by",
                                 "updated_at"])
    log_event(
        request.user, None,
        f"Revision material {verb}: {material.title}",
        action_type=EVENT_TYPE_UPDATE, module="library",
        model_name="RevisionMaterial", object_id=material.pk,
        details=f"status → {material.status}",
        request=request,
    )
    messages.success(request, f"'{material.title}' {verb}.")
    return back
