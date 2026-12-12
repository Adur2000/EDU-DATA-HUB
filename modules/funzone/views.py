"""FunZone views: dashboard, invitations and server-authoritative games.

Live play uses short polling (every two seconds) rather than WebSockets:
the platform runs on WSGI (gunicorn/waitress) with no Channels or Redis, and
this feature must not change the deployment stack. Every rule, clock and
result is still decided on the server; the browser only sends a move.
"""
import time
from datetime import date, timedelta
from datetime import datetime, time as dtime

from django.contrib import messages
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from . import bot, games, morabaraba
from .models import Match, MatchMessage
from .permissions import (
    FUNZONE_SCHOOL_KEY,
    funzone_required,
    may_pick_school,
    staff_school,
    working_school,
)

GAME_CATALOGUE = [
    {
        "key": "chess", "name": "Morabaraba", "tagline": "African chess",
        "description": "The Southern African board game often called African chess. Place twelve cows, line up three for a mill, and take your colleague's cow. Live clocks and move history.",
        "modes": "Live duel", "category": "Strategy", "icon": "♞",
        "vs_computer": True,
    },
    {
        "key": "connect4", "name": "Connect Four", "tagline": "Quick and friendly",
        "description": "Drop discs, build a line of four and settle a friendly score in minutes.",
        "modes": "Live duel", "category": "Puzzle", "icon": "◉",
        "vs_computer": True,
    },
    {
        "key": "quiz", "name": "Staff Quiz Duel", "tagline": "Five rounds",
        "description": "Five general-knowledge questions, the same set for both players. Most correct answers wins.",
        "modes": "Live duel", "category": "Knowledge", "icon": "?",
        "vs_computer": True,
    },
    {
        "key": "word", "name": "Daily Word", "tagline": "One puzzle a day",
        "description": "Guess the five-letter word in six tries. A quiet minute for yourself, with a school streak.",
        "modes": "Solo daily", "category": "Word", "icon": "A",
        "vs_computer": False,
    },
]
GAME_LABELS = {g["key"]: g["name"] for g in GAME_CATALOGUE}
#: The games a member can also play against the computer.
PLAYABLE_WITH_COLLEAGUE = {g["key"] for g in GAME_CATALOGUE if g["vs_computer"]}
DEFAULT_CHESS_SECONDS = 600
STAFF_ROLES = ("ceo", "super_admin", "group_admin", "admin", "teacher", "staff")


# ── small helpers ────────────────────────────────────────────────────────────
def _school(request):
    """The school this request works in, cached for the request.

    A Control Tower login has no school, so its session campus is used.
    """
    if not hasattr(request, "funzone_school"):
        request.funzone_school = working_school(request)
    return request.funzone_school


def _display_name(user):
    return user.get_full_name().strip() or user.username


def _initials(user):
    parts = _display_name(user).split()
    return "".join(p[0] for p in parts[:2]).upper() if parts else "?"


def notify(user, title, body, url=""):
    """Reuse the platform's in-app notification feed (Communication app)."""
    if user is None:
        return
    try:
        from modules.communication.models import Notification
        Notification.objects.create(
            school=user.school, user=user, title=title[:255],
            body=body[:2000], notification_type="info",
            action_url=url[:500])
    except Exception:  # notifications must never break play
        pass


def _online(user):
    last = getattr(user, "last_activity", None)
    return bool(last and timezone.now() - last <= timedelta(minutes=10))


def _colleagues(school, exclude=None):
    from django.contrib.auth import get_user_model
    qs = get_user_model().objects.filter(
        school=school, is_active=True,
        role__in=[r for r in STAFF_ROLES if r not in ("ceo", "super_admin")])
    if exclude is not None:
        qs = qs.exclude(pk=exclude.pk)
    return qs.order_by("first_name", "last_name", "username")


def _match_queryset(request):
    return Match.objects.filter(school=_school(request)).select_related(
        "creator", "opponent", "winner")


def _group_school_ids(request):
    """Campuses of the caller's own school group (empty for a campus login)."""
    return {s.pk for s in (getattr(request, "group_campuses", None) or [])}


def _adopt_school(request, school):
    """Keep one campus context across FunZone pages.

    A group login (head office, group accountant, store or chef) can switch
    campuses, so a challenge created in one campus would otherwise 404 after
    the switcher or the session pointed at another. Opening a match of the
    group moves the working campus to that match for the rest of the request
    and for the next ones. A campus outside the group is never adopted.
    """
    if school is None or getattr(request.user, "school_id", None) == school.pk:
        return
    if school.pk not in _group_school_ids(request):
        return
    request.user.school = school
    request.user.school_id = school.pk
    try:
        from results.group_access import CAMPUS_SESSION_KEY
        request.session[CAMPUS_SESSION_KEY] = school.pk
    except Exception:
        pass


