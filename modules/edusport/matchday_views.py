"""Matchday Squad & Line-up Centre.

One page per fixture: available players on the left, the pitch in the centre,
player profile and squad actions on the right. Every mutation is validated
against the tenant, the team and the competition rules on the server — the
browser only ever sends a member id.
"""
from django.contrib import messages
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from modules.sports.matchday import (
    POSITION_LABELS,
    blocking_issues,
    eligibility_reasons,
    layout_for,
    publish_lineup,
    rules_for,
    season_stats,
    squad_for_match,
    warnings_for,
)
from modules.sports.models import Match, MatchSquadPlayer, TeamMember

from .access import access_denied, can_manage_organisation, org_access
from .permissions import member_can
from .panel_actions import may_write
from .panels import scoped
from .services import record_audit


def _builder_url(match, **params):
    url = reverse("edusport:matchday", args=[match.pk])
    query = "&".join(f"{k}={v}" for k, v in params.items() if v not in (None, ""))
    return f"{url}?{query}" if query else url


def _squad_slot_labels(squad):
    layout = layout_for(squad.formation)
    return {code: position for code, position, _x, _y in layout}


def _assign_slots(squad):
    """Re-seat the starting eleven into the current formation's slots."""
    from django.db import transaction

    layout = layout_for(squad.formation)
    codes = [code for code, _position, _x, _y in layout]
    with transaction.atomic():
        # Free every slot first: (squad, slot) is unique, so a swap would
        # otherwise collide with the row still holding the new code.
        squad.players.filter(role="xi").update(slot="")
        starters = list(squad.players.filter(role="xi").select_related("member"))
        starters.sort(key=lambda row: (row.member.position, row.member.jersey_number or 99))
        taken = set()
        for player in starters:
            for code in codes:
                if code in taken:
                    continue
                player.slot = code
                taken.add(code)
                player.save(update_fields=["slot"])
                break
    return starters


@org_access(feature="matches")
def matchday_centre(request, match_id):
    organisation = request.edusport_org
    if not member_can(organisation, request.edusport_membership, "matches",
                      is_staff=getattr(request.user, "is_superuser", False)):
        return access_denied(request, organisation, "access")
    match = scoped(Match, organisation).select_related(
        "team", "tournament").filter(pk=match_id).first()
    if match is None:
        raise get_object_or_404(
            Match.objects.none(), pk=match_id,
        )

    editable = may_write(request.edusport_membership,
                         getattr(request.user, "is_superuser", False))
    squad = squad_for_match(match, request.user)
    rules = rules_for(match)

    if request.method == "POST":
        if not editable:
            messages.error(request, "Your role can view this squad but not change it.")
            return redirect(_builder_url(match))
        return _handle_post(request, organisation, match, squad, rules)

    # --- read -------------------------------------------------------------
    search = (request.GET.get("q") or "").strip()
    position = (request.GET.get("position") or "").strip()
    sort = (request.GET.get("sort") or "").strip()
    hide_unavailable = request.GET.get("hide_unavailable") == "1"
    roster = (
        match.team.members.filter(status="active")
        .select_related("student")
        .order_by("jersey_number", "student__name")
    )
    if search:
        roster = roster.filter(
            Q(student__name__icontains=search) | Q(student__student_id__icontains=search))
    if position:
        roster = roster.filter(position=position)

    selected = {
        player.member_id: player
        for player in squad.players.select_related("member", "member__student")
    }
    stats = season_stats(match.team)
    warnings = warnings_for(squad, rules)

    layout = layout_for(squad.formation)
    markers = []
    for code, field_position, x, y in layout:
        player = next((row for row in selected.values()
                       if row.role == "xi" and row.slot == code), None)
        markers.append({
            "code": code, "position": field_position, "x": x, "y": y,
            "player": player,
        })

    starters = [row for row in selected.values() if row.role == "xi"]
    bench = sorted(
        (row for row in selected.values() if row.role == "sub"),
        key=lambda row: (row.member.position, row.member.jersey_number or 99),
    )

    # Selected player profile panel.
    profile = None
    player_id = (request.GET.get("player") or "").strip()
    if player_id.isdigit():
        member = match.team.members.filter(pk=int(player_id)).select_related(
            "student", "team").first()
        if member is not None:
            from modules.sports.matchday import player_history

            profile = {
                "member": member,
                "stats": stats.get(member.pk, {}),
                "history": player_history(member),
                "selected": selected.get(member.pk),
                "reasons": eligibility_reasons(member),
            }

    match_squad_state = {
        "squad": squad,
        "rules": rules,
        "editable": editable,
        "starters": starters,
        "bench": bench,
        "markers": markers,
        "warnings": warnings,
        "blocking": blocking_issues(squad, rules),
        "named": len(selected),
        "captain_id": squad.captain_id,
    }

    available = []
    for member in roster:
        plan = selected.get(member.pk)
        if hide_unavailable and plan and plan.availability != "available":
            continue
        available.append({"member": member, "stats": stats.get(member.pk, {}),
                          "selected": bool(plan), "plan": plan})
    sorters = {
        "appearances": lambda row: -row["stats"].get("appearances", 0),
        "minutes": lambda row: -row["stats"].get("minutes", 0),
        "goals": lambda row: -row["stats"].get("goals", 0),
        "name": lambda row: row["member"].student.name.lower(),
    }
    if sort in sorters:
        available.sort(key=sorters[sort])

    context = {
        "organisation": organisation,
        "branding": getattr(organisation, "branding", None),
        "match": match,
        "team": match.team,
        "month": timezone.localdate(),
        "available": available,
        "filters": {"q": search, "position": position, "sort": sort,
                    "hide_unavailable": hide_unavailable},
        "positions": POSITION_LABELS,
        "profile": profile,
        "md": match_squad_state,
        "is_platform_staff": getattr(request.user, "is_superuser", False),
        "can_manage": can_manage_organisation(
            request.user, organisation, request.edusport_membership),
        "builder_url": _builder_url(match),
    }
    return render(request, "edusport/matchday.html", context)


