import calendar as cal_mod
import io
import zipfile
from datetime import time, timedelta

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Count, F, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_time

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from xhtml2pdf import pisa

from results.models import School, Student, Teacher
from results.utils.school import get_school

from .access import (
    access_denied,
    children_for_user,
    is_manager,
    owns_student,
    sports_access,
    student_for_user,
)
from .models import (
    Certificate, Club, ClubActivity, ClubAttendance, ClubBudget, ClubMeeting, ClubMember,
    CoCurricularEvent, EquipmentCheckout, EquipmentItem, EventPhoto, EventRSVP, Facility,
    FacilityBooking, Match, MatchEvent, MatchLineup, ParentFeedback, ScoutReport, SportTeam,
    TeamMember, TeamPhoto, Tournament, TournamentAchievement, TournamentEntry, TournamentMatch,
)
from .services import (
    booking_conflicts,
    build_knockout_bracket,
    certificate_stats,
    generate_bracket_matches,
    issue_certificates,
    notify,
    overdue_checkouts,
    participation_stats,
    recent_form,
    standings,
    tournament_entries,
)

SPORT_CHOICES = SportTeam._meta.get_field("sport").choices
AGE_GROUP_CHOICES = SportTeam._meta.get_field("age_group").choices
GENDER_CHOICES = SportTeam._meta.get_field("gender").choices
CLUB_TYPE_CHOICES = Club._meta.get_field("club_type").choices
MATCH_TYPE_CHOICES = Match._meta.get_field("match_type").choices
EVENT_CATEGORY_CHOICES = CoCurricularEvent._meta.get_field("category").choices
CERT_TYPE_CHOICES = Certificate.CERT_TYPE_CHOICES
CERT_TEMPLATE_CHOICES = Certificate.TEMPLATE_CHOICES


# =========================================================
# SHARED HELPERS
# =========================================================
def school_for(request):
    return get_school(request.user)


def scoped(queryset, school):
    return queryset if school is None else queryset.filter(school=school)


def school_or_first(request):
    school = school_for(request)
    if not school and request.user.is_superuser:
        school = School.objects.first()
    return school


def _students(school):
    return Student.objects.filter(school=school).order_by("name") if school else Student.objects.all().order_by("name")


def _teachers(school):
    return Teacher.objects.filter(school=school).order_by("full_name") if school else Teacher.objects.all().order_by("full_name")


def _teacher_for(school, pk):
    """Teacher lookup scoped to the school (None when absent or cross-tenant)."""
    if not pk:
        return None
    return Teacher.objects.filter(pk=pk, school=school).first() if school else Teacher.objects.filter(pk=pk).first()


def _student_for(school, pk, required=False):
    if not pk:
        return None
    if school is None:
        return Student.objects.filter(pk=pk).first()
    if required:
        return get_object_or_404(Student, pk=pk, school=school)
    return Student.objects.filter(pk=pk, school=school).first()


def _page(request, queryset, per_page=20):
    return Paginator(queryset, per_page).get_page(request.GET.get("page"))


def _int_or_none(value):
    value = str(value or "").strip()
    return int(value) if value.isdigit() else None


def _parse_participants(raw):
    """Parse the "other schools taking part" textarea.

    One participant per line, either ``School | Team`` (pipe, dash or comma)
    or just a team name. Keeps entry creation forgiving for busy teachers.
    """
    rows = []
    for line in (raw or "").splitlines():
        line = line.strip().strip("-*•\t ")
        if not line:
            continue
        school_name, name = "", line
        for separator in ("|", ";", " — ", " - ", ","):
            if separator in line:
                school_name, name = line.split(separator, 1)
                break
        school_name = school_name.strip()
        name = name.strip() or school_name
        if name and (school_name, name) not in rows:
            rows.append((school_name, name))
    return rows


def _badge(status):
    return {
        "scheduled": "b-blue", "live": "b-red", "completed": "b-green",
        "cancelled": "b-gray", "available": "b-green", "maintenance": "b-yellow",
        "approved": "b-green", "pending": "b-yellow", "declined": "b-gray",
    }.get(status, "b-gray")


# =========================================================
# DASHBOARD
# =========================================================
@sports_access("can_access_sports")
def dashboard(request):
    school = school_for(request)
    today = timezone.localdate()
    teams = scoped(SportTeam.objects.select_related("coach"), school)
    clubs = scoped(Club.objects.select_related("patron_teacher"), school)
    students = _students(school)

    upcoming = scoped(
        Match.objects.filter(date__gte=today, status__in=["scheduled", "live"]).select_related(
            "team", "team__coach", "tournament"),
        school,
    ).order_by("date", "time")
    live_matches = scoped(
        Match.objects.filter(status="live").select_related("team").prefetch_related(
            "events__member__student"),
        school,
    )[:4]

    # --- Today's schedule: matches, club meetings, calendar events -------
    today_rows = []
    for match in upcoming.filter(date=today):
        today_rows.append({
            "time": match.time, "sport": match.team.get_sport_display(),
            "title": f"{match.team.name} vs {match.opponent}",
            "venue": match.venue or "Venue TBC",
            "coach": match.team.coach.full_name if match.team.coach else "—",
            "status": match.get_status_display(), "status_key": match.status,
            "url": reverse("module_sports:match_detail", args=[match.id]),
        })
    meeting_filter = {} if school is None else {"club__school": school}
    for meeting in ClubMeeting.objects.filter(date=today, **meeting_filter).select_related("club"):
        today_rows.append({
            "time": meeting.time, "sport": "Club", "title": f"{meeting.club.name} meeting",
            "venue": meeting.venue or meeting.club.meeting_venue or "Venue TBC",
            "coach": meeting.club.patron_teacher.full_name if meeting.club.patron_teacher else "—",
            "status": "Scheduled", "status_key": "scheduled",
            "url": reverse("module_sports:club_detail", args=[meeting.club_id]),
        })
    for event in scoped(CoCurricularEvent.objects.filter(start_date=today), school):
        today_rows.append({
            "time": None, "sport": event.get_category_display(), "title": event.title,
            "venue": event.venue or "Venue TBC", "coach": "—",
            "status": "All day", "status_key": "scheduled",
            "url": reverse("module_sports:event_detail", args=[event.id]),
        })
    today_rows.sort(key=lambda row: (row["time"] is None, row["time"] or time(0, 0)))

    standing_rows = []
    selected_sport = request.GET.get("sport", "").strip()
    standing_teams = teams
    if selected_sport:
        standing_teams = teams.filter(sport=selected_sport)
    if standing_teams.exists():
        standing_rows = standings(standing_teams)[:10]
        for row in standing_rows:
            row["form"] = recent_form(row["team"].completed_matches().order_by("date", "id"))

    top_scorers = (
        TeamMember.objects.filter(team__school=school, match_events__event_type="goal")
        if school else TeamMember.objects.filter(match_events__event_type="goal")
    ).annotate(goals=Count("id", filter=Q(match_events__event_type="goal"))).order_by("-goals", "student__name")[:8]
    top_assists = (
        TeamMember.objects.filter(team__school=school, match_events__event_type="assist")
        if school else TeamMember.objects.filter(match_events__event_type="assist")
    ).annotate(assists=Count("id", filter=Q(match_events__event_type="assist"))).order_by("-assists", "student__name")[:6]
    most_active = (
        TeamMember.objects.filter(team__school=school) if school else TeamMember.objects.all()
    ).annotate(apps=Count("appearances", distinct=True), minutes=Sum("appearances__minutes_played"))\
        .order_by("-apps", "-minutes")[:6]

    active_teams = teams.filter(is_active=True)
    active_clubs = clubs.filter(is_active=True)
    athletes = (TeamMember.objects.filter(team__school=school, status="active")
                if school else TeamMember.objects.filter(status="active"))

    stats = participation_stats(school)
    active_tournaments = scoped(
        Tournament.objects.filter(status__in=["draft", "active"]).prefetch_related("teams"), school
    ).order_by("-created_at")

    context = {
        "today": today,
        "teams_count": active_teams.count(),
        "teams_list": active_teams.order_by("name"),
        "players": athletes.values("student_id").distinct().count(),
        "matches_count": scoped(Match.objects.all(), school).count(),
        "upcoming_matches": upcoming[:8],
        "upcoming_fixtures": upcoming.select_related("tournament")[:8],
        "live_count": live_matches.count() if hasattr(live_matches, "count") else len(live_matches),
        "live_matches": live_matches,
        "clubs": active_clubs.count(),
        "club_members": ClubMember.objects.filter(club__school=school, status="active").count() if school
        else ClubMember.objects.filter(status="active").count(),
        "events_count": scoped(CoCurricularEvent.objects.filter(start_date__gte=today), school).count(),
        "top_scorers": top_scorers,
        "top_assists": top_assists,
        "most_active": most_active,
        "standings": standing_rows,
        "selected_sport": selected_sport,
        "participation": stats["rate"],
        "students_total": stats["students_total"],
        "students": students,
        "teachers": _teachers(school),
        "sport_choices": SPORT_CHOICES,
        "age_choices": AGE_GROUP_CHOICES,
        "gender_choices": GENDER_CHOICES,
        "club_type_choices": CLUB_TYPE_CHOICES,
        "match_type_choices": MATCH_TYPE_CHOICES,
        "event_categories": EVENT_CATEGORY_CHOICES,
        "today_rows": today_rows,
        "active_tournaments": active_tournaments,
        "overdue": overdue_checkouts(school)[:5],
        "certificate_count": certificate_stats(school)["total"],
        "recent_achievements": (
            TournamentAchievement.objects.filter(tournament__school=school).select_related(
                "tournament", "team", "student")[:6]
            if school else TournamentAchievement.objects.select_related(
                "tournament", "team", "student")[:6]
        ),
    }
    return render(request, "sports/dashboard.html", context)


