"""Teacher, parent and student election portals.

All three roles share one landing page and one detail page so the election
rules stay identical. The visible elections, the ballot each role may cast and
the learner a ballot belongs to are resolved server-side on every request.
"""
from __future__ import annotations

from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from .election_services import ALREADY_VOTED, ballot_positions, cast_from_request
from .models import Election, ElectionClassRepresentative, SchoolFeatureAccess, Student
from .portal import parent_children, teacher_for_user
from .portal_views import _portal_ctx


ROLE_LABELS = {
    "teacher": "Teacher",
    "parent": "Parent",
    "student": "Student",
}


def _school_for(user):
    school = getattr(user, "school", None)
    if school is not None:
        return school
    if getattr(user, "role", None) == "student":
        student = getattr(user, "student_profile", None)
        return student.school if student else None
    if getattr(user, "role", None) == "parent":
        children = parent_children(user)
        return children[0].school if children else None
    teacher = teacher_for_user(user)
    return getattr(teacher, "school", None)


def elections_available(user) -> bool:
    """Whether the Elections button belongs in this portal."""
    if not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "role", None) not in ROLE_LABELS:
        return False
    school = _school_for(user)
    if school is None:
        return False
    from .feature_access import access_row
    access = access_row(school)
    return access is None or access.elections


def _portal_children(user, election):
    return [
        child for child in parent_children(user)
        if child.school_id == election.school_id
    ]


def _rep_classes(teacher, election):
    if teacher is None:
        return []
    return list(
        ElectionClassRepresentative.objects.filter(
            election=election, teacher=teacher,
        ).select_related("school_class", "school_class__stream")
        .order_by("school_class__name")
    )


def _election_card(election, *, kind):
    return {
        "election": election,
        "kind": kind,
        "position_count": election.candidates.exclude(
            position__isnull=True,
        ).exclude(position="").values(
            "position", "eligible_class",
        ).distinct().count() or (1 if election.candidates.exists() else 0),
    }


@login_required
def portal_elections(request):
    user = request.user
    role = getattr(user, "role", None)
    if role not in ROLE_LABELS:
        return redirect("dashboard")
    if not elections_available(user):
        messages.info(request, "Elections are not enabled for your school.")
        return redirect("dashboard")

    school = _school_for(user)
    sections = []

    if role == "teacher":
        staff = Election.objects.filter(
            school=school, election_type="staff",
        ).order_by("-start_date")
        teacher = teacher_for_user(user)
        class_rep = Election.objects.filter(
            school=school, election_type="student",
            class_representatives__teacher=teacher,
        ).distinct().order_by("-start_date") if teacher else Election.objects.none()
        if staff.exists():
            sections.append({
                "title": "Staff elections",
                "subtitle": "Vote and follow the standings for your school's staff ballot.",
                "elections": [_election_card(e, kind="staff") for e in staff],
            })
        if class_rep.exists():
            sections.append({
                "title": "My class voting",
                "subtitle": "You are the class representative — run your learners' student ballot here.",
                "elections": [_election_card(e, kind="class") for e in class_rep],
            })
    else:
        elections = Election.objects.filter(
            school=school, election_type="student",
        ).order_by("-start_date")
        if role == "parent":
            subtitle = (
                "View student elections and vote for your children when the "
                "school enables parent voting."
            )
        else:
            subtitle = "View your school's student elections, cast your ballot and see results."
        if elections.exists():
            sections.append({
                "title": "Student elections",
                "subtitle": subtitle,
                "elections": [_election_card(e, kind="student") for e in elections],
            })

    ctx = _portal_ctx(user, {"school": school}, request)
    ctx.update({
        "page_title": "Elections",
        "page_subtitle": "Current elections • Results • Standings",
        "sections": sections,
        "role_label": ROLE_LABELS.get(role, ""),
        "school": school,
    })
    return render(request, "results/portal/elections.html", ctx)


