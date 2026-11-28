"""Write actions behind the workspace panels.

All handlers are tenant-scoped: they take the organisation from the request
(never from the form), resolve every referenced record through it, and record an
audit entry. Nothing here bypasses ``org_access`` — the workspace view has
already resolved the active membership before dispatch.
"""
from datetime import date

from django.contrib import messages
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_time

from modules.sports.models import (
    Certificate,
    Club,
    CoCurricularEvent,
    EquipmentItem,
    Facility,
    Match,
    SportTeam,
    TeamMember,
    Tournament,
)
from modules.sports.services import issue_certificates

from .permissions import WRITE_ROLES, may_write
from .services import record_audit


def _back(panel, **params):
    url = f"{reverse('edusport:workspace')}?panel={panel}"
    for name, value in params.items():
        if value not in (None, ""):
            url += f"&{name}={value}"
    return redirect(url)


def _teams(organisation):
    from .panels import scoped

    return scoped(SportTeam, organisation)


def create_team(request, organisation):
    name = (request.POST.get("name") or "").strip()[:120]
    sport = request.POST.get("sport") or "football"
    age_group = request.POST.get("age_group") or "open"
    gender = request.POST.get("gender") or "mixed"
    if not name:
        messages.error(request, "Give the team a name.")
        return _back("teams")
    school = organisation.school
    team, created = SportTeam.objects.get_or_create(
        school_id=school.pk if school else None, name=name,
        defaults={"sport": sport, "age_group": age_group, "gender": gender,
                  "organisation": organisation},
    )
    if not created:
        messages.info(request, f"{team.name} already exists.")
        return _back("team", team=team.pk)
    record_audit(organisation, request.user, "team.created", target=team, request=request,
                 detail={"name": team.name, "sport": team.sport})
    messages.success(request, f"{team.name} created.")
    return _back("team", team=team.pk)


def _next_student_id(school_id):
    from results.models import Student

    count = Student.objects.filter(school_id=school_id).count() + 1
    for _ in range(50):
        candidate = f"SPT-{count:04d}"
        if not Student.objects.filter(school_id=school_id, student_id=candidate).exists():
            return candidate
        count += 1
    return f"SPT-{timezone.now().timestamp():.0f}"


def add_athlete(request, organisation):
    """Register an athlete by name (typed) or reuse an existing learner."""
    from results.models import Student

    team_id = request.POST.get("team") or ""
    member_id = request.POST.get("member") or ""
    team = _teams(organisation).filter(pk=int(team_id)).first() if team_id.isdigit() else None
    if team is None:
        messages.error(request, "Choose a team for this athlete.")
        return _back("athletes")
    if team.school_id is None:
        messages.error(
            request,
            "Athlete records are learner records, so this team needs a linked school. "
            "Link one from Control Tower → the organisation → Linked school.",
        )
        return _back("athletes")

    position = request.POST.get("position") or "general"
    jersey = request.POST.get("jersey_number") or ""
    jersey = int(jersey) if jersey.isdigit() else None

    if member_id.isdigit():
        student = Student.objects.filter(school_id=team.school_id, pk=int(member_id)).first()
    else:
        name = (request.POST.get("name") or "").strip()[:255]
        student_code = (request.POST.get("student_id") or "").strip()[:30]
        if not name:
            messages.error(request, "Type the athlete's name or pick an existing learner.")
            return _back("athletes", team=team.pk)
        if student_code:
            student = Student.objects.filter(
                school_id=team.school_id, student_id=student_code).first()
        else:
            student = None
        if student is None:
            student = Student.objects.create(
                school_id=team.school_id,
                student_id=student_code or _next_student_id(team.school_id),
                name=name,
            )
            record_audit(organisation, request.user, "athlete.created", target=student,
                         request=request, detail={"name": name, "team": team.name})

    if student is None:
        messages.error(request, "That learner could not be found in this school.")
        return _back("athletes", team=team.pk)

    member, created = TeamMember.objects.get_or_create(
        team=team, student=student,
        defaults={"position": position, "jersey_number": jersey},
    )
    if not created:
        member.position = position
        if jersey is not None:
            member.jersey_number = jersey
        member.save(update_fields=["position", "jersey_number"])
        messages.info(request, f"{student.name} is already in {team.name}.")
    else:
        record_audit(organisation, request.user, "athlete.registered", target=member,
                     request=request, detail={"team": team.name, "athlete": student.name})
        messages.success(request, f"{student.name} added to {team.name}.")
    return _back("team", team=team.pk, tab="squad")