def _my_matches(request):
    user = request.user
    return _match_queryset(request).filter(
        Q(creator=user) | Q(opponent=user))


def _get_match(request, pk):
    school_pks = _group_school_ids(request)
    current = _school(request)
    if current is not None:
        school_pks.add(current.pk)
    match = get_object_or_404(
        Match.objects.filter(school_id__in=school_pks).select_related(
            "school", "creator", "opponent", "winner", "turn"),
        pk=pk)
    if not match.is_player(request.user):
        raise PermissionDeniedMatch
    _adopt_school(request, match.school)
    return match


class PermissionDeniedMatch(Exception):
    pass


def _finish(match, winner, reason):
    match.status = "finished"
    match.winner = winner
    match.result = reason
    match.finished_at = timezone.now()
    match.turn = None
    match.save()
    loser = match.other_player(winner) if winner else None
    if loser is not None:
        notify(loser, "Game completed",
               f"{_display_name(winner)} won your {match.get_game_display()} match by {reason}.",
               reverse("funzone:play", args=[match.pk]))
    return match


def _clock_tick(match):
    """Finish a Morabaraba game whose side to move ran out of time."""
    if match.game != "chess" or match.status != "active" or match.vs_computer:
        return False
    state = match.state or {}
    tick_at = state.get("tick_at")
    side = state.get("turn")
    if not tick_at or side not in ("w", "b"):
        return False
    try:
        last = datetime.fromisoformat(tick_at)
    except (TypeError, ValueError):
        return False
    if timezone.is_naive(last):
        last = timezone.make_aware(last, timezone.get_current_timezone())
    left = state.get("clocks", {}).get(side, 0) - (
        timezone.now() - last).total_seconds()
    if left > 0:
        return False
    # Store the empty clock, so both players see 0:00 after the game.
    clocks = dict(state.get("clocks") or {})
    clocks[side] = 0
    state["clocks"] = clocks
    match.state = state
    winner = match.opponent if side == "w" else match.creator
    _finish(match, winner, "timeout")
    return True


def _clock_status(match):
    state = match.state or {}
    clocks = dict(state.get("clocks") or {})
    tick_at = state.get("tick_at")
    side = state.get("turn")
    if match.status == "active" and tick_at and side in clocks:
        try:
            last = datetime.fromisoformat(tick_at)
            if timezone.is_naive(last):
                last = timezone.make_aware(last, timezone.get_current_timezone())
            clocks[side] = max(0, int(clocks[side] - (
                timezone.now() - last).total_seconds()))
        except (TypeError, ValueError):
            pass
    return clocks


def _mmss(seconds):
    """Clock text for the first paint, before the browser polls (10:00)."""
    try:
        seconds = max(0, int(seconds))
    except (TypeError, ValueError):
        seconds = 0
    return f"{seconds // 60}:{seconds % 60:02d}"


def _create_match(school, game, creator, opponent=None, seconds=DEFAULT_CHESS_SECONDS,
                  vs_computer=False):
    match = Match(school=school, game=game, creator=creator, opponent=opponent,
                  status="pending", turn=creator, vs_computer=vs_computer)
    if game == "chess":
        match.state = morabaraba.new_state(seconds)
    elif game == "connect4":
        match.state = games.connect4_new()
    elif game == "quiz":
        match.state = games.quiz_new(creator.pk, opponent.pk if opponent else games.QUIZ_BOT_ID)
    elif game == "word":
        match.state = games.word_new()
        match.status = "active"
    match.save()
    return match


def _score_row(user, matches):
    wins = draws = played = 0
    for m in matches:
        if user.pk not in {m.creator_id, m.opponent_id}:
            continue
        if m.status != "finished":
            continue
        played += 1
        if m.winner_id == user.pk:
            wins += 1
        elif m.winner_id is None:
            draws += 1
    return {"games": played, "wins": wins, "draws": draws,
            "points": wins * 3 + draws}


def _leaderboard(school, game=None, period="all"):
    # Games against the computer do not score on the school leaderboard.
    qs = Match.objects.filter(school=school, status="finished", vs_computer=False)
    if game:
        qs = qs.filter(game=game)
    now = timezone.now()
    if period == "week":
        qs = qs.filter(finished_at__gte=now - timedelta(days=7))
    elif period == "month":
        qs = qs.filter(finished_at__gte=now - timedelta(days=30))
    qs = qs.select_related("creator", "opponent", "winner")
    rows = []
    seen = set()
    users = {}
    for m in qs:
        for user in (m.creator, m.opponent):
            if user is None or user.pk in seen:
                continue
            if user.school_id != school.pk or user.role not in STAFF_ROLES:
                continue
            seen.add(user.pk)
            users[user.pk] = user
    for pk, user in users.items():
        mine = [m for m in qs if user.pk in {m.creator_id, m.opponent_id}]
        row = _score_row(user, mine)
        if row["games"]:
            row["user"] = user
            row["name"] = _display_name(user)
            row["initials"] = _initials(user)
            rows.append(row)
    rows.sort(key=lambda r: (-r["points"], -r["wins"], r["name"].lower()))
    return rows