@login_required
def portal_election_detail(request, election_id):
    user = request.user
    role = getattr(user, "role", None)
    if role not in ROLE_LABELS:
        return redirect("dashboard")
    if not elections_available(user):
        messages.info(request, "Elections are not enabled for your school.")
        return redirect("dashboard")

    election = get_object_or_404(Election, id=election_id)
    teacher = teacher_for_user(user) if role == "teacher" else None
    student = getattr(user, "student_profile", None) if role == "student" else None
    children = _portal_children(user, election) if role == "parent" else []
    rep_classes = _rep_classes(teacher, election) if role == "teacher" else []

    allowed = False
    if role == "student":
        allowed = (
            election.election_type == "student"
            and student is not None
            and student.school_id == election.school_id
        )
    elif role == "parent":
        allowed = election.election_type == "student" and bool(children)
    elif role == "teacher":
        allowed = (
            election.election_type == "staff"
            or (election.election_type == "student" and bool(rep_classes))
        )
    if not allowed:
        messages.error(request, "That election is not available in your portal.")
        return redirect("portal_elections")

    selected_child = None
    selected_class = None
    selected_student = None
    class_students = Student.objects.none()
    ballot_student = student

    if role == "parent":
        child_id = request.POST.get("child_id") or request.GET.get("child")
        matched_child = next(
            (c for c in children if str(c.id) == str(child_id)), None,
        )
        if child_id and matched_child is None:
            messages.error(request, "That learner is not linked to your parent account.")
            return redirect("portal_election_detail", election_id=election.id)
        selected_child = matched_child if child_id else (children[0] if children else None)
        ballot_student = selected_child
        can_vote = bool(
            selected_child
            and election.status == "live"
            and election.allow_parent_voting
        )
        blocked_reason = (
            "Parent voting is not enabled for this election."
            if selected_child and not election.allow_parent_voting
            else ("Voting opens when the election starts." if election.status == "upcoming"
                  else ("Voting has closed." if election.status == "ended" else ""))
        )
    elif role == "student":
        can_vote = election.status == "live"
        blocked_reason = (
            "Voting opens when the election starts." if election.status == "upcoming"
            else ("Voting has closed." if election.status == "ended" else "")
        )
    else:
        if election.election_type == "student":
            class_id = request.POST.get("class_id") or request.GET.get("class")
            selected_rep = next(
                (r for r in rep_classes if str(r.school_class_id) == str(class_id)),
                rep_classes[0] if rep_classes else None,
            )
            selected_class = selected_rep.school_class if selected_rep else None
            if selected_class:
                class_students = Student.objects.filter(
                    school=election.school, student_class=selected_class,
                ).order_by("name")
                student_id = request.POST.get("student_id") or request.GET.get("student")
                selected_student = class_students.filter(pk=student_id).first() if student_id else None
            ballot_student = selected_student
            can_vote = bool(
                selected_student and election.status == "live" and selected_class,
            )
            blocked_reason = (
                "Select a learner first." if not selected_student
                else ("Voting opens when the election starts." if election.status == "upcoming"
                      else ("Voting has closed." if election.status == "ended" else ""))
            )
        else:
            can_vote = election.status == "live"
            blocked_reason = (
                "Voting opens when the election starts." if election.status == "upcoming"
                else ("Voting has closed." if election.status == "ended" else "")
            )

    already_voted = ""
    if request.method == "POST":
        vote = None
        error = None
        if not can_vote:
            messages.error(request, blocked_reason or "Voting is not open right now.")
        else:
            if role == "teacher" and election.election_type == "staff":
                vote, error = cast_from_request(
                    request, election, voter=user, cast_by=user,
                    allow_update=False,
                )
            elif ballot_student is not None:
                vote, error = cast_from_request(
                    request, election, student=ballot_student, cast_by=user,
                    allow_update=False,
                )
            else:
                error = "Select a learner before casting a vote."
            if error == ALREADY_VOTED:
                already_voted = (request.POST.get("position") or "this position").strip()
            elif error:
                messages.error(request, error)
            else:
                messages.success(
                    request,
                    f"Vote recorded for {vote.candidate.name} ({vote.position}).",
                )

        url = reverse("portal_election_detail", args=[election.id])
        params = []
        if role == "parent" and selected_child:
            params.append(("child", selected_child.id))
        if role == "teacher" and selected_class:
            params.append(("class", selected_class.id))
        if role == "teacher" and selected_student:
            params.append(("student", selected_student.id))
        if already_voted:
            params.append(("already_voted", already_voted))
        if params:
            url += "?" + urlencode(params)
        return redirect(url)

    if ballot_student is not None:
        positions = ballot_positions(election, student=ballot_student)
    else:
        positions = ballot_positions(election, voter=user)
    positions = [
        row for row in positions
        if (row["candidates"] or row["total_votes"])
    ]

    ctx = _portal_ctx(user, {"school": election.school}, request)
    ctx.update({
        "page_title": election.title,
        "page_subtitle": "Student election" if election.election_type == "student" else "Staff election",
        "election": election,
        "positions": positions,
        "can_vote": can_vote,
        "blocked_reason": blocked_reason,
        "children": children,
        "selected_child": selected_child,
        "rep_classes": rep_classes,
        "selected_class": selected_class,
        "class_students": class_students,
        "selected_student": selected_student,
        "ballot_student": ballot_student,
        "is_teacher_portal": role == "teacher",
        "is_parent_portal": role == "parent",
        "role_label": ROLE_LABELS.get(role, ""),
        "back_url": reverse("portal_elections"),
        "already_voted": request.GET.get("already_voted", ""),
    })
    return render(request, "results/portal/election_detail.html", ctx)