def create_fixture(request, organisation):
    raw_team = request.POST.get("team") or ""
    team = _teams(organisation).filter(pk=int(raw_team)).first() if raw_team.isdigit() else None
    opponent = (request.POST.get("opponent") or "").strip()[:120]
    raw_date = request.POST.get("date") or ""
    if team is None or not opponent:
        messages.error(request, "A fixture needs a team and an opponent.")
        return _back("fixtures")
    kick_off = parse_date(raw_date) or timezone.localdate()
    match = Match.objects.create(
        school_id=team.school_id, organisation=organisation, team=team,
        opponent=opponent, date=kick_off,
        time=parse_time(request.POST.get("time") or ""),
        venue=(request.POST.get("venue") or "").strip()[:120],
        match_type=request.POST.get("match_type") or "friendly",
    )
    record_audit(organisation, request.user, "fixture.created", target=match, request=request,
                 detail={"teams": f"{team.name} vs {opponent}", "date": str(kick_off)})
    messages.success(request, f"Fixture added: {team.name} vs {opponent}.")
    return _back("matchday", team=team.pk)


def record_result(request, organisation):
    """Mark a fixture completed with its score — the match sheet stays the source."""
    from .panels import scoped

    raw = request.POST.get("match") or ""
    match = scoped(Match, organisation).filter(pk=int(raw)).first() if raw.isdigit() else None
    if match is None:
        messages.error(request, "Choose a fixture from this organisation.")
        return _back("fixtures")
    home = (request.POST.get("home_score") or "").strip()
    away = (request.POST.get("away_score") or "").strip()
    if not (home.isdigit() and away.isdigit()):
        messages.error(request, "Enter both scores as whole numbers.")
        return _back("fixtures")
    match.home_score = int(home)
    match.away_score = int(away)
    match.status = "completed"
    match.save(update_fields=["home_score", "away_score", "status"])
    record_audit(organisation, request.user, "fixture.result_recorded", target=match,
                 request=request,
                 detail={"score": f"{home}-{away}", "opponent": match.opponent})
    messages.success(
        request,
        f"Result recorded: {match.team.name} {home}–{away} {match.opponent}.",
    )
    return _back("fixtures")


def create_competition(request, organisation):
    from modules.sports.registry import FORMATS, RULESET_VERSION, SPORTS

    name = (request.POST.get("name") or "").strip()[:160]
    school = organisation.school
    if not name:
        messages.error(request, "Give the competition a name.")
        return _back("tournaments")
    sport = request.POST.get("sport") or "football"
    if sport not in SPORTS:
        sport = "other"
    competition_format = request.POST.get("format") or "league"
    if competition_format not in dict(FORMATS):
        competition_format = "league"
    age_group = request.POST.get("age_group") or "open"
    gender = request.POST.get("gender") or "mixed"
    try:
        group_count = max(1, min(16, int(request.POST.get("group_count") or 2)))
        qualify = max(1, min(8, int(request.POST.get("qualify_per_group") or 2)))
    except ValueError:
        group_count, qualify = 2, 2
    tournament = Tournament.objects.create(
        school_id=school.pk if school else None, organisation=organisation, name=name,
        sport=sport, format=competition_format,
        start_date=parse_date(request.POST.get("start_date") or ""),
        season=(request.POST.get("season") or "").strip()[:20],
        age_group=age_group if age_group in dict(Tournament._meta.get_field("age_group").choices) else "open",
        gender=gender if gender in dict(Tournament._meta.get_field("gender").choices) else "mixed",
        group_count=group_count, qualify_per_group=qualify,
        venue=(request.POST.get("venue") or "").strip()[:120],
        ruleset_version=RULESET_VERSION,
    )
    record_audit(organisation, request.user, "competition.created", target=tournament,
                 request=request, detail={"name": name, "format": competition_format})
    messages.success(request, f"{name} created. Add participants, then generate the draw.")
    return _back("competition", competition=tournament.pk)