def _stats(request):
    user = request.user
    mine = _my_matches(request)
    week_ago = timezone.now() - timedelta(days=7)
    played = mine.filter(status="finished").count()
    active = mine.filter(status="active").count()
    pending = mine.filter(opponent=user, status="pending").count()
    online = sum(1 for c in _colleagues(_school(request), user) if _online(c))
    tournament = 0
    this_week = mine.filter(finished_at__gte=week_ago).count()
    return {
        "played": played, "active": active, "pending": pending,
        "online": online, "tournament": tournament, "this_week": this_week,
    }


def _activity(request):
    user = request.user
    mine = _my_matches(request)
    recent = list(mine.filter(status="finished").order_by("-finished_at")[:5])
    return {
        # A solo Daily Word has no opponent; it is shown by its own card.
        "current": mine.filter(
            Q(opponent__isnull=False) | Q(vs_computer=True), status="active"
        ).order_by("-updated_at")[:5],
        "outgoing": mine.filter(
            creator=user, opponent__isnull=False,
            status="pending").order_by("-created_at")[:5],
        "incoming": mine.filter(opponent=user, status="pending").order_by("-created_at")[:5],
        "recent": recent,
        "achievements": _achievements(user, mine),
    }


def _achievements(user, mine):
    finished = mine.filter(status="finished")
    wins = finished.filter(winner=user).count()
    out = []
    if wins >= 1:
        out.append({"title": "First win", "note": "You won your first FunZone match."})
    if wins >= 5:
        out.append({"title": "Five wins", "note": "A steady run of good games."})
    if finished.count() >= 10:
        out.append({"title": "Good sport", "note": "Ten matches played with colleagues."})
    words = mine.filter(game="word", winner=user).count()
    if words >= 3:
        out.append({"title": "Word watcher", "note": "Three Daily Word puzzles solved."})
    return out[:3]


def _base_context(request, active="home"):
    school = _school(request)
    return {
        "active": active,
        "school": school,
        "catalogue": GAME_CATALOGUE,
        "incoming_count": _my_matches(request).filter(
            opponent=request.user, status="pending").count(),
        "me": request.user,
        "me_name": _display_name(request.user),
        "me_initials": _initials(request.user),
        "can_switch_school": (may_pick_school(request.user)
                              and staff_school(request.user) is None),
    }


# ── dashboard ────────────────────────────────────────────────────────────────
@funzone_required
def home(request):
    user = request.user
    # A Control Tower login owns every school, so it first picks the campus
    # whose games and leaderboard it wants to open.
    if may_pick_school(user) and staff_school(user) is None:
        if request.GET.get("switch"):
            request.session.pop(FUNZONE_SCHOOL_KEY, None)
            request.funzone_school = None
        elif request.method == "POST":
            from results.models import School
            chosen = School.objects.filter(pk=request.POST.get("school")).first()
            if chosen is not None:
                request.session[FUNZONE_SCHOOL_KEY] = chosen.pk
                return redirect("funzone:home")
        if _school(request) is None:
            from results.models import School
            context = _base_context(request, "home")
            context.update({
                "schools": School.objects.order_by("name"),
                "stats": {"total": 0, "played": 0, "wins": 0, "open": 0},
                "activity": [],
                "leaderboard": [],
                "my_word": None,
            })
            return render(request, "funzone/choose_school.html", context)
    school = _school(request)
    context = _base_context(request, "home")
    context.update({
        "stats": _stats(request),
        "activity": _activity(request),
        "leaderboard": _leaderboard(school)[:8],
        "my_word": _my_matches(request).filter(
            game="word", creator=user, status="active").order_by("-created_at").first(),
    })
    if request.headers.get("HX-Request"):
        return render(request, "funzone/_home_body.html", context)
    return render(request, "funzone/home.html", context)


@funzone_required
@require_GET
def challenge(request):
    user = request.user
    q = (request.GET.get("q") or "").strip()
    colleagues = _colleagues(_school(request), user)
    if q:
        colleagues = colleagues.filter(
            Q(first_name__icontains=q) | Q(last_name__icontains=q)
            | Q(username__icontains=q) | Q(email__icontains=q))
    rows = [{"user": c, "name": _display_name(c), "initials": _initials(c),
             "role": c.get_role_display(), "online": _online(c)}
            for c in colleagues[:60]]
    context = _base_context(request, "challenge")
    selected_game = request.GET.get("game") or ""
    if selected_game not in PLAYABLE_WITH_COLLEAGUE:
        selected_game = ""
    context.update({
        "rows": rows, "q": q, "selected_game": selected_game,
        "games": [g for g in GAME_CATALOGUE if g["vs_computer"]],
    })
    return render(request, "funzone/challenge.html", context)