# =========================================================
# TEAMS
# =========================================================
@sports_access("can_access_sports")
def teams(request):
    school = school_for(request)
    if request.method == "POST":
        school = school_or_first(request)
        if not school:
            messages.error(request, "A school must be selected.")
        else:
            name = request.POST.get("name", "").strip()
            if not name:
                messages.error(request, "Team name is required.")
            elif SportTeam.objects.filter(school=school, name__iexact=name).exists():
                messages.error(request, f"A team called '{name}' already exists.")
            else:
                SportTeam.objects.create(
                    school=school, name=name,
                    sport=request.POST.get("sport", "football"),
                    age_group=request.POST.get("age_group", "open"),
                    gender=request.POST.get("gender", "mixed"),
                    coach=_teacher_for(school, request.POST.get("coach_id")),
                    season=request.POST.get("season", "").strip() or "2026",
                    description=request.POST.get("description", "").strip(),
                )
                messages.success(request, f"Team '{name}' created.")
        return redirect("module_sports:teams")

    team_list = scoped(SportTeam.objects.select_related("coach"), school)
    q = request.GET.get("q", "").strip()
    sport = request.GET.get("sport", "").strip()
    if q:
        team_list = team_list.filter(name__icontains=q)
    if sport:
        team_list = team_list.filter(sport=sport)
    team_list = team_list.order_by("sport", "name")
    context = {
        "page_obj": _page(request, team_list),
        "sport_choices": SPORT_CHOICES, "age_choices": AGE_GROUP_CHOICES,
        "gender_choices": GENDER_CHOICES,
        "teachers": _teachers(school), "query": q, "selected_sport": sport,
    }
    return render(request, "sports/teams.html", context)


@sports_access("can_access_sports")
def team_detail(request, team_id):
    school = school_for(request)
    team = get_object_or_404(SportTeam, pk=team_id) if school is None else get_object_or_404(
        SportTeam, pk=team_id, school=school)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "add_member":
            student = _student_for(team.school, request.POST.get("student_id"), required=True)
            jersey = request.POST.get("jersey_number") or None
            member, created = TeamMember.objects.get_or_create(
                team=team, student=student,
                defaults={"position": request.POST.get("position", "general"),
                          "jersey_number": int(jersey) if jersey and str(jersey).isdigit() else None,
                          "height_cm": request.POST.get("height_cm") or None,
                          "weight_kg": request.POST.get("weight_kg") or None,
                          "is_captain": request.POST.get("is_captain") == "on"},
            )
            if created:
                messages.success(request, f"{student.name} added to the roster.")
            else:
                messages.info(request, f"{student.name} is already on this roster.")
            if member.is_captain:
                team.members.exclude(pk=member.pk).update(is_captain=False)
        elif action == "upload_photo":
            image = request.FILES.get("image")
            if image:
                TeamPhoto.objects.create(team=team, image=image,
                                         caption=request.POST.get("caption", "").strip(),
                                         uploaded_by=request.user)
                messages.success(request, "Photo uploaded.")
        elif action == "toggle_member":
            member = get_object_or_404(TeamMember, pk=request.POST.get("member_id"), team=team)
            member.status = "inactive" if member.status == "active" else "active"
            member.save(update_fields=["status"])
            messages.success(request, f"{member.student.name} marked {member.get_status_display().lower()}.")
        elif action == "set_captain":
            member = get_object_or_404(TeamMember, pk=request.POST.get("member_id"), team=team)
            team.members.update(is_captain=False)
            member.is_captain = True
            member.save(update_fields=["is_captain"])
            messages.success(request, f"{member.student.name} is now team captain.")
        return redirect("module_sports:team_detail", team_id=team.id)

    members = team.members.select_related("student").order_by("-is_captain", "student__name")
    stats = []
    for member in members:
        goals = member.match_events.filter(event_type="goal").count()
        assists = member.match_events.filter(event_type="assist").count()
        yellows = member.match_events.filter(event_type="yellow_card").count()
        reds = member.match_events.filter(event_type="red_card").count()
        appearances = member.appearances.count()
        minutes = member.appearances.aggregate(t=Sum("minutes_played"))["t"] or 0
        stats.append({"member": member, "goals": goals, "assists": assists, "yellows": yellows,
                      "reds": reds, "appearances": appearances, "minutes": minutes})
    matches = team.matches.select_related("tournament").order_by("-date")
    context = {
        "team": team, "members": members, "stats": stats,
        "matches": matches,
        "upcoming_matches": [m for m in matches if m.date >= timezone.localdate() and m.status in ("scheduled", "live")],
        "past_matches": [m for m in matches if m.status == "completed"],
        "photos": team.photos.all(), "standings": standings([team]),
        "form": recent_form(team.completed_matches().order_by("date", "id")),
        "achievements": TournamentAchievement.objects.filter(team=team).select_related("tournament"),
        "certificates": Certificate.objects.filter(school=team.school, title__icontains=team.name)[:10],
        "students": _students(team.school),
        "position_choices": TeamMember._meta.get_field("position").choices,
    }
    return render(request, "sports/team_detail.html", context)


# =========================================================
# MATCHES
# =========================================================
@sports_access("can_access_sports")
def matches(request):
    school = school_for(request)
    if request.method == "POST":
        school = school_or_first(request)
        team = get_object_or_404(SportTeam, pk=request.POST.get("team_id"), school=school)
        Match.objects.create(
            school=team.school, team=team,
            opponent=request.POST.get("opponent", "").strip() or "Opponent",
            date=request.POST.get("date") or timezone.localdate(),
            time=request.POST.get("time") or None,
            venue=request.POST.get("venue", "").strip(),
            match_type=request.POST.get("match_type", "friendly"),
            notes=request.POST.get("notes", "").strip(),
        )
        messages.success(request, "Match scheduled.")
        return redirect("module_sports:matches")
    today = timezone.localdate()
    tab = request.GET.get("tab", "upcoming")
    qs = scoped(Match.objects.select_related("team", "tournament"), school)
    if tab == "upcoming":
        qs = qs.filter(date__gte=today, status__in=["scheduled", "live"])
    elif tab == "completed":
        qs = qs.filter(status="completed")
    elif tab == "live":
        qs = qs.filter(status="live")
    sport = request.GET.get("sport", "").strip()
    if sport:
        qs = qs.filter(team__sport=sport)
    context = {
        "page_obj": _page(request, qs.order_by("date", "time"), 25),
        "tab": tab, "today": today,
        "teams": scoped(SportTeam.objects.all(), school).order_by("name"),
        "match_type_choices": MATCH_TYPE_CHOICES,
        "sport_choices": SPORT_CHOICES, "selected_sport": sport,
    }
    return render(request, "sports/matches.html", context)


@sports_access("can_access_sports")
def match_detail(request, match_id):
    school = school_for(request)
    match = get_object_or_404(Match, pk=match_id) if school is None else get_object_or_404(
        Match, pk=match_id, school=school)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "result":
            match.status = "completed"
            match.home_score = _int_or_none(request.POST.get("home_score")) or 0
            match.away_score = _int_or_none(request.POST.get("away_score")) or 0
            match.mom_id = request.POST.get("mom_id") or None
            match.save(update_fields=["status", "home_score", "away_score", "mom_id"])
            notify(request.user, match.school,
                   f"⚽ {match.team.name} {match.home_score} – {match.away_score} {match.opponent} ({match.date}).")
            messages.success(request, "Result recorded.")
        elif action == "live":
            match.status = "live"
            match.save(update_fields=["status"])
            messages.success(request, "Match marked as live — scores and events can be updated.")
        elif action == "lineup":
            member = get_object_or_404(TeamMember, pk=request.POST.get("member_id"), team=match.team)
            minutes = _int_or_none(request.POST.get("minutes")) or 0
            MatchLineup.objects.update_or_create(
                match=match, member=member, defaults={"minutes_played": minutes})
            messages.success(request, "Lineup updated.")
        elif action == "event":
            member = get_object_or_404(TeamMember, pk=request.POST.get("member_id"), team=match.team)
            MatchEvent.objects.create(
                match=match, member=member,
                event_type=request.POST.get("event_type", "goal"),
                minute=_int_or_none(request.POST.get("minute")),
                notes=request.POST.get("notes", "").strip(),
            )
            messages.success(request, "Match event recorded.")
        return redirect("module_sports:match_detail", match_id=match.id)
    context = {
        "match": match,
        "lineup": match.lineup.select_related("member__student"),
        "events": match.events.select_related("member__student").order_by("minute"),
        "members": match.team.members.filter(status="active").select_related("student"),
        "event_type_choices": MatchEvent._meta.get_field("event_type").choices,
    }
    return render(request, "sports/match_detail.html", context)