# =========================================================
# COMPETITION CENTRE ACTIONS
# =========================================================
def _competition(organisation, raw_id):
    from .panels import scoped

    if not (raw_id or "").isdigit():
        return None
    return scoped(Tournament, organisation).filter(pk=int(raw_id)).first()


def add_competition_entry(request, organisation):
    from modules.sports.models import TournamentEntry
    from modules.sports.services import tournament_entries

    tournament = _competition(organisation, request.POST.get("competition"))
    if tournament is None:
        messages.error(request, "Choose a competition in this workspace.")
        return _back("tournaments")
    team_id = request.POST.get("team") or ""
    team = None
    if team_id.isdigit():
        team = _teams(organisation).filter(pk=int(team_id)).first()
    name = (request.POST.get("name") or "").strip()[:120]
    if team is None and not name:
        messages.error(request, "Pick a team or type the visiting side's name.")
        return _back("competition", competition=tournament.pk)
    if team is not None:
        name = team.name
    existing = tournament_entries(tournament)
    if any(entry.name.lower() == name.lower() for entry in existing):
        messages.info(request, f"{name} is already in this competition.")
        return _back("competition", competition=tournament.pk)
    seed = request.POST.get("seed") or ""
    entry = TournamentEntry.objects.create(
        tournament=tournament, team=team, name=name,
        school_name=(request.POST.get("school_name") or "").strip()[:160]
        or (team.school.name if team and team.school_id else ""),
        seed=int(seed) if seed.isdigit() else None,
    )
    record_audit(organisation, request.user, "competition.entry_added", target=entry,
                 request=request, detail={"competition": tournament.name, "entry": entry.name})
    messages.success(request, f"{entry.name} entered into {tournament.name}.")
    return _back("competition", competition=tournament.pk)


def generate_competition_draw(request, organisation):
    from modules.sports.competition import CompetitionError, generate_draw

    tournament = _competition(organisation, request.POST.get("competition"))
    if tournament is None:
        messages.error(request, "Choose a competition in this workspace.")
        return _back("tournaments")
    try:
        created = generate_draw(tournament, request.user)
    except CompetitionError as error:
        messages.error(request, str(error))
        return _back("competition", competition=tournament.pk)
    record_audit(organisation, request.user, "competition.draw_generated",
                 target=tournament, request=request,
                 detail={"fixtures": created, "format": tournament.format})
    messages.success(request, f"Draw generated: {created} fixture(s) scheduled.")
    return _back("competition", competition=tournament.pk)


def record_competition_result(request, organisation):
    from modules.sports.competition import CompetitionError, record_result
    from modules.sports.models import TournamentMatch

    tournament = _competition(organisation, request.POST.get("competition"))
    raw_tie = request.POST.get("tie") or ""
    tie = (TournamentMatch.objects.filter(tournament=tournament, pk=int(raw_tie)).first()
           if tournament and raw_tie.isdigit() else None)
    if tie is None:
        messages.error(request, "That fixture does not belong to this competition.")
        return _back("tournaments")
    try:
        record_result(tie, request.POST.get("home_score"), request.POST.get("away_score"),
                      request.user, request.POST.get("note") or "")
    except CompetitionError as error:
        messages.error(request, str(error))
        return _back("competition", competition=tournament.pk)
    record_audit(organisation, request.user, "competition.result_submitted", target=tie,
                 request=request,
                 detail={"score": f"{tie.home_score}-{tie.away_score}",
                         "fixture": f"{tie.home_label} vs {tie.away_label}"})
    messages.success(request, "Result submitted for approval.")
    return _back("competition", competition=tournament.pk)