@funzone_required
@require_POST
def send_challenge(request):
    user = request.user
    school = _school(request)
    game = (request.POST.get("game") or "").strip()
    opponent_id = (request.POST.get("opponent") or "").strip()
    if game not in PLAYABLE_WITH_COLLEAGUE:
        messages.error(request, "Choose a game to play.")
        return redirect("funzone:challenge")
    if not opponent_id.isdigit():
        messages.error(request, "Choose a colleague to challenge.")
        return redirect("funzone:challenge")
    opponent = _colleagues(school, user).filter(pk=int(opponent_id)).first()
    if opponent is None:
        messages.error(request, "You can only challenge staff of your own school.")
        return redirect("funzone:challenge")
    if _my_matches(request).filter(
            game=game, status__in=("pending", "active"),
            creator=user, opponent=opponent).exists():
        messages.info(request, "You already have a challenge open with this colleague.")
        return redirect("funzone:invitations")
    seconds = DEFAULT_CHESS_SECONDS
    if game == "chess":
        try:
            seconds = int(request.POST.get("minutes") or 10) * 60
        except (TypeError, ValueError):
            seconds = DEFAULT_CHESS_SECONDS
        seconds = max(180, min(seconds, 3600))
    match = _create_match(school, game, user, opponent, seconds)
    notify(opponent, "New FunZone challenge",
           f"{_display_name(user)} challenged you to {match.get_game_display()}.",
           reverse("funzone:invitations"))
    messages.success(request, f"Challenge sent to {_display_name(opponent)}.")
    return redirect("funzone:invitations")


@funzone_required
@require_GET
def invitations(request):
    user = request.user
    mine = _my_matches(request)
    tab = request.GET.get("tab", "incoming")
    if tab not in ("incoming", "sent", "accepted", "completed"):
        tab = "incoming"
    context = _base_context(request, "invitations")
    context.update({
        "tab": tab,
        "incoming": mine.filter(opponent=user, status="pending").order_by("-created_at"),
        "sent": mine.filter(creator=user, status="pending").order_by("-created_at"),
        "accepted": mine.filter(status="active").order_by("-updated_at"),
        "completed": mine.filter(status="finished").order_by("-finished_at")[:30],
    })
    return render(request, "funzone/invitations.html", context)


@funzone_required
@require_POST
def answer_invitation(request, pk, action):
    match = _get_match(request, pk)
    if match.opponent_id != request.user.pk:
        messages.error(request, "Only the invited colleague can answer this challenge.")
        return redirect("funzone:invitations")
    if match.status != "pending":
        messages.info(request, "That invitation is no longer open.")
        return redirect("funzone:invitations")
    if action == "accept":
        match.status = "active"
        match.started_at = timezone.now()
        state = match.state or {}
        if match.game == "chess":
            state["tick_at"] = timezone.now().isoformat()
        match.state = state
        match.turn = match.creator
        match.save()
        notify(match.creator, "Challenge accepted",
               f"{_display_name(request.user)} accepted your {match.get_game_display()} challenge.",
               reverse("funzone:play", args=[match.pk]))
        return redirect("funzone:play", pk=match.pk)
    if action == "decline":
        match.status = "declined"
        match.save()
        notify(match.creator, "Challenge declined",
               f"{_display_name(request.user)} declined your {match.get_game_display()} challenge.")
        return redirect("funzone:invitations")
    messages.error(request, "Unknown invitation action.")
    return redirect("funzone:invitations")


@funzone_required
@require_GET
def leaderboard(request):
    game = request.GET.get("game") or ""
    period = request.GET.get("period") or "all"
    if game not in GAME_LABELS:
        game = ""
    if period not in ("all", "week", "month"):
        period = "all"
    context = _base_context(request, "leaderboard")
    context.update({
        "rows": _leaderboard(_school(request), game or None, period),
        "game": game, "period": period,
    })
    return render(request, "funzone/leaderboard.html", context)