def _handle_post(request, organisation, match, squad, rules):
    action = request.POST.get("action") or ""
    team = match.team
    locked = squad.status == "locked"

    def member_from_post():
        raw = request.POST.get("member") or ""
        if not raw.isdigit():
            return None
        return team.members.filter(pk=int(raw)).first()

    if action in ("add_xi", "add_bench"):
        if locked:
            messages.error(request, "This squad is matchday-locked — unlock it before editing.")
            return redirect(_builder_url(match))
        member = member_from_post()
        if member is None:
            messages.error(request, "That player is not in this team's squad.")
            return redirect(_builder_url(match))
        role = "xi" if action == "add_xi" else "sub"
        slot = ""
        if role == "xi":
            used = set(
                squad.players.filter(role="xi").values_list("slot", flat=True))
            slot = next((code for code, *_rest in layout_for(squad.formation)
                         if code not in used), "")
            if not slot:
                messages.error(request, "The starting eleven is full — remove a player first.")
                return redirect(_builder_url(match))
        player, created = MatchSquadPlayer.objects.get_or_create(
            squad=squad, member=member, defaults={"role": role, "slot": slot},
        )
        if not created:
            player.role, player.slot = role, slot
            player.save(update_fields=["role", "slot"])
        if len(squad.players.all()) > rules.squad_size:
            messages.warning(
                request,
                f"{rules.squad_size} players is the competition limit — trim the squad "
                "before publishing.")
        record_audit(organisation, request.user, "squad.player_added", target=squad,
                     request=request, detail={"player": member.student.name, "role": role,
                                              "match": str(match)})
        messages.success(
            request,
            f"{member.student.name} added to the "
            f"{'starting eleven' if role == 'xi' else 'bench'}.")
        return redirect(_builder_url(match))

    if action == "remove":
        if locked:
            messages.error(request, "This squad is matchday-locked — unlock it before editing.")
            return redirect(_builder_url(match))
        member = member_from_post()
        removed = squad.players.filter(member=member).delete()[0] if member else 0
        if removed:
            if squad.captain_id == getattr(member, "pk", None):
                squad.captain = None
                squad.save(update_fields=["captain"])
            record_audit(organisation, request.user, "squad.player_removed", target=squad,
                         request=request,
                         detail={"player": member.student.name, "match": str(match)})
        return redirect(_builder_url(match))

    if action == "formation":
        if locked:
            messages.error(request, "This squad is matchday-locked.")
            return redirect(_builder_url(match))
        formation = request.POST.get("formation") or squad.formation
        if formation not in dict(squad._meta.get_field("formation").choices):
            messages.error(request, "Unknown formation.")
            return redirect(_builder_url(match))
        squad.formation = formation
        squad.updated_by = request.user
        squad.save(update_fields=["formation", "updated_by", "updated_at"])
        _assign_slots(squad)
        record_audit(organisation, request.user, "squad.formation_changed", target=squad,
                     request=request, detail={"formation": formation, "match": str(match)})
        messages.success(request, f"Formation set to {formation}.")
        return redirect(_builder_url(match))

    if action == "captain":
        member = member_from_post()
        if member is None or not squad.players.filter(member=member).exists():
            messages.error(request, "Pick a captain from the named squad.")
            return redirect(_builder_url(match))
        squad.captain = member
        squad.updated_by = request.user
        squad.save(update_fields=["captain", "updated_by", "updated_at"])
        record_audit(organisation, request.user, "squad.captain_changed", target=squad,
                     request=request, detail={"captain": member.student.name})
        messages.success(request, f"{member.student.name} is captain.")
        return redirect(_builder_url(match))

    if action == "availability":
        member = member_from_post()
        value = request.POST.get("availability") or "available"
        player = squad.players.filter(member=member).first() if member else None
        if player is None:
            messages.error(request, "Add the player to the squad first.")
            return redirect(_builder_url(match))
        valid = dict(MatchSquadPlayer._meta.get_field("availability").choices)
        if value not in valid:
            messages.error(request, "Unknown availability.")
            return redirect(_builder_url(match))
        player.availability = value
        player.note = (request.POST.get("note") or "")[:120]
        player.save(update_fields=["availability", "note"])
        messages.success(request, f"{member.student.name}: {valid[value]}.")
        return redirect(_builder_url(match, player=member.pk))

    if action == "unlock":
        if not (can_manage_organisation(request.user, organisation,
                                        request.edusport_membership)
                or getattr(request.user, "is_superuser", False)):
            messages.error(request, "Only an organisation administrator can unlock a locked squad.")
            return redirect(_builder_url(match))
        squad.status = "confirmed"
        squad.updated_by = request.user
        squad.save(update_fields=["status", "updated_by", "updated_at"])
        record_audit(organisation, request.user, "squad.unlocked", target=squad,
                     request=request, detail={"match": str(match)})
        messages.success(request, "Squad unlocked for edits.")
        return redirect(_builder_url(match))

    if action == "status":
        target = request.POST.get("status") or ""
        allowed = ["review", "confirmed", "draft"]
        if target not in allowed:
            messages.error(request, "Unknown squad status.")
            return redirect(_builder_url(match))
        if target == "confirmed":
            if rules.approval_required and not (
                can_manage_organisation(request.user, organisation,
                                        request.edusport_membership)
                or getattr(request.user, "is_superuser", False)
            ):
                messages.error(
                    request,
                    "This competition asks an administrator to approve squads — "
                    "mark it ready for review instead.",
                )
                return redirect(_builder_url(match))
            issues = blocking_issues(squad, rules)
            if issues:
                for issue in issues:
                    messages.error(request, issue)
                return redirect(_builder_url(match))
        squad.status = target
        squad.updated_by = request.user
        squad.save(update_fields=["status", "updated_by", "updated_at"])
        record_audit(organisation, request.user, f"squad.{target}", target=squad,
                     request=request, detail={"match": str(match)})
        messages.success(request, f"Squad marked {squad.get_status_display().lower()}.")
        return redirect(_builder_url(match))

    if action == "publish":
        issues = blocking_issues(squad, rules)
        if issues:
            for issue in issues:
                messages.error(request, issue)
            return redirect(_builder_url(match))
        publish_lineup(squad, request.user)
        record_audit(organisation, request.user, "squad.lineup_published", target=squad,
                     request=request,
                     detail={"match": str(match), "named": squad.players.count()})
        messages.success(request, "Official line-up published to the match record.")
        return redirect(_builder_url(match))

    messages.error(request, "Unknown action.")
    return redirect(_builder_url(match))