def approve_competition_result(request, organisation):
    from modules.sports.competition import CompetitionError, approve_result
    from modules.sports.models import TournamentMatch

    tournament = _competition(organisation, request.POST.get("competition"))
    raw_tie = request.POST.get("tie") or ""
    tie = (TournamentMatch.objects.filter(tournament=tournament, pk=int(raw_tie)).first()
           if tournament and raw_tie.isdigit() else None)
    if tie is None:
        messages.error(request, "That fixture does not belong to this competition.")
        return _back("tournaments")
    try:
        approve_result(tie, request.user)
    except CompetitionError as error:
        messages.error(request, str(error))
        return _back("competition", competition=tournament.pk)
    record_audit(organisation, request.user, "competition.result_approved", target=tie,
                 request=request,
                 detail={"score": f"{tie.home_score}-{tie.away_score}",
                         "fixture": f"{tie.home_label} vs {tie.away_label}"})
    messages.success(request, "Result approved — the standings have moved.")
    return _back("competition", competition=tournament.pk)


def advance_competition_groups(request, organisation):
    from modules.sports.competition import CompetitionError, advance_group_stage

    tournament = _competition(organisation, request.POST.get("competition"))
    if tournament is None:
        messages.error(request, "Choose a competition in this workspace.")
        return _back("tournaments")
    try:
        count = advance_group_stage(tournament, request.user)
    except CompetitionError as error:
        messages.error(request, str(error))
        return _back("competition", competition=tournament.pk)
    record_audit(organisation, request.user, "competition.knockout_drawn",
                 target=tournament, request=request, detail={"qualifiers": count})
    messages.success(request, f"Knockout drawn with {count} qualifiers.")
    return _back("competition", competition=tournament.pk)


def publish_competition(request, organisation):
    tournament = _competition(organisation, request.POST.get("competition"))
    if tournament is None:
        messages.error(request, "Choose a competition in this workspace.")
        return _back("tournaments")
    tournament.published = not tournament.published
    tournament.save(update_fields=["published"])
    record_audit(organisation, request.user, "competition.published", target=tournament,
                 request=request, detail={"published": tournament.published})
    messages.success(
        request,
        f"{tournament.name} is now {'published' if tournament.published else 'private'}.",
    )
    return _back("competition", competition=tournament.pk)


def create_event(request, organisation):
    title = (request.POST.get("title") or "").strip()[:200]
    school = organisation.school
    if not title:
        messages.error(request, "Give the event a name.")
        return _back("calendar")
    event = CoCurricularEvent.objects.create(
        school_id=school.pk if school else None, organisation=organisation, title=title,
        category=request.POST.get("category") or "sports",
        start_date=parse_date(request.POST.get("start_date") or "") or timezone.localdate(),
        venue=(request.POST.get("venue") or "").strip()[:120],
    )
    record_audit(organisation, request.user, "event.created", target=event,
                 request=request, detail={"title": title})
    messages.success(request, f"{title} added to the calendar.")
    return _back("calendar")


def create_facility(request, organisation):
    name = (request.POST.get("name") or "").strip()[:120]
    school = organisation.school
    if not name:
        messages.error(request, "Give the venue a name.")
        return _back("facilities")
    facility, created = Facility.objects.get_or_create(
        school_id=school.pk if school else None, name=name,
        defaults={"organisation": organisation,
                  "facility_type": request.POST.get("facility_type") or "field"},
    )
    if created:
        record_audit(organisation, request.user, "facility.created", target=facility,
                     request=request, detail={"name": name})
        messages.success(request, f"{name} added.")
    else:
        messages.info(request, f"{name} is already registered.")
    return _back("facilities")


