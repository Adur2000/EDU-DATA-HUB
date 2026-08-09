import calendar as cal_mod
import json
from datetime import date, timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from xhtml2pdf import pisa
from django.template.loader import render_to_string

from results.decorators import subscription_required
from results.models import School, Student, Teacher
from results.utils.school import get_school

from .models import (
    Certificate, Club, ClubActivity, ClubAttendance, ClubBudget, ClubMeeting, ClubMember,
    CoCurricularEvent, EquipmentCheckout, EquipmentItem, EventPhoto, EventRSVP, Facility,
    FacilityBooking, Match, MatchEvent, MatchLineup, ParentFeedback, ScoutReport, SportTeam,
    TeamMember, TeamPhoto, Tournament, TournamentAchievement, TournamentMatch,
)
from .services import build_knockout_bracket, generate_bracket_matches, notify, standings

SPORT_CHOICES = SportTeam._meta.get_field("sport").choices
AGE_GROUP_CHOICES = SportTeam._meta.get_field("age_group").choices
GENDER_CHOICES = SportTeam._meta.get_field("gender").choices
CLUB_TYPE_CHOICES = Club._meta.get_field("club_type").choices
MATCH_TYPE_CHOICES = Match._meta.get_field("match_type").choices
EVENT_CATEGORY_CHOICES = CoCurricularEvent._meta.get_field("category").choices


def sports_gate(view_func):
    return login_required(subscription_required(view_func))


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


# =========================================================
# DASHBOARD
# =========================================================
@sports_gate
def dashboard(request):
    school = school_for(request)
    today = timezone.localdate()
    upcoming = scoped(Match.objects.filter(date__gte=today, status__in=["scheduled", "live"]), school)
    teams = scoped(SportTeam.objects.all(), school)
    clubs = scoped(Club.objects.all(), school)
    students = _students(school)

    # Top scorers from match events
    top_scorers = (TeamMember.objects.filter(team__school=school, match_events__event_type="goal")
                   if school else TeamMember.objects.filter(match_events__event_type="goal"))
    top_scorers = top_scorers.annotate(goals=Count("match_events", filter=Q(match_events__event_type="goal")))\
        .order_by("-goals", "student__name")[:8]

    standing_rows = standings(teams.order_by("sport", "name")) if teams.exists() else []

    participation = 0
    if students.exists():
        involved = students.filter(
            Q(sports_memberships__status="active") | Q(club_memberships__status="active")
        ).distinct().count()
        participation = round(100 * involved / students.count())

    context = {
        "today": today,
        "teams_count": teams.count(),
        "teams_list": teams.order_by("name"),
        "players": TeamMember.objects.filter(team__school=school, status="active").count() if school else TeamMember.objects.filter(status="active").count(),
        "matches_count": scoped(Match.objects.all(), school).count(),
        "upcoming_matches": upcoming.order_by("date", "time")[:8],
        "live_count": upcoming.filter(status="live").count(),
        "clubs": clubs.count(),
        "club_members": ClubMember.objects.filter(club__school=school, status="active").count() if school else ClubMember.objects.filter(status="active").count(),
        "events_count": scoped(CoCurricularEvent.objects.filter(start_date__gte=today), school).count(),
        "top_scorers": top_scorers,
        "standings": standing_rows[:8],
        "participation": participation,
        "students_total": students.count(),
        "sport_choices": SPORT_CHOICES,
        "age_choices": AGE_GROUP_CHOICES,
        "gender_choices": GENDER_CHOICES,
        "club_type_choices": CLUB_TYPE_CHOICES,
        "match_type_choices": MATCH_TYPE_CHOICES,
        "event_categories": EVENT_CATEGORY_CHOICES,
        "students": students,
        "teachers": _teachers(school),
        "recent_achievements": (
            TournamentAchievement.objects.filter(tournament__school=school)[:6]
            if school else TournamentAchievement.objects.all()[:6]
        ),
    }
    return render(request, "sports/dashboard.html", context)