# =========================================================
# CLUBS
# =========================================================
@sports_access("can_access_sports")
def clubs(request):
    school = school_for(request)
    if request.method == "POST":
        school = school_or_first(request)
        if not school:
            messages.error(request, "A school must be selected.")
        else:
            name = request.POST.get("name", "").strip()
            if not name:
                messages.error(request, "Club name is required.")
            elif Club.objects.filter(school=school, name__iexact=name).exists():
                messages.error(request, f"A club called '{name}' already exists.")
            else:
                Club.objects.create(
                    school=school, name=name,
                    club_type=request.POST.get("club_type", "academic"),
                    category=request.POST.get("category", "").strip(),
                    description=request.POST.get("description", "").strip(),
                    patron_teacher=_teacher_for(school, request.POST.get("patron_id")),
                    meeting_day=request.POST.get("meeting_day", "").strip(),
                    meeting_time=request.POST.get("meeting_time") or None,
                    meeting_venue=request.POST.get("meeting_venue", "").strip(),
                    capacity=_int_or_none(request.POST.get("capacity")) or 30,
                )
                messages.success(request, f"Club '{name}' created.")
        return redirect("module_sports:clubs")
    club_list = scoped(Club.objects.select_related("patron_teacher"), school).order_by("name")
    q = request.GET.get("q", "").strip()
    if q:
        club_list = club_list.filter(name__icontains=q)
    context = {
        "page_obj": _page(request, club_list, 18),
        "club_type_choices": CLUB_TYPE_CHOICES,
        "teachers": _teachers(school),
        "query": q,
    }
    return render(request, "sports/clubs.html", context)


@sports_access("can_access_sports")
def club_detail(request, club_id):
    school = school_for(request)
    club = get_object_or_404(Club, pk=club_id) if school is None else get_object_or_404(
        Club, pk=club_id, school=school)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "add_member":
            student = _student_for(club.school, request.POST.get("student_id"), required=True)
            existing = ClubMember.objects.filter(club=club, student=student).first()
            if existing:
                messages.error(request, f"{student.name} is already a member.")
            elif club.member_count >= club.capacity:
                ClubMember.objects.get_or_create(club=club, student=student, defaults={"status": "waiting"})
                messages.warning(request, f"Club is full — {student.name} added to the waitlist.")
            else:
                ClubMember.objects.get_or_create(club=club, student=student,
                                                 defaults={"role": request.POST.get("role", "member")})
                messages.success(request, f"{student.name} joined {club.name}.")
        elif action == "approve_waitlist":
            member = get_object_or_404(ClubMember, pk=request.POST.get("member_id"), club=club)
            if club.member_count >= club.capacity:
                messages.warning(request, "Club is at capacity — increase the capacity first.")
            elif member.status == "waiting":
                member.status = "active"
                member.save(update_fields=["status"])
                messages.success(request, f"{member.student.name} moved from the waitlist to active members.")
        elif action == "meeting":
            meeting = ClubMeeting.objects.create(
                club=club, date=request.POST.get("date") or timezone.localdate(),
                time=request.POST.get("time") or None, venue=request.POST.get("venue", "").strip(),
                agenda=request.POST.get("agenda", "").strip(),
            )
            # Auto-mark all current members present.
            for member in club.members.filter(status="active"):
                ClubAttendance.objects.get_or_create(meeting=meeting, student=member.student,
                                                     defaults={"present": True})
            messages.success(request, "Meeting scheduled; members marked present by default.")
        elif action == "attendance":
            meeting = get_object_or_404(ClubMeeting, pk=request.POST.get("meeting_id"), club=club)
            present_ids = request.POST.getlist("present")
            for attendance in meeting.attendance.all():
                attendance.present = str(attendance.student_id) in present_ids
                attendance.save(update_fields=["present"])
            messages.success(request, "Attendance updated.")
        elif action == "activity":
            ClubActivity.objects.create(
                club=club, title=request.POST.get("title", "").strip(),
                activity_type=request.POST.get("activity_type", "event"),
                description=request.POST.get("description", "").strip(),
                outcome=request.POST.get("outcome", "").strip(),
                date=request.POST.get("date") or None,
            )
            messages.success(request, "Activity / achievement logged.")
        elif action == "budget":
            ClubBudget.objects.create(
                club=club, category=request.POST.get("category", "expense"),
                amount=request.POST.get("amount") or 0,
                description=request.POST.get("description", "").strip(),
                date=request.POST.get("date") or timezone.localdate(),
            )
            messages.success(request, "Budget entry recorded.")
        return redirect("module_sports:club_detail", club_id=club.id)

    members = club.members.select_related("student").order_by("status", "student__name")
    meetings = list(club.meetings.prefetch_related("attendance__student"))
    attended = sum(1 for m in meetings for a in m.attendance.all() if a.present)
    slots = sum(len(m.attendance.all()) for m in meetings)
    context = {
        "club": club,
        "today": timezone.localdate(),
        "members": members,
        "active_members": [m for m in members if m.status == "active"],
        "waiting_members": [m for m in members if m.status == "waiting"],
        "meetings": meetings,
        "next_meeting": next((m for m in meetings if m.date >= timezone.localdate()), None),
        "attendance_rate": round(100 * attended / slots) if slots else None,
        "activities": club.activities.all(),
        "budget": club.budget.all(),
        "students": _students(club.school),
        "activity_type_choices": ClubActivity._meta.get_field("activity_type").choices,
        "certificates": Certificate.objects.filter(
            school=club.school, category="clubs", title__icontains=club.name)[:10],
    }
    return render(request, "sports/club_detail.html", context)


# =========================================================
# EVENTS CALENDAR
# =========================================================
@sports_access("can_view_events", "can_access_sports")
def events(request):
    school = school_for(request)
    if request.method == "POST":
        school = school_or_first(request)
        if not school:
            messages.error(request, "A school must be selected.")
        else:
            team = SportTeam.objects.filter(pk=request.POST.get("team_id"), school=school).first() if request.POST.get("team_id") else None
            club = Club.objects.filter(pk=request.POST.get("club_id"), school=school).first() if request.POST.get("club_id") else None
            event = CoCurricularEvent.objects.create(
                school=school, title=request.POST.get("title", "").strip(),
                description=request.POST.get("description", "").strip(),
                category=request.POST.get("category", "sports"),
                start_date=request.POST.get("start_date") or timezone.localdate(),
                end_date=request.POST.get("end_date") or None,
                venue=request.POST.get("venue", "").strip(),
                team=team, club=club,
                rsvp_enabled=request.POST.get("rsvp_enabled") == "on",
                created_by=request.user,
            )
            notify(request.user, school,
                   f"📅 New event: {event.title} on {event.start_date}"
                   f"{(' at ' + event.venue) if event.venue else ''} — RSVP deadline approaching.")
            messages.success(request, "Event added to the calendar.")
        return redirect("module_sports:events")

    today = timezone.localdate()
    try:
        month = int(request.GET.get("month", today.month))
        year = int(request.GET.get("year", today.year))
    except ValueError:
        month, year = today.month, today.year
    month = max(1, min(12, month))
    if month == 12:
        next_month, next_year = 1, year + 1
    else:
        next_month, next_year = month + 1, year
    prev_month = 12 if month == 1 else month - 1
    prev_year = year - 1 if month == 1 else year

    month_events = scoped(CoCurricularEvent.objects.filter(start_date__year=year, start_date__month=month), school)
    category = request.GET.get("category", "").strip()
    if category:
        month_events = month_events.filter(category=category)

    # Build a calendar grid (weeks × days) from calendar events only. Sports
    # matches, club meetings, teams, tournaments etc. stay in the Sports &
    # Clubs module — the School Events Calendar shows just the calendar.
    first_weekday, days_in_month = cal_mod.monthrange(year, month)
    by_day = {}
    for event in month_events:
        by_day.setdefault(event.start_date.day, []).append(
            {"kind": "event", "id": event.id, "title": event.title,
             "category": event.category, "venue": event.venue})
    cells = []
    day = 1
    for _ in range(6):
        week = []
        for wd in range(7):
            if (wd < first_weekday and day == 1) or day > days_in_month:
                week.append(None)
            else:
                week.append({"day": day, "events": by_day.get(day, [])})
                day += 1
        cells.append(week)
        if day > days_in_month:
            break

    upcoming = scoped(CoCurricularEvent.objects.filter(start_date__gte=today), school).order_by("start_date")[:10]
    context = {
        "cells": cells, "month": month, "year": year,
        "month_name": cal_mod.month_name[month],
        "prev_month": prev_month, "prev_year": prev_year, "next_month": next_month, "next_year": next_year,
        "upcoming": upcoming, "today": today,
        "event_categories": EVENT_CATEGORY_CHOICES, "selected_category": category,
        "teams": scoped(SportTeam.objects.all(), school).order_by("name"),
        "clubs": scoped(Club.objects.all(), school).order_by("name"),
        "students": _students(school),
    }
    return render(request, "sports/events.html", context)