def create_equipment(request, organisation):
    name = (request.POST.get("name") or "").strip()[:120]
    school = organisation.school
    if not name:
        messages.error(request, "Give the item a name.")
        return _back("equipment")
    quantity = request.POST.get("quantity") or "1"
    item = EquipmentItem.objects.create(
        school_id=school.pk if school else None, organisation=organisation, name=name,
        category=request.POST.get("category") or "equipment",
        quantity=int(quantity) if quantity.isdigit() else 1,
    )
    record_audit(organisation, request.user, "equipment.created", target=item,
                 request=request, detail={"name": name})
    messages.success(request, f"{name} added to the kit store.")
    return _back("equipment")


def _certificate(organisation, raw_id):
    """Resolve a certificate through the tenant scope, never by bare id."""
    from .panels import scoped

    raw_id = str(raw_id or "")
    if not raw_id.isdigit():
        return None
    return scoped(Certificate, organisation).filter(pk=int(raw_id)).first()


def _certificate_fields(request):
    """Parsed, validated values shared by issuing and editing."""
    category = request.POST.get("category") or "sports"
    cert_type = request.POST.get("certificate_type") or "participation"
    template = request.POST.get("template") or "institutional"
    return {
        "category": category if category in dict(Certificate.CATEGORY_CHOICES) else "sports",
        "certificate_type": (cert_type if cert_type in dict(Certificate.CERT_TYPE_CHOICES)
                             else "participation"),
        "template": template if template in dict(Certificate.TEMPLATE_CHOICES)
                    else "institutional",
        "title": (request.POST.get("title") or "").strip()[:200],
        "detail": (request.POST.get("detail") or "").strip()[:200],
        "citation": (request.POST.get("citation") or "").strip(),
        "signatory": (request.POST.get("signatory") or "").strip()[:120],
        "date": parse_date(request.POST.get("date") or "") or timezone.localdate(),
    }


def issue_certificate(request, organisation):
    """Issue one or more certificates to learners in this organisation's school."""
    from results.models import Student

    school = organisation.school
    if school is None:
        messages.error(
            request,
            "Link this organisation to a school before issuing certificates, "
            "because every certificate belongs to a learner.",
        )
        return _back("certificates")
    fields = _certificate_fields(request)
    if not fields["title"]:
        messages.error(request, "Choose or enter the activity the certificate is for.")
        return _back("certificates")
    student_ids = [sid for sid in request.POST.getlist("student_ids") if str(sid).isdigit()]
    students = list(Student.objects.filter(school=school, pk__in=student_ids))
    if not students:
        messages.error(request, "Select at least one learner from this school.")
        return _back("certificates")

    created, skipped = issue_certificates(
        school=school, students=students, issued_by=request.user, **fields,
    )
    if created:
        record_audit(
            organisation, request.user, "certificate.issued", target=created[0],
            request=request,
            detail={
                "count": len(created),
                "serials": ", ".join(cert.serial for cert in created[:8]),
                "title": fields["title"],
            },
        )
        suffix = (f" · {len(skipped)} already held this certificate and were skipped"
                  if skipped else "")
        messages.success(
            request,
            f"{len(created)} certificate{'s' if len(created) != 1 else ''} issued "
            f"for {fields['title']}{suffix}.",
        )
    else:
        messages.info(
            request,
            "Those learners already hold this certificate — nothing was duplicated.",
        )
    return _back("certificates")


def update_certificate(request, organisation):
    certificate = _certificate(organisation, request.POST.get("certificate_id"))
    if certificate is None:
        messages.error(request, "That certificate does not belong to this organisation.")
        return _back("certificates")
    fields = _certificate_fields(request)
    if not fields["title"]:
        messages.error(request, "A certificate needs an activity name.")
        return _back("certificates")
    for name, value in fields.items():
        setattr(certificate, name, value)
    certificate.save(update_fields=list(fields))
    record_audit(
        organisation, request.user, "certificate.updated", target=certificate,
        request=request,
        detail={"serial": certificate.serial, "title": certificate.title},
    )
    messages.success(request, f"Certificate {certificate.serial} updated.")
    return _back("certificates")