# =========================================================
# TEAMS
# =========================================================
@sports_gate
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
            else:
                coach_id = request.POST.get("coach_id")
                coach = Teacher.objects.filter(pk=coach_id).first() if coach_id else None
                SportTeam.objects.create(
                    school=school, name=name,
                    sport=request.POST.get("sport", "football"),
                    age_group=request.POST.get("age_group", "open"),
                    gender=request.POST.get("gender", "mixed"),
                    coach=coach,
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
    context = {
        "teams": team_list.order_by("sport", "name"),
        "sport_choices": SPORT_CHOICES, "age_choices": AGE_GROUP_CHOICES, "gender_choices": GENDER_CHOICES,
        "teachers": _teachers(school), "query": q, "selected_sport": sport,
    }
    return render(request, "sports/teams.html", context)


@sports_gate
def team_detail(request, team_id):
    school = school_for(request)
    team = get_object_or_404(SportTeam, pk=team_id) if school is None else get_object_or_404(SportTeam, pk=team_id, school=school)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "add_member":
            student = get_object_or_404(Student, pk=request.POST.get("student_id")) if school is None else get_object_or_404(Student, pk=request.POST.get("student_id"), school=school)
            jersey = request.POST.get("jersey_number") or None
            TeamMember.objects.get_or_create(
                team=team, student=student,
                defaults={"position": request.POST.get("position", "general"),
                          "jersey_number": int(jersey) if jersey and jersey.isdigit() else None,
                          "height_cm": request.POST.get("height_cm") or None,
                          "weight_kg": request.POST.get("weight_kg") or None,
                          "is_captain": request.POST.get("is_captain") == "on"},
            )
            messages.success(request, f"{student.name} added to the roster.")
        elif action == "upload_photo":
            image = request.FILES.get("image")
            if image:
                TeamPhoto.objects.create(team=team, image=image,
                                         caption=request.POST.get("caption", "").strip(),
                                         uploaded_by=request.user)
                messages.success(request, "Photo uploaded.")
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
    context = {
        "team": team, "members": members, "stats": stats,
        "matches": team.matches.select_related("tournament").order_by("-date"),
        "photos": team.photos.all(), "standings": standings([team]),
        "students": _students(school),
        "position_choices": TeamMember._meta.get_field("position").choices,
    }
    return render(request, "sports/team_detail.html", context)


# =========================================================
# MATCHES
# =========================================================
@sports_gate
def matches(request):
    school = school_for(request)
    if request.method == "POST":
        team = get_object_or_404(SportTeam, pk=request.POST.get("team_id")) if school is None else get_object_or_404(SportTeam, pk=request.POST.get("team_id"), school=school)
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
    else:
        qs = qs.all()
    context = {
        "matches": qs.order_by("date", "time"),
        "tab": tab, "today": today,
        "teams": scoped(SportTeam.objects.all(), school).order_by("name"),
        "match_type_choices": MATCH_TYPE_CHOICES,
    }
    return render(request, "sports/matches.html", context)


@sports_gate
def match_detail(request, match_id):
    school = school_for(request)
    match = get_object_or_404(Match, pk=match_id) if school is None else get_object_or_404(Match, pk=match_id, school=school)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "result":
            match.status = "completed"
            match.home_score = request.POST.get("home_score") or 0
            match.away_score = request.POST.get("away_score") or 0
            match.mom_id = request.POST.get("mom_id") or None
            match.save(update_fields=["status", "home_score", "away_score", "mom_id"])
            notify(request.user, match.school,
                   f"⚽ {match.team.name} {match.home_score} – {match.away_score} {match.opponent} ({match.date}).")
            messages.success(request, "Result recorded.")
        elif action == "live":
            match.status = "live"
            match.save(update_fields=["status"])
            messages.success(request, "Match marked as live — scores can be updated.")
        elif action == "lineup":
            member = get_object_or_404(TeamMember, pk=request.POST.get("member_id"))
            minutes = request.POST.get("minutes") or 0
            MatchLineup.objects.update_or_create(match=match, member=member,
                                                 defaults={"minutes_played": int(minutes) if str(minutes).isdigit() else 0})
            messages.success(request, "Lineup updated.")
        elif action == "event":
            member = get_object_or_404(TeamMember, pk=request.POST.get("member_id"))
            minute = request.POST.get("minute") or None
            MatchEvent.objects.create(match=match, member=member,
                                      event_type=request.POST.get("event_type", "goal"),
                                      minute=int(minute) if minute and minute.isdigit() else None,
                                      notes=request.POST.get("notes", "").strip())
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
@sports_gate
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
            else:
                patron = Teacher.objects.filter(pk=request.POST.get("patron_id")).first() if request.POST.get("patron_id") else None
                Club.objects.create(
                    school=school, name=name,
                    club_type=request.POST.get("club_type", "academic"),
                    category=request.POST.get("category", "").strip(),
                    description=request.POST.get("description", "").strip(),
                    patron_teacher=patron,
                    meeting_day=request.POST.get("meeting_day", "").strip(),
                    meeting_time=request.POST.get("meeting_time") or None,
                    meeting_venue=request.POST.get("meeting_venue", "").strip(),
                    capacity=int(request.POST.get("capacity") or 30),
                )
                messages.success(request, f"Club '{name}' created.")
        return redirect("module_sports:clubs")
    context = {
        "clubs": scoped(Club.objects.select_related("patron_teacher"), school).order_by("name"),
        "club_type_choices": CLUB_TYPE_CHOICES,
        "teachers": _teachers(school),
    }
    return render(request, "sports/clubs.html", context)


@sports_gate
def club_detail(request, club_id):
    school = school_for(request)
    club = get_object_or_404(Club, pk=club_id) if school is None else get_object_or_404(Club, pk=club_id, school=school)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "add_member":
            student = get_object_or_404(Student, pk=request.POST.get("student_id")) if school is None else get_object_or_404(Student, pk=request.POST.get("student_id"), school=school)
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
        elif action == "meeting":
            meeting = ClubMeeting.objects.create(
                club=club, date=request.POST.get("date") or timezone.localdate(),
                time=request.POST.get("time") or None, venue=request.POST.get("venue", "").strip(),
                agenda=request.POST.get("agenda", "").strip(),
            )
            # Auto-mark all current members present.
            for member in club.members.filter(status="active"):
                ClubAttendance.objects.get_or_create(meeting=meeting, student=member.student, defaults={"present": True})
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

    meetings = club.meetings.prefetch_related("attendance__student")
    context = {
        "club": club,
        "members": club.members.select_related("student").order_by("status", "student__name"),
        "meetings": meetings,
        "activities": club.activities.all(),
        "budget": club.budget.all(),
        "students": _students(school),
        "activity_type_choices": ClubActivity._meta.get_field("activity_type").choices,
    }
    return render(request, "sports/club_detail.html", context)


# =========================================================
# EVENTS CALENDAR
# =========================================================
@sports_gate
def events(request):
    school = school_for(request)
    if request.method == "POST":
        school = school_or_first(request)
        if not school:
            messages.error(request, "A school must be selected.")
        else:
            team = SportTeam.objects.filter(pk=request.POST.get("team_id")).first() if request.POST.get("team_id") else None
            club = Club.objects.filter(pk=request.POST.get("club_id")).first() if request.POST.get("club_id") else None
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

    # Central calendar: also surface sports matches and club meetings on the
    # same grid so the admin dashboard and the sports module show one calendar.
    matches = scoped(Match.objects.filter(date__year=year, date__month=month), school)
    meetings = ClubMeeting.objects.filter(date__year=year, date__month=month, club__school=school) \
        if school else ClubMeeting.objects.filter(date__year=year, date__month=month)

    # Build a calendar grid (weeks × days).
    first_weekday, days_in_month = cal_mod.monthrange(year, month)
    by_day = {}
    for event in month_events:
        by_day.setdefault(event.start_date.day, []).append(
            {"kind": "event", "id": event.id, "title": event.title,
             "category": event.category, "venue": event.venue})
    if not category or category == "sports":
        for match in matches:
            by_day.setdefault(match.date.day, []).append(
                {"kind": "match", "id": match.id, "title": f"⚽ {match.team.name} vs {match.opponent}",
                 "category": "sports", "venue": match.venue})
    if not category or category == "clubs":
        for meeting in meetings:
            by_day.setdefault(meeting.date.day, []).append(
                {"kind": "meeting", "id": meeting.id, "club_id": meeting.club_id,
                 "title": f"🎭 {meeting.club.name} meeting", "category": "clubs", "venue": meeting.venue})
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


@sports_gate
def event_detail(request, event_id):
    school = school_for(request)
    event = get_object_or_404(CoCurricularEvent, pk=event_id) if school is None else get_object_or_404(CoCurricularEvent, pk=event_id, school=school)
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
            student = get_object_or_404(Student, pk=request.POST.get("student_id")) if school is None else get_object_or_404(Student, pk=request.POST.get("student_id"), school=school)
            rsvp, _ = EventRSVP.objects.update_or_create(event=event, student=student,
                                                         defaults={"attending": request.POST.get("attending") == "on"})
            messages.success(request, f"RSVP recorded for {student.name}.")
        return redirect("module_sports:event_detail", event_id=event.id)
    context = {
        "event": event,
        "photos": event.photos.all(),
        "rsvps": event.rsvps.select_related("student"),
        "students": _students(school),
    }
    return render(request, "sports/event_detail.html", context)


# =========================================================
# TOURNAMENTS
# =========================================================
@sports_gate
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
                t = Tournament.objects.create(
                    school=school, name=name,
                    sport=request.POST.get("sport", "football"),
                    format=request.POST.get("format", "knockout"),
                    start_date=request.POST.get("start_date") or None,
                    end_date=request.POST.get("end_date") or None,
                )
                team_ids = request.POST.getlist("team_ids")
                t.teams.set(SportTeam.objects.filter(pk__in=team_ids, school=school))
                if t.format == "knockout":
                    generate_bracket_matches(t, request.user)
                messages.success(request, f"Tournament '{name}' created.")
        return redirect("module_sports:tournaments")
    tournaments_qs = scoped(Tournament.objects.prefetch_related("teams"), school)
    context = {
        "tournaments": tournaments_qs,
        "knockout_count": tournaments_qs.filter(format="knockout").count(),
        "league_count": tournaments_qs.filter(format="league").count(),
        "sport_choices": SPORT_CHOICES,
        "teams": scoped(SportTeam.objects.all(), school).order_by("name"),
    }
    return render(request, "sports/tournaments.html", context)


@sports_gate
def tournament_detail(request, tournament_id):
    school = school_for(request)
    tournament = get_object_or_404(Tournament, pk=tournament_id) if school is None else get_object_or_404(Tournament, pk=tournament_id, school=school)
    if request.method == "POST":
        action = request.POST.get("action")
        if action == "bracket":
            created = generate_bracket_matches(tournament, request.user)
            messages.success(request, f"Bracket generated with {created} first-round match(es).")
        elif action == "achievement":
            team = SportTeam.objects.filter(pk=request.POST.get("team_id")).first() if request.POST.get("team_id") else None
            student = Student.objects.filter(pk=request.POST.get("student_id")).first() if request.POST.get("student_id") else None
            TournamentAchievement.objects.create(
                tournament=tournament, team=team, student=student,
                placement=request.POST.get("placement", "champion"),
                award=request.POST.get("award", "").strip(),
                notes=request.POST.get("notes", "").strip(),
            )
            messages.success(request, "Achievement recorded.")
        elif action == "certificate":
            student = get_object_or_404(Student, pk=request.POST.get("student_id")) if school is None else get_object_or_404(Student, pk=request.POST.get("student_id"), school=school)
            Certificate.objects.create(
                school=tournament.school, student=student,
                certificate_type=request.POST.get("certificate_type", "participation"),
                title=tournament.name, detail=request.POST.get("detail", "").strip(),
                date=request.POST.get("date") or timezone.localdate(),
                issued_by=request.user,
            )
            messages.success(request, f"Certificate issued to {student.name}.")
        return redirect("module_sports:tournament_detail", tournament_id=tournament.id)

    bracket = []
    if tournament.format == "knockout":
        bracket = build_knockout_bracket(tournament)
    league_standings = standings(tournament.teams.all()) if tournament.format == "league" else []
    context = {
        "tournament": tournament,
        "bracket": bracket,
        "tournament_matches": tournament.tournament_matches.select_related("match__team").order_by("round", "position"),
        "league_standings": league_standings,
        "achievements": tournament.achievements.select_related("team", "student"),
        "certificates": Certificate.objects.filter(school=tournament.school, title=tournament.name)
        if school is None else Certificate.objects.filter(school=tournament.school, title=tournament.name),
        "students": _students(school),
        "teams": tournament.teams.all(),
        "placement_choices": TournamentAchievement._meta.get_field("placement").choices,
    }
    return render(request, "sports/tournament_detail.html", context)


# =========================================================
# EQUIPMENT & FACILITIES
# =========================================================
@sports_gate
def equipment(request):
    school = school_for(request)
    if request.method == "POST":
        school = school_or_first(request)
        action = request.POST.get("action")
        if action == "add_item":
            EquipmentItem.objects.create(
                school=school, name=request.POST.get("name", "").strip(),
                category=request.POST.get("category", "equipment"),
                quantity=int(request.POST.get("quantity") or 1),
                condition=request.POST.get("condition", "good"),
                notes=request.POST.get("notes", "").strip(),
            )
            messages.success(request, "Equipment item added.")
        elif action == "checkout":
            item = get_object_or_404(EquipmentItem, pk=request.POST.get("item_id")) if school is None else get_object_or_404(EquipmentItem, pk=request.POST.get("item_id"), school=school)
            student = Student.objects.filter(pk=request.POST.get("student_id")).first() if request.POST.get("student_id") else None
            EquipmentCheckout.objects.create(
                school=item.school, item=item, student=student,
                borrower_name=request.POST.get("borrower_name", "").strip(),
                quantity=int(request.POST.get("quantity") or 1),
                due_return=request.POST.get("due_return") or None,
            )
            messages.success(request, "Equipment checked out.")
        elif action == "return":
            checkout = get_object_or_404(EquipmentCheckout, pk=request.POST.get("checkout_id")) if school is None else get_object_or_404(EquipmentCheckout, pk=request.POST.get("checkout_id"), school=school)
            if checkout.status == "out":
                checkout.status = "returned"
                checkout.returned_at = timezone.now()
                checkout.save(update_fields=["status", "returned_at"])
                messages.success(request, "Equipment returned.")
        return redirect("module_sports:equipment")
    items_qs = scoped(EquipmentItem.objects.all(), school)
    available_total = sum(max(i.quantity - i.out_count, 0) for i in items_qs)
    context = {
        "items": items_qs,
        "available_total": available_total,
        "checkouts": scoped(EquipmentCheckout.objects.filter(status="out").select_related("item", "student"), school)[:30],
        "category_choices": EquipmentItem._meta.get_field("category").choices,
        "students": _students(school),
    }
    return render(request, "sports/equipment.html", context)


@sports_gate
def facilities(request):
    school = school_for(request)
    if request.method == "POST":
        school = school_or_first(request)
        action = request.POST.get("action")
        if action == "add_facility":
            Facility.objects.create(
                school=school, name=request.POST.get("name", "").strip(),
                facility_type=request.POST.get("facility_type", "field"),
                capacity=request.POST.get("capacity") or None,
                notes=request.POST.get("notes", "").strip(),
            )
            messages.success(request, "Facility added.")
        elif action == "toggle":
            facility = get_object_or_404(Facility, pk=request.POST.get("facility_id")) if school is None else get_object_or_404(Facility, pk=request.POST.get("facility_id"), school=school)
            facility.status = "available" if facility.status == "maintenance" else "maintenance"
            facility.save(update_fields=["status"])
            messages.success(request, "Facility status updated.")
        elif action == "book":
            facility = get_object_or_404(Facility, pk=request.POST.get("facility_id")) if school is None else get_object_or_404(Facility, pk=request.POST.get("facility_id"), school=school)
            FacilityBooking.objects.create(
                school=facility.school, facility=facility, booked_by=request.user,
                date=request.POST.get("date") or timezone.localdate(),
                start_time=request.POST.get("start_time") or None,
                end_time=request.POST.get("end_time") or None,
                purpose=request.POST.get("purpose", "").strip(),
            )
            messages.success(request, "Facility booked.")
        return redirect("module_sports:facilities")
    context = {
        "facilities": scoped(Facility.objects.all(), school),
        "bookings": scoped(FacilityBooking.objects.select_related("facility").filter(date__gte=timezone.localdate()), school).order_by("date", "start_time"),
        "facility_type_choices": Facility._meta.get_field("facility_type").choices,
    }
    return render(request, "sports/facilities.html", context)


# =========================================================
# SCOUTING & TALENT
# =========================================================
@sports_gate
def scouting(request):
    school = school_for(request)
    if request.method == "POST":
        student = get_object_or_404(Student, pk=request.POST.get("student_id")) if school is None else get_object_or_404(Student, pk=request.POST.get("student_id"), school=school)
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
# STUDENT & PARENT VIEWS
# =========================================================
def _student_profile(student, school):
    memberships = student.sports_memberships.select_related("team") if student else []
    team_ids = [m.team_id for m in memberships]
    matches = Match.objects.filter(team_id__in=team_ids).select_related("team") if team_ids else Match.objects.none()
    clubs = student.club_memberships.select_related("club") if student else []
    achievements = student.achievements.all() if student else []
    certificates = student.sports_certificates.all() if student else []
    reports = student.scout_reports.all() if student else []
    feedback = student.parent_feedback.all() if student else []
    return {
        "memberships": memberships, "matches": matches, "clubs": clubs,
        "achievements": achievements, "certificates": certificates,
        "reports": reports, "feedback": feedback,
    }


@sports_gate
def student_view(request):
    school = school_for(request)
    student = None
    student_id = request.GET.get("student_id")
    if student_id:
        student = get_object_or_404(Student, pk=student_id) if school is None else get_object_or_404(Student, pk=student_id, school=school)
    context = {"students": _students(school), "student": student, "today": timezone.localdate()}
    if student:
        context.update(_student_profile(student, school))
    return render(request, "sports/student.html", context)


@sports_gate
def parent_view(request):
    school = school_for(request)
    student = None
    student_id = request.GET.get("student_id") or request.POST.get("student_id")
    if request.method == "POST" and request.POST.get("action") == "feedback":
        student = get_object_or_404(Student, pk=request.POST.get("student_id")) if school is None else get_object_or_404(Student, pk=request.POST.get("student_id"), school=school)
        ParentFeedback.objects.create(
            school=student.school, student=student,
            sender_name=request.POST.get("sender_name", "").strip() or "Parent",
            message=request.POST.get("message", "").strip(),
            is_encouraging=request.POST.get("is_encouraging") == "on",
        )
        messages.success(request, "Message sent to the team — coaches will see it.")
        return redirect(f"{request.path}?student_id={student.id}")
    if student_id:
        student = get_object_or_404(Student, pk=student_id) if school is None else get_object_or_404(Student, pk=student_id, school=school)
    context = {"students": _students(school), "student": student, "today": timezone.localdate()}
    if student:
        context.update(_student_profile(student, school))
        context["photos"] = TeamPhoto.objects.filter(team_id__in=[m.team_id for m in student.sports_memberships.all()]) if student.sports_memberships.exists() else []
    return render(request, "sports/parent.html", context)


# =========================================================
# REPORTS, EXPORTS & CERTIFICATES
# =========================================================
@sports_gate
def reports(request):
    school = school_for(request)
    today = timezone.localdate()
    students = _students(school)
    involved = students.filter(
        Q(sports_memberships__status="active") | Q(club_memberships__status="active")
    ).distinct()
    participation = round(100 * involved.count() / students.count()) if students.exists() else 0

    team_counts = SportTeam.objects.filter(school=school).annotate(n=Count("members", filter=Q(members__status="active"))) if school else SportTeam.objects.annotate(n=Count("members", filter=Q(members__status="active")))
    club_counts = Club.objects.filter(school=school).annotate(n=Count("members", filter=Q(members__status="active"))) if school else Club.objects.annotate(n=Count("members", filter=Q(members__status="active")))
    top_scorers = (TeamMember.objects.filter(team__school=school, match_events__event_type="goal") if school
                   else TeamMember.objects.filter(match_events__event_type="goal"))
    top_scorers = top_scorers.annotate(goals=Count("match_events", filter=Q(match_events__event_type="goal"))).order_by("-goals")[:10]

    context = {
        "today": today, "school": school,
        "students_total": students.count(), "involved": involved.count(), "participation": participation,
        "team_counts": team_counts.order_by("-n"), "club_counts": club_counts.order_by("-n"),
        "top_scorers": top_scorers,
        "achievements": (
            TournamentAchievement.objects.select_related("tournament", "team", "student")
            .filter(tournament__school=school)[:25]
            if school else TournamentAchievement.objects.select_related("tournament", "team", "student")[:25]
        ),
        "club_achievements": ClubActivity.objects.filter(club__school=school, activity_type="achievement") if school else ClubActivity.objects.filter(activity_type="achievement"),
        "certificates": scoped(Certificate.objects.select_related("student"), school)[:25],
        "students": students,
    }
    return render(request, "sports/reports.html", context)


def _pdf_response(request, template, context, filename):
    html = render_to_string(template, context, request=request)
    response = HttpResponse(content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    pisa.CreatePDF(html, dest=response)
    return response


@sports_gate
def certificate_pdf(request, certificate_id):
    school = school_for(request)
    certificate = get_object_or_404(Certificate, pk=certificate_id) if school is None else get_object_or_404(Certificate, pk=certificate_id, school=school)
    context = {
        "certificate": certificate,
        "school": certificate.school,
        "issued_by": certificate.issued_by,
        "today": timezone.localdate(),
    }
    return _pdf_response(request, "sports/pdf/certificate.html", context,
                         f"certificate_{certificate.student.student_id}.pdf")


@sports_gate
def issue_certificate(request):
    school = school_for(request)
    if request.method == "POST":
        student = get_object_or_404(Student, pk=request.POST.get("student_id")) if school is None else get_object_or_404(Student, pk=request.POST.get("student_id"), school=school)
        cert = Certificate.objects.create(
            school=student.school, student=student,
            certificate_type=request.POST.get("certificate_type", "participation"),
            title=request.POST.get("title", "").strip(),
            detail=request.POST.get("detail", "").strip(),
            date=request.POST.get("date") or timezone.localdate(),
            issued_by=request.user,
        )
        messages.success(request, f"Certificate issued to {student.name}.")
        return redirect("module_sports:reports")
    return redirect("module_sports:reports")


@sports_gate
def participation_excel(request):
    school = school_for(request)
    students = _students(school)
    involved = students.filter(
        Q(sports_memberships__status="active") | Q(club_memberships__status="active")
    ).distinct()

    wb = Workbook()
    ws = wb.active
    ws.title = "Co-curricular participation"
    header_fill = PatternFill("solid", fgColor="15803D")
    header_font = Font(color="FFFFFF", bold=True)
    headers = ["Student ID", "Name", "Class", "Teams", "Clubs", "Involved"]
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")
    for row, student in enumerate(students.order_by("name"), 2):
        teams = ", ".join(m.team.name for m in student.sports_memberships.filter(status="active"))
        clubs = ", ".join(m.club.name for m in student.club_memberships.filter(status="active"))
        values = [student.student_id, student.name,
                  student.student_class.name if student.student_class else "",
                  teams, clubs, "Yes" if student in involved else "No"]
        for col, v in enumerate(values, 1):
            ws.cell(row=row, column=col, value=v)
    ws.auto_filter.ref = ws.dimensions
    for col, width in zip("ABCDEF", [16, 30, 14, 30, 30, 10]):
        ws.column_dimensions[col].width = width
    response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="co_curricular_participation.xlsx"'
    wb.save(response)
    return response