@sports_access("can_view_events", "can_access_sports")
def event_detail(request, event_id):
    school = school_for(request)
    event = get_object_or_404(CoCurricularEvent, pk=event_id) if school is None else get_object_or_404(
        CoCurricularEvent, pk=event_id, school=school)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "photo":
            image = request.FILES.get("image")
            if image:
                EventPhoto.objects.create(event=event, image=image,
                                          caption=request.POST.get("caption", "").strip(),
                                          uploaded_by=request.user)
                messages.success(request, "Photo added to the event archive.")
        elif action == "rsvp":
            student = _student_for(event.school, request.POST.get("student_id"), required=True)
            EventRSVP.objects.update_or_create(event=event, student=student,
                                               defaults={"attending": request.POST.get("attending") == "on"})
            messages.success(request, f"RSVP recorded for {student.name}.")
        return redirect("module_sports:event_detail", event_id=event.id)
    context = {
        "event": event,
        "photos": event.photos.all(),
        "rsvps": event.rsvps.select_related("student"),
        "students": _students(event.school),
    }
    return render(request, "sports/event_detail.html", context)


# =========================================================
# TOURNAMENTS
# =========================================================
@sports_access("can_access_sports")
def tournaments(request):
    school = school_for(request)
    if request.method == "POST":
        school = school_or_first(request)
        if not school:
            messages.error(request, "A school must be selected.")
        else:
            name = request.POST.get("name", "").strip()
            if not name:
                messages.error(request, "Tournament name is required.")
            else:
                tournament = Tournament.objects.create(
                    school=school, name=name,
                    sport=request.POST.get("sport", "football"),
                    format=request.POST.get("format", "knockout"),
                    start_date=request.POST.get("start_date") or None,
                    end_date=request.POST.get("end_date") or None,
                )
                team_ids = request.POST.getlist("team_ids")
                tournament.teams.set(SportTeam.objects.filter(pk__in=team_ids, school=school))
                for team in tournament.teams.select_related("school"):
                    TournamentEntry.objects.get_or_create(
                        tournament=tournament, team=team,
                        defaults={"name": team.name, "school_name": team.school.name},
                    )
                for school_name, entry_name in _parse_participants(
                        request.POST.get("external_entries", "")):
                    TournamentEntry.objects.get_or_create(
                        tournament=tournament, name=entry_name,
                        defaults={"school_name": school_name},
                    )
                if tournament.format == "knockout":
                    generate_bracket_matches(tournament, request.user)
                messages.success(request, f"Tournament '{name}' created.")
        return redirect("module_sports:tournaments")
    tournaments_qs = scoped(Tournament.objects.prefetch_related("teams", "entries"), school)
    status = request.GET.get("status", "").strip()
    if status:
        tournaments_qs = tournaments_qs.filter(status=status)
    context = {
        "page_obj": _page(request, tournaments_qs, 15),
        "knockout_count": tournaments_qs.filter(format="knockout").count(),
        "league_count": tournaments_qs.filter(format="league").count(),
        "sport_choices": SPORT_CHOICES,
        "teams": scoped(SportTeam.objects.all(), school).order_by("name"),
        "selected_status": status,
        "status_choices": Tournament._meta.get_field("status").choices,
    }
    return render(request, "sports/tournaments.html", context)


@sports_access("can_access_sports")
def tournament_detail(request, tournament_id):
    school = school_for(request)
    tournament = get_object_or_404(Tournament, pk=tournament_id) if school is None else get_object_or_404(
        Tournament, pk=tournament_id, school=school)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "bracket":
            created = generate_bracket_matches(tournament, request.user)
            if created:
                messages.success(request, f"Bracket generated with {created} first-round tie(s).")
            else:
                messages.info(request, "A bracket already exists (or fewer than two participants are entered) — nothing was regenerated.")
        elif action == "entry":
            entry_name = request.POST.get("name", "").strip()
            if not entry_name:
                messages.error(request, "Enter the visiting team's name.")
            elif TournamentEntry.objects.filter(tournament=tournament, name__iexact=entry_name).exists():
                messages.info(request, f"'{entry_name}' is already in this draw.")
            else:
                TournamentEntry.objects.create(
                    tournament=tournament, name=entry_name,
                    school_name=request.POST.get("school_name", "").strip(),
                    contact_name=request.POST.get("contact_name", "").strip(),
                    contact_phone=request.POST.get("contact_phone", "").strip(),
                )
                messages.success(request, f"{entry_name} added to the draw.")
        elif action == "delete_entry":
            entry = get_object_or_404(TournamentEntry, pk=request.POST.get("entry_id"), tournament=tournament)
            if tournament.tournament_matches.exists():
                messages.warning(request, "The draw is already generated — remove the participant before generating fixtures.")
            elif entry.team_id:
                messages.warning(request, "This is one of your own teams — remove it from the tournament team list instead.")
            else:
                entry.delete()
                messages.success(request, "Participant removed from the draw.")
        elif action == "tie_result":
            tie = get_object_or_404(TournamentMatch, pk=request.POST.get("tie_id"), tournament=tournament)
            if tie.match_id:
                messages.info(request, "Record that score from the match centre so player statistics stay accurate.")
            else:
                tie.home_score = _int_or_none(request.POST.get("home_score")) or 0
                tie.away_score = _int_or_none(request.POST.get("away_score")) or 0
                if tie.home_score > tie.away_score:
                    tie.winner_label = tie.home_name
                elif tie.away_score > tie.home_score:
                    tie.winner_label = tie.away_name
                else:
                    tie.winner_label = ""
                tie.save(update_fields=["home_score", "away_score", "winner_label"])
                messages.success(request, "Inter-school result recorded.")
        elif action == "achievement":
            team = tournament.teams.filter(pk=request.POST.get("team_id")).first() if request.POST.get("team_id") else None
            student = _student_for(tournament.school, request.POST.get("student_id"))
            TournamentAchievement.objects.create(
                tournament=tournament, team=team, student=student,
                placement=request.POST.get("placement", "champion"),
                award=request.POST.get("award", "").strip(),
                notes=request.POST.get("notes", "").strip(),
            )
            messages.success(request, "Achievement recorded.")
        elif action == "certificate":
            student = _student_for(tournament.school, request.POST.get("student_id"), required=True)
            created, skipped = issue_certificates(
                school=tournament.school, students=[student],
                certificate_type=request.POST.get("certificate_type", "participation"),
                title=tournament.name,
                detail=request.POST.get("detail", "").strip(),
                date=parse_date(request.POST.get("date", "")) or timezone.localdate(),
                category="sports",
                template="excellence" if tournament.sport != "other" else "institutional",
                issued_by=request.user,
            )
            if created:
                messages.success(request, f"Certificate {created[0].serial} issued to {student.name}.")
            else:
                messages.info(request, f"{student.name} already holds this certificate.")
        elif action == "status":
            tournament.status = request.POST.get("status", tournament.status)
            tournament.save(update_fields=["status"])
            messages.success(request, "Tournament status updated.")
        return redirect("module_sports:tournament_detail", tournament_id=tournament.id)

    bracket = build_knockout_bracket(tournament) if tournament.format == "knockout" else []
    entries = tournament_entries(tournament)
    tournament_matches = list(
        tournament.tournament_matches.select_related("match__team").order_by("round", "position")
    )
    rounds = {}
    for tm in tournament_matches:
        rounds.setdefault(tm.round, []).append(tm)
    league_standings = standings(tournament.teams.all()) if tournament.format == "league" else []
    for row in league_standings:
        row["form"] = recent_form(row["team"].completed_matches().order_by("date", "id"))
    context = {
        "tournament": tournament,
        "today": timezone.localdate(),
        "bracket": bracket,
        "rounds": sorted(rounds.items()),
        "tournament_matches": tournament_matches,
        "entries": entries,
        "home_entries": [e for e in entries if not e.is_external],
        "visiting_entries": [e for e in entries if e.is_external],
        "league_standings": league_standings,
        "finished_matches": [tm for tm in tournament_matches if tm.match_id and tm.match.status == "completed"],
        "upcoming_matches": [tm for tm in tournament_matches if not tm.match_id or tm.match.status != "completed"],
        "achievements": tournament.achievements.select_related("team", "student"),
        "certificates": Certificate.objects.filter(school=tournament.school, title=tournament.name),
        "students": _students(tournament.school),
        "teams": tournament.teams.all(),
        "placement_choices": TournamentAchievement._meta.get_field("placement").choices,
        "status_choices": Tournament._meta.get_field("status").choices,
        "cert_type_choices": CERT_TYPE_CHOICES,
    }
    return render(request, "sports/tournament_detail.html", context)