@funzone_required
@require_POST
def play_bot(request, game):
    """Start a game against the computer, with no colleague needed."""
    if game not in PLAYABLE_WITH_COLLEAGUE:
        messages.error(
            request,
            "The computer plays "
            + ", ".join(GAME_LABELS[g] for g in PLAYABLE_WITH_COLLEAGUE) + ".")
        return redirect("funzone:home")
    match = _create_match(_school(request), game, request.user, vs_computer=True)
    match.status = "active"
    match.started_at = timezone.now()
    match.turn = request.user
    state = match.state
    if game == "chess":
        state["tick_at"] = timezone.now().isoformat()
        level = (request.POST.get("skill") or "").strip()
        state["bot_level"] = (level if level in morabaraba.BOT_LEVELS
                              else morabaraba.BOT_DEFAULT_LEVEL)
    elif game == "quiz":
        skill = (request.POST.get("skill") or "").strip()
        state["bot_skill"] = (skill if skill in games.QUIZ_BOT_SKILLS
                              else games.QUIZ_BOT_DEFAULT_SKILL)
    match.state = state
    match.save()
    return redirect("funzone:play", pk=match.pk)


@funzone_required
@require_GET
def daily_word(request):
    user = request.user
    today = date.today()
    mine = _my_matches(request).filter(game="word", creator=user)
    match = next((m for m in mine[:10]
                  if (m.state or {}).get("day") == today.isoformat()), None)
    if match is None:
        match = _create_match(_school(request), "word", user)
    return redirect("funzone:play", pk=match.pk)


# ── play ─────────────────────────────────────────────────────────────────────
@funzone_required
@require_GET
def play(request, pk):
    try:
        match = _get_match(request, pk)
    except PermissionDeniedMatch:
        messages.error(request, "That game belongs to another school.")
        return redirect("funzone:home")
    if match.status == "pending":
        if match.creator_id == request.user.pk:
            messages.info(request, "Waiting for your colleague to accept.")
        return redirect("funzone:invitations")
    _clock_tick(match)
    match.refresh_from_db()
    user = request.user
    context = _base_context(request, "play")
    context.update(_panel_context(request, match))
    clocks = _clock_status(match)
    context.update({
        "match": match,
        "game_name": match.get_game_display(),
        "opponent": match.other_player(user),
        "opponent_name": ("The computer" if match.vs_computer else
                          _display_name(match.other_player(user))
                          if match.other_player(user) else ""),
        "opponent_initials": ("AI" if match.vs_computer else
                              _initials(match.other_player(user))
                              if match.other_player(user) else ""),
        "clock": clocks,
        "clock_text": {side: _mmss(value) for side, value in clocks.items()},
    })
    return render(request, "funzone/play.html", context)


@funzone_required
@require_GET
def panel(request, pk):
    try:
        match = _get_match(request, pk)
    except PermissionDeniedMatch:
        return JsonResponse({"ok": False}, status=403)
    _clock_tick(match)
    match.refresh_from_db()
    return render(request, "funzone/_panel.html", _panel_context(request, match))


@funzone_required
@require_GET
def state(request, pk):
    try:
        match = _get_match(request, pk)
    except PermissionDeniedMatch:
        return JsonResponse({"ok": False}, status=403)
    _clock_tick(match)
    match.refresh_from_db()
    user = request.user
    request.user.last_activity = timezone.now()
    request.user.save(update_fields=["last_activity"])
    state_data = match.state or {}
    return JsonResponse({
        "ok": True, "status": match.status,
        "turn": _display_name(match.turn) if match.turn else "",
        "your_turn": match.turn_id == user.pk if match.turn_id else False,
        "winner": _display_name(match.winner) if match.winner else "",
        "result": match.result, "updated": match.updated_at.isoformat(),
        "clocks": _clock_status(match),
        #: Side to move, so the page can light the clock that is running.
        "side": state_data.get("turn"),
        "round": state_data.get("round"), "scores": state_data.get("scores"),
        "opponent_online": _online(match.other_player(user)) if match.other_player(user) else False,
        "word_done": state_data.get("over", False),
    })


def _chat_context(request, match):
    """The table talk of one match, newest last."""
    rows = list(match.messages.select_related("user").order_by("created_at", "pk")[:200])
    return {
        "chat_messages": [
            {"id": m.pk, "mine": m.user_id == request.user.pk,
             "name": "You" if m.user_id == request.user.pk else _display_name(m.user),
             "body": m.body,
             "at": timezone.localtime(m.created_at).strftime("%H:%M")}
            for m in rows
        ],
        "chat_open": match.status in ("pending", "active"),
    }