def revoke_certificate(request, organisation):
    certificate = _certificate(organisation, request.POST.get("certificate_id"))
    if certificate is None:
        messages.error(request, "That certificate does not belong to this organisation.")
        return _back("certificates")
    if certificate.is_revoked:
        messages.info(request, f"Certificate {certificate.serial} is already revoked.")
        return _back("certificates")
    certificate.revoked_at = timezone.now()
    certificate.revoked_by = request.user
    certificate.revoke_reason = (request.POST.get("reason") or "").strip()[:255]
    certificate.save(update_fields=["revoked_at", "revoked_by", "revoke_reason"])
    record_audit(
        organisation, request.user, "certificate.revoked", target=certificate,
        request=request,
        detail={"serial": certificate.serial, "reason": certificate.revoke_reason},
    )
    messages.success(request, f"Certificate {certificate.serial} revoked; its public verification now shows revoked.")
    return _back("certificates")


def restore_certificate(request, organisation):
    certificate = _certificate(organisation, request.POST.get("certificate_id"))
    if certificate is None:
        messages.error(request, "That certificate does not belong to this organisation.")
        return _back("certificates")
    if not certificate.is_revoked:
        messages.info(request, f"Certificate {certificate.serial} is already active.")
        return _back("certificates")
    certificate.revoked_at = None
    certificate.revoked_by = None
    certificate.revoke_reason = ""
    certificate.save(update_fields=["revoked_at", "revoked_by", "revoke_reason"])
    record_audit(
        organisation, request.user, "certificate.restored", target=certificate,
        request=request, detail={"serial": certificate.serial},
    )
    messages.success(request, f"Certificate {certificate.serial} restored.")
    return _back("certificates")


def delete_certificate(request, organisation):
    certificate = _certificate(organisation, request.POST.get("certificate_id"))
    if certificate is None:
        messages.error(request, "That certificate does not belong to this organisation.")
        return _back("certificates")
    serial = certificate.serial
    record_audit(
        organisation, request.user, "certificate.deleted", target=certificate,
        request=request, detail={"serial": serial, "title": certificate.title},
    )
    certificate.delete()
    messages.success(request, f"Certificate {serial} deleted from the register.")
    return _back("certificates")


def create_club(request, organisation):
    name = (request.POST.get("name") or "").strip()[:120]
    school = organisation.school
    if not name:
        messages.error(request, "Give the club a name.")
        return _back("clubs")
    club, created = Club.objects.get_or_create(
        school_id=school.pk if school else None, name=name,
        defaults={"club_type": request.POST.get("club_type") or "social",
                  "organisation": organisation,
                  "category": (request.POST.get("category") or "").strip()[:60]},
    )
    if created:
        record_audit(organisation, request.user, "club.created", target=club, request=request,
                     detail={"name": name})
        messages.success(request, f"{name} created.")
    else:
        messages.info(request, f"{name} already exists.")
    return _back("clubs")


ACTIONS = {
    "create_team": create_team,
    "add_athlete": add_athlete,
    "create_fixture": create_fixture,
    "create_competition": create_competition,
    "add_competition_entry": add_competition_entry,
    "generate_competition_draw": generate_competition_draw,
    "record_competition_result": record_competition_result,
    "approve_competition_result": approve_competition_result,
    "advance_competition_groups": advance_competition_groups,
    "publish_competition": publish_competition,
    "create_club": create_club,
    "record_result": record_result,
    "create_event": create_event,
    "create_facility": create_facility,
    "create_equipment": create_equipment,
    "issue_certificate": issue_certificate,
    "update_certificate": update_certificate,
    "revoke_certificate": revoke_certificate,
    "restore_certificate": restore_certificate,
    "delete_certificate": delete_certificate,
}


def handle_action(request, organisation):
    handler = ACTIONS.get(request.POST.get("action") or "")
    if handler is None:
        return None
    return handler(request, organisation)