# =========================================================
# EQUIPMENT & FACILITIES
# =========================================================
@sports_access("can_access_sports")
def equipment(request):
    school = school_for(request)
    if request.method == "POST":
        school = school_or_first(request)
        action = request.POST.get("action")
        if action == "add_item":
            if not is_manager(request.user):
                return access_denied(request, "permission")
            EquipmentItem.objects.create(
                school=school, name=request.POST.get("name", "").strip(),
                category=request.POST.get("category", "equipment"),
                quantity=_int_or_none(request.POST.get("quantity")) or 1,
                condition=request.POST.get("condition", "good"),
                notes=request.POST.get("notes", "").strip(),
            )
            messages.success(request, "Equipment item added.")
        elif action == "checkout":
            item = get_object_or_404(EquipmentItem, pk=request.POST.get("item_id"), school=school)
            student = _student_for(item.school, request.POST.get("student_id"))
            quantity = _int_or_none(request.POST.get("quantity")) or 1
            if quantity > max(item.quantity - item.out_count, 0):
                messages.error(request, f"Only {max(item.quantity - item.out_count, 0)} of '{item.name}' available.")
            else:
                EquipmentCheckout.objects.create(
                    school=item.school, item=item, student=student,
                    borrower_name=request.POST.get("borrower_name", "").strip(),
                    quantity=quantity,
                    due_return=parse_date(request.POST.get("due_return", "")),
                )
                messages.success(request, "Equipment checked out.")
        elif action == "return":
            checkout = get_object_or_404(EquipmentCheckout, pk=request.POST.get("checkout_id"), school=school)
            if checkout.status == "out":
                checkout.status = "returned"
                checkout.returned_at = timezone.now()
                checkout.save(update_fields=["status", "returned_at"])
                messages.success(request, "Equipment returned.")
        return redirect("module_sports:equipment")

    items_qs = scoped(EquipmentItem.objects.all(), school)
    status = request.GET.get("status", "all")
    out_ids = set(
        EquipmentCheckout.objects.filter(status="out").values_list("item_id", flat=True)
    )
    if status == "out":
        items_qs = items_qs.filter(pk__in=out_ids)
    elif status == "available":
        items_qs = items_qs.exclude(pk__in=out_ids)
    elif status == "maintenance":
        items_qs = items_qs.filter(condition="poor")
    items = list(items_qs)
    context = {
        "items": items,
        "available_total": sum(max(i.quantity - i.out_count, 0) for i in items),
        "checkouts": scoped(EquipmentCheckout.objects.filter(status="out").select_related("item", "student"), school)[:40],
        "overdue": overdue_checkouts(school),
        "category_choices": EquipmentItem._meta.get_field("category").choices,
        "students": _students(school),
        "status": status,
        "today": timezone.localdate(),
    }
    return render(request, "sports/equipment.html", context)


@sports_access("can_access_sports")
def facilities(request):
    school = school_for(request)
    if request.method == "POST":
        school = school_or_first(request)
        action = request.POST.get("action")
        if action == "add_facility":
            if not is_manager(request.user):
                return access_denied(request, "permission")
            Facility.objects.create(
                school=school, name=request.POST.get("name", "").strip(),
                facility_type=request.POST.get("facility_type", "field"),
                capacity=_int_or_none(request.POST.get("capacity")),
                notes=request.POST.get("notes", "").strip(),
            )
            messages.success(request, "Facility added.")
        elif action == "toggle":
            if not is_manager(request.user):
                return access_denied(request, "permission")
            facility = get_object_or_404(Facility, pk=request.POST.get("facility_id"), school=school)
            facility.status = "available" if facility.status == "maintenance" else "maintenance"
            facility.save(update_fields=["status"])
            messages.success(request, "Facility status updated.")
        elif action == "book":
            facility = get_object_or_404(Facility, pk=request.POST.get("facility_id"), school=school)
            on_date = parse_date(request.POST.get("date", "")) or timezone.localdate()
            start = parse_time(request.POST.get("start_time", "") or "")
            end = parse_time(request.POST.get("end_time", "") or "")
            if start and end and end <= start:
                messages.error(request, "The end time must be after the start time.")
            elif facility.status == "maintenance":
                messages.error(request, f"{facility.name} is under maintenance and cannot be booked.")
            elif booking_conflicts(facility, on_date, start, end):
                messages.error(request, f"{facility.name} is already booked for that slot — choose another time.")
            else:
                FacilityBooking.objects.create(
                    school=facility.school, facility=facility, booked_by=request.user,
                    date=on_date, start_time=start, end_time=end,
                    purpose=request.POST.get("purpose", "").strip(),
                )
                messages.success(request, "Facility booked.")
        return redirect("module_sports:facilities")
    facilities_qs = scoped(Facility.objects.all(), school)
    bookings = scoped(
        FacilityBooking.objects.select_related("facility", "booked_by").filter(
            date__gte=timezone.localdate() - timedelta(days=1)),
        school,
    ).order_by("date", "start_time")
    context = {
        "facilities": facilities_qs,
        "bookings": bookings[:60],
        "facility_type_choices": Facility._meta.get_field("facility_type").choices,
        "today": timezone.localdate(),
    }
    return render(request, "sports/facilities.html", context)


# =========================================================
# SCOUTING & TALENT
# =========================================================
@sports_access("can_access_sports")
def scouting(request):
    school = school_for(request)
    if request.method == "POST":
        student = _student_for(school_or_first(request), request.POST.get("student_id"), required=True)
        ScoutReport.objects.create(
            school=student.school, student=student,
            sport=request.POST.get("sport", "football"),
            skills=request.POST.get("skills", "").strip(),
            strengths=request.POST.get("strengths", "").strip(),
            potential=request.POST.get("potential", "medium"),
            coach_comments=request.POST.get("coach_comments", "").strip(),
            consent_given=request.POST.get("consent_given") == "on",
            created_by=request.user,
        )
        messages.success(request, f"Scout report saved for {student.name}.")
        return redirect("module_sports:scouting")
    reports_qs = scoped(ScoutReport.objects.select_related("student"), school)
    context = {
        "reports": reports_qs,
        "high_potential": reports_qs.filter(potential="high").count(),
        "consent_count": reports_qs.filter(consent_given=True).count(),
        "students": _students(school),
        "sport_choices": SPORT_CHOICES,
        "potential_choices": ScoutReport._meta.get_field("potential").choices,
    }
    return render(request, "sports/scouting.html", context)


# =========================================================
# STUDENT & PARENT VIEWS (ownership enforced server-side)
# =========================================================
def _student_profile(student):
    """Every sports record for one learner (already school-scoped by caller)."""
    memberships = student.sports_memberships.select_related("team", "team__coach")
    team_ids = [m.team_id for m in memberships]
    team_members = TeamMember.objects.filter(student=student).select_related("team")
    matches = Match.objects.filter(Q(team_id__in=team_ids) | Q(team__members__student=student)).distinct() \
        if team_ids else Match.objects.none()
    clubs = student.club_memberships.select_related("club", "club__patron_teacher")
    meetings = ClubMeeting.objects.filter(club__members__student=student).distinct().order_by("date")
    attendance = ClubAttendance.objects.filter(student=student).select_related("meeting__club")
    attended = attendance.filter(present=True).count()
    total_attendance = attendance.count()
    goals = MatchEvent.objects.filter(member__student=student, event_type="goal").count()
    assists = MatchEvent.objects.filter(member__student=student, event_type="assist").count()
    minutes = MatchLineup.objects.filter(member__student=student).aggregate(t=Sum("minutes_played"))["t"] or 0
    appearances = MatchLineup.objects.filter(member__student=student).count()
    return {
        "memberships": memberships,
        "team_members": team_members,
        "matches": matches.select_related("team").order_by("date", "time"),
        "clubs": clubs,
        "meetings": meetings,
        "attendance": attendance,
        "attendance_rate": round(100 * attended / total_attendance) if total_attendance else None,
        "achievements": student.achievements.select_related("tournament", "team"),
        "certificates": student.sports_certificates.all(),
        "reports": student.scout_reports.all(),
        "feedback": student.parent_feedback.all(),
        "stats": {"goals": goals, "assists": assists, "appearances": appearances,
                  "minutes": minutes, "teams": memberships.count(), "clubs": clubs.count()},
        "events": CoCurricularEvent.objects.filter(
            school=student.school,
            start_date__gte=timezone.localdate() - timedelta(days=1),
        ).filter(Q(team_id__in=team_ids) | Q(club__members__student=student) | Q(team__isnull=True, club__isnull=True)).distinct().order_by("start_date")[:10]
        if team_ids else CoCurricularEvent.objects.filter(
            school=student.school, start_date__gte=timezone.localdate() - timedelta(days=1)
        ).order_by("start_date")[:10],
    }