def _panel_context(request, match):
    user = request.user
    state = match.state or {}
    is_chess = match.game == "chess"
    viewer_white = match.creator_id == user.pk
    my_side = "w" if viewer_white else "b"
    board = []
    points = []
    if is_chess:
        stones = state.get("points") or [""] * 24
        in_mill = set()
        for side in ("w", "b"):
            in_mill |= morabaraba.mill_points(stones, side)
        takeable = set(morabaraba.captures(state)) if state.get("capture") else set()
        for index, piece in enumerate(stones):
            row, col = morabaraba.POINTS[index]
            points.append({
                "name": morabaraba.point_name(index),
                "piece": piece,
                "mine": piece == my_side,
                "mill": bool(piece) and index in in_mill,
                "take": index in takeable,
                "x": round(col / 7 * 100, 4),
                "y": round(row / 7 * 100, 4),
            })
    cells = state.get("cells") or []
    connect_rows = []
    for row in range(games.ROWS - 1, -1, -1):
        connect_rows.append([
            {"col": c, "row": row,
             "colour": cells[c][row] if c < len(cells) and row < len(cells[c]) else ""}
            for c in range(games.COLS)])
    history = []
    if is_chess:
        history = (state.get("history") or [])
    quiz_q = None
    round_index = state.get("round", 0)
    if match.game == "quiz" and round_index < len(state.get("questions", [])):
        q = state["questions"][round_index]
        quiz_q = {"number": round_index + 1, "total": len(state["questions"]),
                  "text": q["q"],
                  "options": [{"index": i, "text": opt} for i, opt in enumerate(q["options"])]}
    answered = (match.game == "quiz"
                and games.quiz_answered(state, user.pk)) if state else False
    other = match.other_player(user)
    other_key = str(other.pk) if other else str(games.QUIZ_BOT_ID)
    return {
        "match": match, "state": state, "board": board, "me": user,
        "viewer_white": viewer_white,
        "flip": not viewer_white,
        "points": points,
        "my_side": my_side,
        "mb_phase": state.get("phase", "place"),
        "mb_capture": bool(state.get("capture")),
        "mb_hand": (state.get("in_hand") or {}).get(my_side, 0),
        "mb_stones": (state.get("points") or []).count(my_side),
        "is_my_turn": (match.turn_id == user.pk) or match.vs_computer,
        "clock": _clock_status(match),
        "draw_offer": state.get("draw_offer"),
        "connect_rows": connect_rows,
        "quiz_q": quiz_q, "quiz_answered": answered,
        "scores": state.get("scores", {}),
        "my_score": (state.get("scores") or {}).get(str(user.pk), 0),
        "opp_score": (state.get("scores") or {}).get(other_key, 0),
        "word_rows": [
            {"cells": [{"ch": ch, "mark": mark}
                       for ch, mark in zip(g["word"], g["marks"])]}
            for g in state.get("guesses", [])],
        "word_guesses": state.get("guesses", []),
        "word_tries_left": max(0, state.get("max", 6) - len(state.get("guesses", []))),
        "history": history,
        "bot_skill_label": (
            morabaraba.bot_level(state)[1]
            if match.game == "chess" and match.vs_computer
            else games.quiz_bot_skill(state)[1]
            if match.game == "quiz" and match.vs_computer else ""),
        "opponent_name": ("The computer" if match.vs_computer
                          else _display_name(other) if other else ""),
        "me_name": _display_name(user),
        "my_word": state.get("over") and state.get("winner") == str(user.pk),
        **_chat_context(request, match),
    }


def _move_reply(request, match, error=None):
    """Answer a move with the old redirect, or with the fresh panel.

    The browser sends ``X-Requested-With: fetch`` so the page can swap the
    board in place and never reload. A plain form post still redirects.
    """
    if request.headers.get("X-Requested-With") != "fetch":
        return redirect("funzone:play", pk=match.pk)
    match.refresh_from_db()
    context = _panel_context(request, match)
    context["move_error"] = error
    return render(request, "funzone/_panel.html", context)


def _apply_bot(match, state):
    """Let the computer answer the player's move.

    The computer is black (or yellow): a win for it is a loss for the player.
    """
    if match.game == "chess":
        # One turn can be a placing or a move, plus the cow it takes. All
        # the moves of the turn share one time limit.
        deadline = time.monotonic() + bot.MB_TIME_LIMIT
        for _ in range(3):
            choice = bot.morabaraba_move(state, deadline=deadline)
            if choice is None:
                break
            frm, to = choice
            state = morabaraba.move(state, frm, to)
            if state.get("over") or not state.get("capture"):
                break
        state["tick_at"] = timezone.now().isoformat()
        return state
    if match.game == "connect4":
        col = bot.connect4_move(state, "y")
        if col is None:
            return state
        return games.connect4_drop(state, col, "y")
    if match.game == "quiz":
        return games.quiz_bot_answer(state, match.creator_id)
    return state