@sports_access("can_access_sports", portal=("student", "parent"))
def student_view(request):
    user = request.user
    school = school_for(request)
    role = getattr(user, "role", "")

    if role == "student":
        student = student_for_user(user)
        if student is None:
            return access_denied(request, "permission")
        requested = _int_or_none(request.GET.get("student_id"))
        if requested and requested != student.pk:
            # Never confirm or reveal another learner's record.
            return access_denied(request, "permission")
        students = [student]
    elif role == "parent":
        students = children_for_user(user)
        requested = _int_or_none(request.GET.get("student_id"))
        student = next((c for c in students if c.pk == requested), None) if requested else (students[0] if students else None)
        if requested and student is None:
            # Never confirm whether another family's learner exists.
            return access_denied(request, "permission")
        if student is None:
            return access_denied(request, "permission")
    else:
        students = _students(school)
        requested = _int_or_none(request.GET.get("student_id"))
        student = None
        if requested:
            student = students.filter(pk=requested).first()
            if student is None:
                return access_denied(request, "permission")
        else:
            student = students.first()

    context = {
        "students": students,
        "student": student,
        "portal": role in ("student", "parent"),
        "is_parent_portal": role == "parent",
        "today": timezone.localdate(),
    }
    if student:
        context.update(_student_profile(student))
    return render(request, "sports/student.html", context)


@sports_access("can_access_sports", portal=("student", "parent"))
def parent_view(request):
    user = request.user
    school = school_for(request)
    role = getattr(user, "role", "")
    students = children_for_user(user) if role == "parent" else list(_students(school))

    if request.method == "POST" and request.POST.get("action") == "feedback":
        target = _int_or_none(request.POST.get("student_id"))
        student = next((c for c in students if c.pk == target), None)
        if student is None or (role == "parent" and not owns_student(user, student)):
            return access_denied(request, "permission")
        if role == "parent":
            sender = f"{user.get_full_name() or user.username}"[:120]
        else:
            sender = request.POST.get("sender_name", "").strip()[:120] or "Parent"
        ParentFeedback.objects.create(
            school=student.school, student=student,
            sender_name=sender,
            message=request.POST.get("message", "").strip(),
            is_encouraging=request.POST.get("is_encouraging") == "on",
        )
        notify(request.user, student.school, f"💬 New family message about {student.name}.")
        messages.success(request, "Message sent to the team — coaches will see it.")
        return redirect(f"{request.path}?student_id={student.id}")

    requested = _int_or_none(request.GET.get("student_id")) or _int_or_none(request.POST.get("student_id"))
    student = next((c for c in students if c.pk == requested), None) if requested else (students[0] if students else None)
    if requested and student is None:
        return access_denied(request, "permission")

    context = {
        "students": students,
        "student": student,
        "portal": role == "parent",
        "today": timezone.localdate(),
        "is_parent_portal": role == "parent",
    }
    if student:
        context.update(_student_profile(student))
        team_ids = list(student.sports_memberships.values_list("team_id", flat=True))
        context["photos"] = TeamPhoto.objects.filter(team_id__in=team_ids) if team_ids else []
    return render(request, "sports/parent.html", context)


# =========================================================
# SCHEDULE (unified, module-internal — the School Calendar stays separate)
# =========================================================
@sports_access("can_view_events", "can_access_sports")
def schedule(request):
    school = school_for(request)
    today = timezone.localdate()
    from_date = parse_date(request.GET.get("from", "")) or today
    to_date = parse_date(request.GET.get("to", "")) or from_date + timedelta(days=30)
    if to_date < from_date:
        from_date, to_date = to_date, from_date
    kind = request.GET.get("kind", "").strip()
    team_id = _int_or_none(request.GET.get("team_id"))
    club_id = _int_or_none(request.GET.get("club_id"))
    sport = request.GET.get("sport", "").strip()

    rows = []
    if kind in ("", "match"):
        match_qs = scoped(Match.objects.filter(date__range=(from_date, to_date)).select_related(
            "team", "team__coach", "tournament"), school)
        if team_id:
            match_qs = match_qs.filter(team_id=team_id)
        if sport:
            match_qs = match_qs.filter(team__sport=sport)
        for m in match_qs:
            rows.append({
                "date": m.date, "time": m.time, "kind": "Match",
                "title": f"{m.team.name} vs {m.opponent}",
                "subtitle": m.tournament.name if m.tournament else m.get_match_type_display(),
                "sport": m.team.get_sport_display(), "venue": m.venue,
                "coach": m.team.coach.full_name if m.team.coach else "",
                "status": m.get_status_display(), "badge": _badge(m.status),
                "url": reverse("module_sports:match_detail", args=[m.id]),
            })
    if kind in ("", "meeting"):
        meeting_qs = ClubMeeting.objects.filter(date__range=(from_date, to_date)).select_related(
            "club", "club__patron_teacher")
        if school is not None:
            meeting_qs = meeting_qs.filter(club__school=school)
        if club_id:
            meeting_qs = meeting_qs.filter(club_id=club_id)
        for meeting in meeting_qs:
            rows.append({
                "date": meeting.date, "time": meeting.time, "kind": "Club meeting",
                "title": f"{meeting.club.name} meeting",
                "subtitle": meeting.agenda or meeting.club.get_club_type_display(),
                "sport": "Club", "venue": meeting.venue or meeting.club.meeting_venue,
                "coach": meeting.club.patron_teacher.full_name if meeting.club.patron_teacher else "",
                "status": "Scheduled", "badge": "b-blue",
                "url": reverse("module_sports:club_detail", args=[meeting.club_id]),
            })
    if kind in ("", "event"):
        event_qs = scoped(CoCurricularEvent.objects.filter(start_date__range=(from_date, to_date)), school)
        if team_id:
            event_qs = event_qs.filter(team_id=team_id)
        if club_id:
            event_qs = event_qs.filter(club_id=club_id)
        for event in event_qs:
            rows.append({
                "date": event.start_date, "time": None, "kind": "Event",
                "title": event.title, "subtitle": event.get_category_display(),
                "sport": event.get_category_display(), "venue": event.venue,
                "coach": "", "status": "All day", "badge": "b-purple",
                "url": reverse("module_sports:event_detail", args=[event.id]),
            })
    if kind in ("", "tournament"):
        tournament_qs = scoped(Tournament.objects.filter(
            Q(start_date__range=(from_date, to_date)) | Q(end_date__range=(from_date, to_date))
        ), school)
        if sport:
            tournament_qs = tournament_qs.filter(sport=sport)
        for t in tournament_qs:
            rows.append({
                "date": t.start_date or from_date, "time": None, "kind": "Tournament",
                "title": t.name, "subtitle": f"{t.get_format_display()} · {t.get_status_display()}",
                "sport": t.get_sport_display(), "venue": "",
                "coach": "", "status": t.get_status_display(), "badge": "b-yellow",
                "url": reverse("module_sports:tournament_detail", args=[t.id]),
            })
    if kind in ("", "booking"):
        booking_qs = scoped(FacilityBooking.objects.filter(date__range=(from_date, to_date)).select_related(
            "facility", "booked_by"), school)
        for b in booking_qs:
            rows.append({
                "date": b.date, "time": b.start_time, "kind": "Facility",
                "title": f"{b.facility.name} — {b.purpose}",
                "subtitle": f"Booked by {b.booked_by.get_full_name() or b.booked_by.username}"
                if b.booked_by else "",
                "sport": b.facility.get_facility_type_display(), "venue": b.facility.name,
                "coach": "", "status": b.get_status_display(), "badge": _badge(b.status),
                "url": reverse("module_sports:facilities"),
            })
    rows.sort(key=lambda r: (r["date"], r["time"] or time(0, 0)))

    context = {
        "rows": rows, "today": today, "from_date": from_date, "to_date": to_date,
        "kind": kind, "team_id": team_id, "club_id": club_id, "sport": sport,
        "sport_choices": SPORT_CHOICES,
        "teams": scoped(SportTeam.objects.all(), school).order_by("name"),
        "clubs": scoped(Club.objects.all(), school).order_by("name"),
    }
    return render(request, "sports/schedule.html", context)


# =========================================================
# CERTIFICATION CENTRE
# =========================================================
@sports_access("can_access_sports")
def certification_centre(request):
    school = school_for(request)
    if request.method == "POST":
        action = request.POST.get("action", "issue")
        category = request.POST.get("category", "sports")
        certificate_type = request.POST.get("certificate_type", "participation")
        title = request.POST.get("title", "").strip()
        valid_types = {value for value, _ in CERT_TYPE_CHOICES}
        if action == "issue":
            if not school:
                messages.error(request, "Select a school before issuing certificates.")
                return redirect("module_sports:certification_centre")
            if not title:
                messages.error(request, "Choose or enter the activity the certificate is for.")
            elif certificate_type not in valid_types:
                messages.error(request, "That certificate type is not supported.")
            else:
                student_ids = request.POST.getlist("student_ids") or [request.POST.get("student_id")]
                students = Student.objects.filter(school=school, pk__in=[s for s in student_ids if s])
                if not students:
                    messages.error(request, "Select at least one student.")
                else:
                    created, skipped = issue_certificates(
                        school=school, students=students,
                        certificate_type=certificate_type,
                        title=title,
                        date=parse_date(request.POST.get("date", "")) or timezone.localdate(),
                        category=category,
                        detail=request.POST.get("detail", "").strip(),
                        citation=request.POST.get("citation", "").strip(),
                        signatory=request.POST.get("signatory", "").strip(),
                        template=request.POST.get("template", "institutional"),
                        issued_by=request.user,
                    )
                    if created:
                        notify(request.user, school,
                               f"🏆 {len(created)} certificate(s) issued for {title}.")
                        messages.success(
                            request,
                            f"{len(created)} certificate(s) issued"
                            + (f" · {len(skipped)} already held this certificate and were skipped." if skipped else "."),
                        )
                    else:
                        messages.info(request, "Those students already hold this certificate — nothing was duplicated.")
        return redirect("module_sports:certification_centre")

    certificates = scoped(Certificate.objects.select_related("student", "issued_by"), school)
    q = request.GET.get("q", "").strip()
    category = request.GET.get("category", "").strip()
    cert_type = request.GET.get("type", "").strip()
    if q:
        certificates = certificates.filter(
            Q(student__name__icontains=q) | Q(title__icontains=q) | Q(serial__icontains=q))
    if category:
        certificates = certificates.filter(category=category)
    if cert_type:
        certificates = certificates.filter(certificate_type=cert_type)

    activities = []
    for team in scoped(SportTeam.objects.all(), school).order_by("name"):
        activities.append({"label": f"Team · {team.name}", "value": team.name, "category": "sports"})
    for tournament in scoped(Tournament.objects.all(), school).order_by("name"):
        activities.append({"label": f"Tournament · {tournament.name}", "value": tournament.name, "category": "sports"})
    for event in scoped(CoCurricularEvent.objects.all(), school).order_by("-start_date")[:60]:
        activities.append({"label": f"Event · {event.title}", "value": event.title, "category": "sports"})
    for club in scoped(Club.objects.all(), school).order_by("name"):
        activities.append({"label": f"Club · {club.name}", "value": club.name, "category": "clubs"})
    club_activities = ClubActivity.objects.select_related("club")
    if school is not None:
        club_activities = club_activities.filter(club__school=school)
    for activity in club_activities.order_by("-date")[:60]:
        activities.append({"label": f"{activity.club.name} · {activity.title}", "value": activity.title, "category": "clubs"})

    context = {
        "page_obj": _page(request, certificates, 20),
        "stats": certificate_stats(school),
        "students": _students(school),
        "cert_type_choices": CERT_TYPE_CHOICES,
        "template_choices": CERT_TEMPLATE_CHOICES,
        "activities": activities,
        "query": q, "selected_category": category, "selected_type": cert_type,
        "today": timezone.localdate(),
        "can_issue": is_manager(request.user) or request.user.is_authenticated,
    }
    return render(request, "sports/certification_centre.html", context)


def _certificate_for_request(request, certificate_id):
    """Fetch a certificate and enforce ownership for portal accounts."""
    school = school_for(request)
    certificate = get_object_or_404(Certificate, pk=certificate_id) if school is None else get_object_or_404(
        Certificate, pk=certificate_id, school=school)
    if getattr(request.user, "role", "") in ("student", "parent") and not owns_student(request.user, certificate.student):
        return None
    return certificate


def certificate_design_context(certificate, request, pdf=False):
    """Everything both designs need — printeable artwork included.

    ``pdf`` only changes how a school logo is referenced: xhtml2pdf needs a
    filesystem path, the browser needs a URL. All decorative artwork is a
    PNG data-URI, so it renders the same in both.
    """
    from . import certart

    school = certificate.school
    serial = getattr(certificate, "serial", "") or ""
    try:
        verify_url = request.build_absolute_uri(
            reverse("module_sports:verify_certificate", args=[serial])
        )
    except Exception:
        verify_url = f"/modules/sports/verify/{serial}/"

    logo_src = ""
    try:
        if school and school.logo:
            logo_src = school.logo.path if pdf else school.logo.url
    except Exception:
        logo_src = ""

    return {
        "certificate": certificate,
        "school": school,
        "issued_by": certificate.issued_by,
        "signatory": certificate.signatory or (
            getattr(school, "head_teacher", "") if school else ""
        ),
        "today": timezone.localdate(),
        "request": request,
        "verify_url": verify_url,
        "qr_src": certart.qr_data_uri(verify_url, scale=6, border=2),
        "seal_src": certart.seal_data_uri(220),
        "trophy_src": certart.trophy_data_uri(),
        "crest_src": logo_src or certart.crest_data_uri(
            (school.name[:1] if school and school.name else "E")),
    }


@sports_access("can_access_sports", portal=("student", "parent"))
def certificate_pdf(request, certificate_id):
    certificate = _certificate_for_request(request, certificate_id)
    if certificate is None:
        return access_denied(request, "permission")
    template = ("sports/pdf/certificate_excellence.html"
                if certificate.template == "excellence" else "sports/pdf/certificate.html")
    return _pdf_response(request, template, certificate_design_context(certificate, request, pdf=True),
                         f"{certificate.serial or 'certificate'}.pdf")


@sports_access("can_access_sports")
def certificate_sample(request):
    """Design preview before anything is issued (no records written)."""
    from types import SimpleNamespace

    school = school_for(request)
    labels = dict(CERT_TYPE_CHOICES)
    template = request.GET.get("template", "institutional")
    cert_type = request.GET.get("certificate_type", "participation")
    category = request.GET.get("category", "sports")
    certificate = SimpleNamespace(
        serial="EDH-SPT-2026-000000",
        title=request.GET.get("title", "Inter-House Athletics 2026"),
        detail=request.GET.get("detail", "Champion · 4x100m relay"),
        citation=request.GET.get("citation", ""),
        signatory=request.GET.get("signatory", ""),
        template=template if template in dict(CERT_TEMPLATE_CHOICES) else "institutional",
        date=timezone.localdate(),
        category=category,
        certificate_type=cert_type,
        get_certificate_type_display=labels.get(cert_type, "Certificate of Participation"),
        get_category_display="Sports" if category != "clubs" else "Clubs & Societies",
        heading_top="SPORTS" if category != "clubs" else "CLUBS & SOCIETIES",
        heading_main=Certificate.HEADING_WORDS.get(cert_type, "ACHIEVEMENT"),
        is_participation=cert_type == "participation",
        student=SimpleNamespace(name=(_students(school).first().name if school and _students(school).exists()
                                      else "Amina Wanjiku")),
        school=school,
        issued_by=request.user,
    )
    context = certificate_design_context(certificate, request)
    context.update({"is_sample": True})
    return render(request, "sports/certificate_preview.html", context)


@sports_access("can_access_sports", portal=("student", "parent"))
def certificate_preview(request, certificate_id):
    certificate = _certificate_for_request(request, certificate_id)
    if certificate is None:
        return access_denied(request, "permission")
    return render(request, "sports/certificate_preview.html", certificate_design_context(certificate, request))