@funzone_required
@require_POST
def move(request, pk):
    try:
        match = _get_match(request, pk)
    except PermissionDeniedMatch:
        messages.error(request, "That game belongs to another school.")
        return redirect("funzone:home")
    if match.status != "active":
        messages.info(request, "This game is not in play.")
        return redirect("funzone:play", pk=match.pk)
    user = request.user
    state = match.state or {}
    is_bot = match.vs_computer
    try:
        if match.game == "chess":
            if match.turn_id != user.pk:
                raise morabaraba.IllegalMove("It is your colleague's turn.")
            elapsed = 0
            tick_at = state.get("tick_at")
            side = "w" if match.creator_id == user.pk else "b"
            if tick_at:
                try:
                    last = datetime.fromisoformat(tick_at)
                    if timezone.is_naive(last):
                        last = timezone.make_aware(last, timezone.get_current_timezone())
                    elapsed = max(0, (timezone.now() - last).total_seconds())
                except (TypeError, ValueError):
                    elapsed = 0
            clocks = state.setdefault("clocks", {})
            if is_bot:
                elapsed = 0
            clocks[side] = max(0, clocks.get(side, DEFAULT_CHESS_SECONDS) - elapsed)
            if clocks[side] <= 0:
                state["clocks"] = clocks
                match.state = state
                _finish(match, match.other_player(user), "timeout")
                messages.info(request, "Your clock ran out.")
                return _move_reply(request, match, "Your clock ran out.")
            new_state = morabaraba.move(state, request.POST.get("from", ""),
                                        request.POST.get("to", ""))
            new_state["clocks"] = clocks
            new_state["tick_at"] = timezone.now().isoformat()
            new_state.pop("draw_offer", None)
            # The player may still owe a cow after making a mill, so the
            # computer only answers when it is really its turn.
            if (is_bot and not new_state.get("over")
                    and not new_state.get("capture")):
                new_state = _apply_bot(match, new_state)
            match.state = new_state
            if new_state.get("over"):
                if new_state.get("winner") == "w":
                    winner = match.creator
                elif new_state.get("winner") == "b" and not is_bot:
                    winner = match.opponent
                else:
                    winner = None
                match.save()
                _finish(match, winner, new_state.get("reason") or "finished")
            elif new_state.get("capture"):
                match.turn = user  # the same player still takes a cow
                match.save()
            else:
                match.turn = match.creator if is_bot else match.other_player(user)
                match.save()
            return _move_reply(request, match)

        if match.game == "connect4":
            colour = "r" if match.creator_id == user.pk else "y"
            if match.turn_id != user.pk:
                raise games.BadMove("It is your colleague's turn.")
            try:
                col = int(request.POST.get("col", "")) - 1
            except (TypeError, ValueError):
                raise games.BadMove("Choose a column from 1 to 7.")
            state = games.connect4_drop(state, col, colour)
            if is_bot and not state["over"]:
                state = _apply_bot(match, state)
            match.state = state
            if state["over"]:
                match.save()
                winner = match.creator if state.get("winner") == "r" else (
                    match.opponent if state.get("winner") == "y" and not is_bot else None)
                _finish(match, winner, state.get("reason") or "finished")
            else:
                match.turn = match.creator if is_bot else match.other_player(user)
                match.save()
            return _move_reply(request, match)

        if match.game == "quiz":
            try:
                choice = int(request.POST.get("choice", ""))
            except (TypeError, ValueError):
                raise games.BadMove("Choose an answer.")
            opponent_id = match.opponent_id or games.QUIZ_BOT_ID
            state = games.quiz_answer(state, user.pk, choice,
                                      match.creator_id, opponent_id)
            if is_bot and not state["over"]:
                state = _apply_bot(match, state)
            match.state = state
            if state["over"]:
                match.save()
                wid = state.get("winner")
                if str(match.creator_id) == wid:
                    winner = match.creator
                elif match.opponent_id and str(match.opponent_id) == wid:
                    winner = match.opponent
                else:
                    winner = None
                _finish(match, winner, state.get("reason") or "finished")
            else:
                match.save(update_fields=["state", "updated_at"])
            return _move_reply(request, match)

        if match.game == "word":
            if match.creator_id != user.pk:
                raise games.BadMove("This is not your puzzle.")
            state = games.word_guess(state, request.POST.get("guess"), user.pk)
            match.state = state
            if state["over"]:
                match.save()
                winner = user if state.get("winner") else None
                _finish(match, winner, state.get("reason") or "finished")
            else:
                match.save(update_fields=["state", "updated_at"])
            return _move_reply(request, match)

        messages.error(request, "Unknown game.")
    except (morabaraba.IllegalMove, games.BadMove) as error:
        messages.error(request, str(error))
        return _move_reply(request, match, str(error))
    return _move_reply(request, match)


@funzone_required
@require_POST
def chat(request, pk):
    """Add one chat line to a match and answer with the fresh chat box."""
    try:
        match = _get_match(request, pk)
    except PermissionDeniedMatch:
        return redirect("funzone:home")
    body = " ".join((request.POST.get("body") or "").split())
    if body and match.status in ("pending", "active"):
        MatchMessage.objects.create(match=match, user=request.user,
                                    body=body[:500])
    if request.headers.get("X-Requested-With") != "fetch":
        return redirect("funzone:play", pk=match.pk)
    return render(request, "funzone/_chat.html",
                  {"match": match, "me": request.user,
                   **_chat_context(request, match)})


@funzone_required
@require_POST
def resign(request, pk):
    try:
        match = _get_match(request, pk)
    except PermissionDeniedMatch:
        return redirect("funzone:home")
    if match.status != "active" or not (match.opponent_id or match.vs_computer):
        messages.info(request, "This game cannot be resigned.")
        return redirect("funzone:play", pk=match.pk)
    if match.vs_computer:
        # The computer has no account, so the win is carried by the result
        # text. "A draw" would hide what really happened.
        _finish(match, None, "resign")
        messages.info(request, "You resigned. The computer wins.")
        return redirect("funzone:play", pk=match.pk)
    _finish(match, match.other_player(request.user), "resign")
    messages.info(request, "You resigned the game.")
    return redirect("funzone:play", pk=match.pk)


@funzone_required
@require_POST
def draw(request, pk):
    try:
        match = _get_match(request, pk)
    except PermissionDeniedMatch:
        return redirect("funzone:home")
    state = match.state or {}
    if match.vs_computer:
        messages.info(request, "The computer does not accept draws.")
        return redirect("funzone:play", pk=match.pk)
    if match.game != "chess" or match.status != "active":
        messages.info(request, "A draw is only offered in an active Morabaraba game.")
        return redirect("funzone:play", pk=match.pk)
    if state.get("draw_offer") == request.user.pk:
        messages.info(request, "Your draw offer is already with your colleague.")
        return redirect("funzone:play", pk=match.pk)
    state["draw_offer"] = request.user.pk
    match.state = state
    match.save(update_fields=["state", "updated_at"])
    notify(match.other_player(request.user), "Draw offered",
           f"{_display_name(request.user)} offered a draw in your Morabaraba game.",
           reverse("funzone:play", args=[match.pk]))
    messages.success(request, "Draw offered.")
    return redirect("funzone:play", pk=match.pk)


@funzone_required
@require_POST
def draw_answer(request, pk, answer):
    try:
        match = _get_match(request, pk)
    except PermissionDeniedMatch:
        return redirect("funzone:home")
    state = match.state or {}
    offer = state.get("draw_offer")
    if (match.status != "active" or offer in (None, request.user.pk)
            or answer not in ("accept", "decline")):
        messages.info(request, "There is no draw offer to answer.")
        return redirect("funzone:play", pk=match.pk)
    state.pop("draw_offer", None)
    match.state = state
    if answer == "accept":
        match.save()
        _finish(match, None, "draw")
        messages.info(request, "The game is a draw.")
    else:
        match.save(update_fields=["state", "updated_at"])
        notify(match.other_player(request.user), "Draw declined",
               f"{_display_name(request.user)} declined the draw offer.")
        messages.info(request, "Draw declined.")
    return redirect("funzone:play", pk=match.pk)


@funzone_required
@require_POST
def rematch(request, pk):
    try:
        match = _get_match(request, pk)
    except PermissionDeniedMatch:
        return redirect("funzone:home")
    if match.status != "finished":
        messages.info(request, "Only a finished game can be replayed.")
        return redirect("funzone:play", pk=match.pk)
    if match.vs_computer:
        new = _create_match(match.school, match.game, request.user,
                            vs_computer=True)
        new.status = "active"
        new.started_at = timezone.now()
        new.turn = request.user
        state = new.state
        if new.game == "chess":
            state["tick_at"] = timezone.now().isoformat()
            # A rematch keeps the level the player picked last time.
            state["bot_level"] = morabaraba.bot_level(match.state)[0]
        elif new.game == "quiz":
            # A rematch keeps the skill the player picked last time.
            state["bot_skill"] = games.quiz_bot_skill(match.state)[0]
        new.state = state
        new.save()
        messages.success(request, "A new game against the computer started.")
        return redirect("funzone:play", pk=new.pk)
    if match.opponent_id is None:
        messages.info(request, "Only a finished duel can be replayed.")
        return redirect("funzone:play", pk=match.pk)
    oppose = match.other_player(request.user)
    new = _create_match(match.school, match.game, request.user, oppose)
    notify(oppose, "Rematch requested",
           f"{_display_name(request.user)} asked for a rematch at {new.get_game_display()}.",
           reverse("funzone:invitations"))
    messages.success(request, "Rematch challenge sent.")
    return redirect("funzone:invitations")