@sports_access("can_access_sports")
def certificate_bulk_pdf(request):
    school = school_for(request)
    ids = request.POST.getlist("certificate_ids") or request.GET.getlist("certificate_ids")
    certificates = scoped(Certificate.objects.select_related("student", "school", "issued_by"), school).filter(
        pk__in=[i for i in ids if str(i).isdigit()])[:200]
    if not certificates:
        messages.info(request, "Select at least one certificate to download.")
        return redirect("module_sports:certification_centre")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for certificate in certificates:
            template = ("sports/pdf/certificate_excellence.html"
                        if certificate.template == "excellence" else "sports/pdf/certificate.html")
            html = render_to_string(template, certificate_design_context(certificate, request, pdf=True), request=request)
            pdf = io.BytesIO()
            pisa.CreatePDF(html, dest=pdf)
            archive.writestr(f"{certificate.serial or certificate.id}.pdf", pdf.getvalue())
    response = HttpResponse(buffer.getvalue(), content_type="application/zip")
    response["Content-Disposition"] = 'attachment; filename="certificates.zip"'
    return response


def verify_certificate(request, serial):
    """Public, minimal verification — never exposes unrelated student data."""
    certificate = Certificate.objects.filter(serial__iexact=serial).select_related("school", "student").first()
    context = {"certificate": certificate, "queried_serial": serial}
    return render(request, "sports/verify_certificate.html", context,
                  status=200 if certificate else 404)


@sports_access("can_access_sports")
def issue_certificate(request):
    """Legacy single-certificate endpoint (kept for existing links)."""
    school = school_for(request)
    if request.method == "POST":
        student = _student_for(school_or_first(request), request.POST.get("student_id"), required=True)
        created, skipped = issue_certificates(
            school=student.school, students=[student],
            certificate_type=request.POST.get("certificate_type", "participation"),
            title=request.POST.get("title", "").strip(),
            detail=request.POST.get("detail", "").strip(),
            date=parse_date(request.POST.get("date", "")) or timezone.localdate(),
            category=request.POST.get("category", "sports"),
            issued_by=request.user,
        )
        if created:
            messages.success(request, f"Certificate {created[0].serial} issued to {student.name}.")
        else:
            messages.info(request, f"{student.name} already holds this certificate.")
        return redirect("module_sports:certification_centre")
    return redirect("module_sports:certification_centre")


# =========================================================
# CONTROL TOWER — platform adoption (aggregate only, no learner data)
# =========================================================
@sports_access("can_access_sports")
def platform_adoption(request):
    """CEO / superuser view of module adoption across every school."""
    from .access import is_platform_staff

    if not is_platform_staff(request.user):
        return access_denied(request, "permission")
    from .services import platform_adoption as adoption_stats

    rows, totals = adoption_stats()
    return render(request, "sports/platform_adoption.html", {
        "rows": rows, "totals": totals,
    })


# =========================================================
# REPORTS
# =========================================================
@sports_access("can_access_sports")
def reports(request):
    school = school_for(request)
    today = timezone.localdate()
    students = _students(school)
    involved_qs = students.filter(
        Q(sports_memberships__status="active") | Q(club_memberships__status="active")
    ).distinct()
    stats = participation_stats(school)

    team_counts = (
        SportTeam.objects.filter(school=school) if school else SportTeam.objects.all()
    ).annotate(n=Count("members", filter=Q(members__status="active")))
    club_counts = (
        Club.objects.filter(school=school) if school else Club.objects.all()
    ).annotate(n=Count("members", filter=Q(members__status="active")))
    top_scorers = (
        TeamMember.objects.filter(team__school=school, match_events__event_type="goal") if school
        else TeamMember.objects.filter(match_events__event_type="goal")
    )
    top_scorers = top_scorers.annotate(
        goals=Count("id", filter=Q(match_events__event_type="goal"))
    ).order_by("-goals")[:10]

    attendance = ClubAttendance.objects.filter(student__school=school) if school else ClubAttendance.objects.all()
    attendance_total = attendance.count()
    attendance_present = attendance.filter(present=True).count()

    equipment_total = (
        EquipmentItem.objects.filter(school=school) if school else EquipmentItem.objects.all()
    ).aggregate(q=Sum("quantity"))["q"] or 0
    equipment_out = (
        EquipmentCheckout.objects.filter(status="out", school=school) if school
        else EquipmentCheckout.objects.filter(status="out")
    ).aggregate(q=Sum("quantity"))["q"] or 0

    match_stats = (
        Match.objects.filter(school=school) if school else Match.objects.all()
    ).aggregate(
        played=Count("id", filter=Q(status="completed")),
        wins=Count("id", filter=Q(status="completed", home_score__gt=F("away_score"))),
        scheduled=Count("id", filter=Q(status="scheduled")),
    )

    sport_participation = list(
        TeamMember.objects.filter(team__school=school).values("team__sport").annotate(n=Count("id")).order_by("-n")
        if school else TeamMember.objects.values("team__sport").annotate(n=Count("id")).order_by("-n")
    )
    sport_labels = dict(SPORT_CHOICES)
    for row in sport_participation:
        row["label"] = sport_labels.get(row["team__sport"], row["team__sport"])

    context = {
        "today": today, "school": school,
        "students_total": stats["students_total"], "involved": stats["involved"],
        "participation": stats["rate"],
        "team_counts": team_counts.order_by("-n"), "club_counts": club_counts.order_by("-n"),
        "top_scorers": top_scorers,
        "sport_participation": sport_participation,
        "achievements": (
            TournamentAchievement.objects.select_related("tournament", "team", "student")
            .filter(tournament__school=school)[:25]
            if school else TournamentAchievement.objects.select_related(
                "tournament", "team", "student")[:25]
        ),
        "club_achievements": ClubActivity.objects.filter(club__school=school, activity_type="achievement")
        if school else ClubActivity.objects.filter(activity_type="achievement"),
        "certificates": scoped(Certificate.objects.select_related("student"), school)[:25],
        "certificate_stats": certificate_stats(school),
        "attendance_rate": round(100 * attendance_present / attendance_total) if attendance_total else None,
        "attendance_total": attendance_total,
        "equipment_total": equipment_total,
        "equipment_out": equipment_out,
        "equipment_overdue": overdue_checkouts(school).count(),
        "match_stats": match_stats,
        "students": students,
        "today_matches": scoped(Match.objects.filter(date=today), school).count(),
    }
    return render(request, "sports/reports.html", context)


def _pdf_response(request, template, context, filename):
    html = render_to_string(template, context, request=request)
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    pisa.CreatePDF(html, dest=response)
    return response


@sports_access("can_access_sports")
def participation_excel(request):
    school = school_for(request)
    students = _students(school)
    involved_ids = set(
        students.filter(
            Q(sports_memberships__status="active") | Q(club_memberships__status="active")
        ).values_list("id", flat=True)
    )

    wb = Workbook()
    ws = wb.active
    ws.title = "Co-curricular participation"
    header_fill = PatternFill("solid", fgColor="14532D")
    header_font = Font(color="FFFFFF", bold=True)
    headers = ["Student ID", "Name", "Class", "Teams", "Clubs", "Sports", "Involved"]
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    memberships = TeamMember.objects.filter(team__school=school).select_related("team", "student")
    by_student = {}
    for member in memberships:
        by_student.setdefault(member.student_id, []).append(member)

    for row, student in enumerate(students.order_by("name"), 2):
        rows = by_student.get(student.pk, [])
        teams = ", ".join(m.team.name for m in rows if m.status == "active")
        sports = ", ".join(sorted({m.team.get_sport_display() for m in rows if m.status == "active"}))
        clubs = ", ".join(m.club.name for m in student.club_memberships.filter(status="active"))
        values = [student.student_id, student.name,
                  student.student_class.name if student.student_class else "",
                  teams, clubs, sports, "Yes" if student.pk in involved_ids else "No"]
        for col, v in enumerate(values, 1):
            ws.cell(row=row, column=col, value=v)
    ws.auto_filter.ref = ws.dimensions
    for col, width in zip("ABCDEFG", [16, 30, 14, 30, 30, 24, 10]):
        ws.column_dimensions[col].width = width

    # Second sheet: certificates issued (audit-friendly register).
    ws2 = wb.create_sheet("Certificates")
    cert_headers = ["Serial", "Student", "Activity", "Type", "Category", "Date"]
    for col, h in enumerate(cert_headers, 1):
        cell = ws2.cell(row=1, column=col, value=h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")
    for row, cert in enumerate(
        scoped(Certificate.objects.select_related("student"), school).order_by("-date")[:2000], 2
    ):
        for col, v in enumerate(
            [cert.serial, cert.student.name, cert.title, cert.get_certificate_type_display(),
             cert.get_category_display(), cert.date.strftime("%d %b %Y")], 1
        ):
            ws2.cell(row=row, column=col, value=v)
    for col, width in zip("ABCDEF", [24, 30, 36, 30, 14, 14]):
        ws2.column_dimensions[col].width = width

    response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="co_curricular_participation.xlsx"'
    wb.save(response)
    return response
