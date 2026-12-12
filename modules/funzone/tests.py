"""FunZone tests: rules, access control, invitations and isolation."""
from unittest import mock

from django.test import TestCase
from django.urls import reverse

from results.models import School, User

from . import bot, games, morabaraba, views
from .models import Match, MatchMessage


def _point(name):
    return morabaraba.point_index(name)


class MorabarabaRulesTests(TestCase):
    def test_the_board_has_twenty_four_points_and_twelve_cows(self):
        state = morabaraba.new_state()
        self.assertEqual(len(state["points"]), 24)
        self.assertEqual(state["in_hand"], {"w": 12, "b": 12})
        self.assertEqual(len(morabaraba.legal_moves(state)), 24)

    def test_a_cow_cannot_land_on_an_occupied_point(self):
        state = morabaraba.move(morabaraba.new_state(), "", "a7")
        state["turn"] = "w"
        with self.assertRaises(morabaraba.IllegalMove):
            morabaraba.move(state, "", "a7")

    def test_three_in_a_row_takes_a_cow(self):
        state = morabaraba.new_state()
        for to in ("d7", "a7", "d6", "g7", "d5"):
            state = morabaraba.move(state, "", to)
        self.assertTrue(state["capture"])
        self.assertEqual(state["turn"], "w")
        self.assertIn(_point("a7"), morabaraba.captures(state))
        state = morabaraba.move(state, "", "a7")
        self.assertEqual(state["points"][_point("a7")], "")
        self.assertEqual(state["turn"], "b")

    def test_a_cow_in_a_mill_is_safe_while_others_stand_outside(self):
        state = morabaraba.new_state()
        for name in ("a7", "d7", "g7", "a1"):
            state["points"][_point(name)] = "b"
        state["points"][_point("g1")] = "w"
        state["turn"] = "w"
        state["capture"] = True
        allowed = morabaraba.captures(state)
        self.assertIn(_point("a1"), allowed)
        self.assertNotIn(_point("a7"), allowed)

    def test_every_cow_can_be_taken_when_all_are_in_mills(self):
        state = morabaraba.new_state()
        for name in ("a7", "d7", "g7"):
            state["points"][_point(name)] = "b"
        state["points"][_point("g1")] = "w"
        state["turn"] = "w"
        state["capture"] = True
        self.assertEqual(len(morabaraba.captures(state)), 3)

    def test_a_cow_moves_only_along_a_line(self):
        state = morabaraba.new_state()
        state.update(phase="move", in_hand={"w": 0, "b": 0}, turn="w")
        for name, side in (("a7", "w"), ("d7", "b"), ("g4", "b"), ("g1", "w")):
            state["points"][_point(name)] = side
        state = morabaraba.move(state, "a7", "a4")
        self.assertEqual(state["points"][_point("a4")], "w")
        with self.assertRaises(morabaraba.IllegalMove):
            morabaraba.move(state, "a4", "d6")

    def test_three_cows_may_fly_to_any_empty_point(self):
        state = morabaraba.new_state()
        state.update(phase="move", in_hand={"w": 0, "b": 0}, turn="w")
        for name, side in (("a7", "w"), ("d7", "b"), ("g4", "b"),
                           ("g1", "w"), ("a1", "w")):
            state["points"][_point(name)] = side
        state = morabaraba.move(state, "a7", "c4")
        self.assertEqual(state["points"][_point("c4")], "w")

    def test_losing_a_third_cow_ends_the_game(self):
        state = morabaraba.new_state()
        state.update(phase="move", in_hand={"w": 0, "b": 0})
        for name in ("a7", "a1", "g1"):
            state["points"][_point(name)] = "b"
        state["points"][_point("c4")] = "w"
        state["turn"] = "w"
        state["capture"] = True
        state = morabaraba.move(state, "", "a7")
        self.assertTrue(state["over"])
        self.assertEqual(state["winner"], "w")
        self.assertEqual(state["reason"], "fewer than three cows")


class MorabarabaBotTests(TestCase):
    """The computer makes a mill and takes the cow it wins.

    These checks use the advanced level, the only one that never plays a
    loose move, so the answer is always the same.
    """

    def test_the_computer_makes_a_mill_when_it_can(self):
        state = morabaraba.new_state()
        state["bot_level"] = "advanced"
        state["points"][_point("d7")] = "b"
        state["points"][_point("d6")] = "b"
        state["points"][_point("a7")] = "w"
        state["turn"] = "b"
        self.assertEqual(bot.morabaraba_move(state), ("", "d5"))

    def test_one_computer_turn_uses_one_time_limit(self):
        """The move and the cow it takes share a single budget."""
        match = Match(game="chess", vs_computer=True)
        state = morabaraba.new_state()
        state["bot_level"] = "advanced"
        state["points"][_point("d7")] = "b"
        state["points"][_point("d6")] = "b"
        state["points"][_point("a7")] = "w"
        state["turn"] = "b"
        seen = []
        real = bot.morabaraba_move

        def spy(state, deadline=None):
            seen.append(deadline)
            return real(state, deadline=deadline)

        with mock.patch.object(bot, "morabaraba_move", spy):
            after = views._apply_bot(match, state)
        self.assertGreaterEqual(len(seen), 2)
        self.assertIsNotNone(seen[0])
        self.assertTrue(all(d is seen[0] for d in seen))
        self.assertEqual(after["points"][_point("d5")], "b")
        self.assertFalse(after.get("capture"))

    def test_the_computer_takes_a_cow_after_its_mill(self):
        state = morabaraba.new_state()
        state["bot_level"] = "advanced"
        for name in ("d7", "d6", "d5"):
            state["points"][_point(name)] = "b"
        for name in ("a7", "g1"):
            state["points"][_point(name)] = "w"
        state["turn"] = "b"
        state["capture"] = True
        frm, to = bot.morabaraba_move(state)
        self.assertEqual(frm, "")
        self.assertIn(_point(to), morabaraba.captures(state))


class ConnectFourRulesTests(TestCase):
    def test_four_in_a_column_wins(self):
        state = games.connect4_new()
        for col, colour in ((0, "r"), (1, "y"), (0, "r"), (1, "y"),
                            (0, "r"), (1, "y"), (0, "r")):
            state = games.connect4_drop(state, col, colour)
        self.assertTrue(state["over"])
        self.assertEqual(state["winner"], "r")

    def test_full_column_is_refused(self):
        state = games.connect4_new()
        state["cells"][0] = ["r"] * games.ROWS
        with self.assertRaises(games.BadMove):
            games.connect4_drop(state, 0, "r")


def _c4_board(columns, turn="r"):
    """A Connect Four state with the given columns, lowest row first."""
    state = games.connect4_new()
    state["cells"] = [list(col) for col in columns]
    state["turn"] = turn
    return state


def _c4_threat_cols(state, colour):
    """Columns where ``colour`` would make four on its next drop."""
    return [c for c in range(games.COLS) if bot._c4_test(state, c, colour)]


def _c4_after(state, col, colour):
    probe = bot._c4_copy(state)
    probe["cells"][col].append(colour)
    return probe


def _c4_worst_threats(state, colour):
    """Most winning columns ``colour`` can reach in one setup drop."""
    worst = 0
    for col in range(games.COLS):
        if len(state["cells"][col]) >= games.ROWS:
            continue
        worst = max(worst, len(_c4_threat_cols(_c4_after(state, col, colour), colour)))
    return worst


class ConnectFourComputerTests(TestCase):
    """The computer thinks a few moves ahead, not just one."""

    def test_it_takes_a_win_on_its_own_turn(self):
        state = _c4_board([["y", "y", "y"], [], [], [], [], [], []], turn="y")
        self.assertEqual(bot.connect4_move(state, "y"), 0)

    def test_it_blocks_the_other_side_from_winning(self):
        state = _c4_board([[], [], [], [], [], ["r", "r", "r"], []], turn="y")
        self.assertEqual(bot.connect4_move(state, "y"), 5)

    def test_it_stops_a_double_threat(self):
        # The other side has two in a row and can fill the third square in
        # the middle, which would leave two ways to win. One move later is
        # too late: the computer must see it now.
        state = _c4_board([["y"], [], ["r"], ["r"], [], [], ["y"]], turn="y")
        fork = _c4_after(state, 4, "r")
        self.assertEqual(len(_c4_threat_cols(fork, "r")), 2,
                         "the test position must be a real double threat")
        self.assertGreaterEqual(_c4_worst_threats(state, "r"), 2)
        choice = bot.connect4_move(state, "y")
        self.assertIsNotNone(choice)
        after = _c4_after(state, choice, "y")
        self.assertLessEqual(_c4_worst_threats(after, "r"), 1,
                             "the computer left two ways to win")

    def test_it_builds_its_own_double_threat(self):
        state = _c4_board([["r"], [], ["y"], ["y"], [], [], ["r"]], turn="y")
        choice = bot.connect4_move(state, "y")
        self.assertIsNotNone(choice)
        after = _c4_after(state, choice, "y")
        self.assertGreaterEqual(len(_c4_threat_cols(after, "y")), 2)


class QuizRulesTests(TestCase):
    def test_five_correct_answers_win_the_duel(self):
        state = games.quiz_new(1, 2)
        for _ in range(games.QUIZ_ROUNDS):
            answer = state["questions"][state["round"]]["answer"]
            state = games.quiz_answer(state, 1, answer, 1, 2)
            wrong = (answer + 1) % 4
            state = games.quiz_answer(state, 2, wrong, 1, 2)
        self.assertTrue(state["over"])
        self.assertEqual(state["winner"], "1")
        self.assertEqual(state["scores"]["1"], games.QUIZ_ROUNDS)


class WordRulesTests(TestCase):
    def test_marks_find_hits_and_near_letters(self):
        self.assertEqual(games.word_feedback("apple", "alien"),
                         ["hit", "near", "miss", "near", "miss"])

    def test_solving_finishes_the_puzzle(self):
        state = games.word_new()
        state = games.word_guess(state, state["word"], 5)
        self.assertTrue(state["over"])
        self.assertEqual(state["winner"], "5")

    def test_wrong_guesses_end_after_six_tries(self):
        state = games.word_new()
        state["word"] = "zebra"
        for _ in range(6):
            state = games.word_guess(state, "apple", 5)
        self.assertTrue(state["over"])
        self.assertIsNone(state["winner"])


class FunZoneBase(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Fun School")
        self.other_school = School.objects.create(name="Other School")
        self.admin = User.objects.create_user(
            username="fz_admin", password="pass", role="admin",
            school=self.school)
        self.teacher = User.objects.create_user(
            username="fz_teacher", password="pass", role="teacher",
            school=self.school)
        self.colleague = User.objects.create_user(
            username="fz_colleague", password="pass", role="teacher",
            school=self.school)
        self.outsider = User.objects.create_user(
            username="fz_outsider", password="pass", role="teacher",
            school=self.other_school)
        self.student = User.objects.create_user(
            username="fz_student", password="pass", role="student",
            school=self.school)
        self.parent = User.objects.create_user(
            username="fz_parent", password="pass", role="parent",
            school=self.school)

    def challenge(self, game="chess", opponent=None):
        self.client.force_login(self.teacher)
        return self.client.post(reverse("funzone:send_challenge"), {
            "game": game, "opponent": (opponent or self.colleague).pk,
            "minutes": "10"})


class FunZoneAccessTests(FunZoneBase):
    def test_staff_can_open_the_dashboard(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("funzone:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "FunZone")

    def test_student_and_parent_are_refused_by_the_backend(self):
        for user in (self.student, self.parent):
            self.client.force_login(user)
            for name in ("funzone:home", "funzone:challenge",
                         "funzone:leaderboard"):
                self.assertEqual(
                    self.client.get(reverse(name)).status_code, 403)

    def test_store_manager_can_play(self):
        """The desk gate must not send a store manager away from FunZone."""
        from results.models import StaffRecord
        store_mgr = User.objects.create_user(
            username="fz_store_mgr", password="pass", role="staff",
            school=self.school)
        StaffRecord.objects.create(
            school=self.school, user=store_mgr, name="Fun Store Manager",
            role="Store Manager", email="store@fun.test")
        self.client.force_login(store_mgr)
        for name in ("funzone:home", "funzone:challenge",
                     "funzone:leaderboard"):
            response = self.client.get(reverse(name))
            self.assertEqual(response.status_code, 200, name)

    def test_anonymous_visitor_is_sent_to_login(self):
        response = self.client.get(reverse("funzone:home"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])

    def test_other_school_cannot_open_a_match(self):
        self.challenge()
        match = Match.objects.get()
        self.client.force_login(self.outsider)
        response = self.client.get(reverse("funzone:play", args=[match.pk]))
        self.assertEqual(response.status_code, 404)

    def test_student_sidebar_does_not_offer_funzone(self):
        from results.portal import portal_nav
        labels = [item["label"] for item in portal_nav("student", self.student)]
        self.assertNotIn("FunZone", labels)
        labels = [item["label"] for item in portal_nav("teacher", self.teacher)]
        self.assertIn("FunZone", labels)


class FunZoneGroupCampusTests(TestCase):
    """A group login keeps the campus its match belongs to."""

    def setUp(self):
        from results.models import SchoolGroup
        self.group = SchoolGroup.objects.create(name="Campus Group")
        self.campus_a = School.objects.create(name="Campus A", group=self.group)
        self.campus_b = School.objects.create(name="Campus B", group=self.group)
        self.head = User.objects.create_user(
            username="fz_head", password="pass", role="group_admin",
            school=self.campus_a, school_group=self.group)
        self.colleague = User.objects.create_user(
            username="fz_b_colleague", password="pass", role="teacher",
            school=self.campus_b)
        Match.objects.create(
            school=self.campus_b, game="word", creator=self.head,
            status="active", turn=self.head, state=games.word_new())

    def test_group_head_opens_a_match_of_another_campus(self):
        match = Match.objects.get()
        self.client.force_login(self.head)
        response = self.client.get(reverse("funzone:play", args=[match.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.session["group_campus_id"], self.campus_b.pk)

    def test_match_of_a_campus_outside_the_group_is_not_open(self):
        outside = School.objects.create(name="Elsewhere")
        match = Match.objects.create(
            school=outside, game="word", creator=self.head, status="active")
        self.client.force_login(self.head)
        response = self.client.get(reverse("funzone:play", args=[match.pk]))
        self.assertEqual(response.status_code, 404)


class FunZoneInvitationTests(FunZoneBase):
    def test_challenge_reaches_the_same_school_colleague(self):
        self.challenge()
        match = Match.objects.get()
        self.assertEqual(match.status, "pending")
        self.assertEqual(match.opponent, self.colleague)
        from modules.communication.models import Notification
        self.assertTrue(Notification.objects.filter(
            user=self.colleague, title="New FunZone challenge").exists())

    def test_cannot_challenge_a_colleague_from_another_school(self):
        self.challenge(opponent=self.outsider)
        self.assertFalse(Match.objects.exists())

    def test_cannot_challenge_a_student(self):
        self.challenge(opponent=self.student)
        self.assertFalse(Match.objects.exists())

    def test_accepting_opens_the_game_for_both_players(self):
        self.challenge()
        match = Match.objects.get()
        self.client.force_login(self.colleague)
        response = self.client.get(
            reverse("funzone:answer_invitation", args=[match.pk, "accept"]))
        self.assertEqual(response.status_code, 405)  # GET is not allowed
        response = self.client.post(
            reverse("funzone:answer_invitation", args=[match.pk, "accept"]))
        self.assertEqual(response.status_code, 302)
        match.refresh_from_db()
        self.assertEqual(match.status, "active")
        for user in (self.teacher, self.colleague):
            self.client.force_login(user)
            page = self.client.get(reverse("funzone:play", args=[match.pk]))
            self.assertEqual(page.status_code, 200)

    def test_declining_closes_the_invitation(self):
        self.challenge()
        match = Match.objects.get()
        self.client.force_login(self.colleague)
        self.client.post(
            reverse("funzone:answer_invitation", args=[match.pk, "decline"]))
        match.refresh_from_db()
        self.assertEqual(match.status, "declined")


class FunZoneGameTests(FunZoneBase):
    def _active(self, game):
        self.challenge(game=game)
        match = Match.objects.get()
        match.status = "active"
        match.started_at = match.created_at
        match.save()
        return match

    def test_a_morabaraba_cow_is_placed_on_the_server(self):
        match = self._active("chess")
        self.client.force_login(self.teacher)
        self.client.post(reverse("funzone:move", args=[match.pk]),
                         {"to": "a7"})
        match.refresh_from_db()
        self.assertEqual(
            match.state["points"][morabaraba.point_index("a7")], "w")
        self.assertEqual(match.turn, self.colleague)

    def test_the_state_view_says_which_clock_is_running(self):
        """Both pages light the clock of the side to move."""
        from django.utils import timezone
        match = self._active("chess")
        state = match.state
        state["tick_at"] = timezone.now().isoformat()
        match.state = state
        match.save()
        self.client.force_login(self.teacher)
        data = self.client.get(
            reverse("funzone:state", args=[match.pk])).json()
        self.assertEqual(data["side"], "w")
        self.client.post(reverse("funzone:move", args=[match.pk]),
                         {"to": "a7"})
        self.client.force_login(self.colleague)
        data = self.client.get(
            reverse("funzone:state", args=[match.pk])).json()
        self.assertEqual(data["side"], "b")
        self.assertLess(data["clocks"]["w"], 600)

    def test_a_clock_that_runs_out_finishes_the_game_at_zero(self):
        """The loser's clock shows 0:00 for both players afterwards."""
        from datetime import timedelta
        from django.utils import timezone
        match = self._active("chess")
        state = match.state
        state["tick_at"] = (
            timezone.now() - timedelta(seconds=700)).isoformat()
        state["turn"] = "w"
        match.state = state
        match.turn = self.teacher
        match.save()
        self.client.force_login(self.colleague)
        data = self.client.get(
            reverse("funzone:state", args=[match.pk])).json()
        match.refresh_from_db()
        self.assertEqual(match.status, "finished")
        self.assertEqual(match.result, "timeout")
        self.assertEqual(match.winner, self.colleague)
        self.assertEqual(data["clocks"]["w"], 0)
        page = self.client.get(reverse("funzone:play", args=[match.pk]))
        self.assertContains(page, "You won · timeout")

    def test_the_invitation_shows_minutes_not_seconds(self):
        self.challenge()
        self.client.force_login(self.colleague)
        body = self.client.get(reverse("funzone:invitations")).content.decode()
        self.assertIn("10 min per player", body)

    def test_connect_four_drop_is_applied(self):
        match = self._active("connect4")
        self.client.force_login(self.teacher)
        self.client.post(reverse("funzone:move", args=[match.pk]), {"col": "4"})
        match.refresh_from_db()
        self.assertEqual(match.state["cells"][3], ["r"])

    def test_quiz_answer_scores_a_point(self):
        match = self._active("quiz")
        question = match.state["questions"][0]
        self.client.force_login(self.teacher)
        self.client.post(reverse("funzone:move", args=[match.pk]),
                         {"choice": str(question["answer"])})
        match.refresh_from_db()
        self.assertEqual(
            match.state["scores"][str(self.teacher.pk)], 1)

    def test_resign_hands_the_win_to_the_colleague(self):
        match = self._active("chess")
        self.client.force_login(self.teacher)
        self.client.post(reverse("funzone:resign", args=[match.pk]))
        match.refresh_from_db()
        self.assertEqual(match.status, "finished")
        self.assertEqual(match.winner, self.colleague)
        self.assertEqual(match.result, "resign")

    def test_daily_word_does_not_break_the_dashboard(self):
        self.client.force_login(self.teacher)
        self.client.get(reverse("funzone:daily_word"))
        response = self.client.get(reverse("funzone:home"))
        self.assertEqual(response.status_code, 200)

    def test_daily_word_belongs_to_the_signed_in_teacher(self):
        self.client.force_login(self.teacher)
        response = self.client.get(reverse("funzone:daily_word"))
        self.assertEqual(response.status_code, 302)
        match = Match.objects.get(game="word")
        self.assertEqual(match.creator, self.teacher)


class FunZoneChatTests(FunZoneBase):
    """Every game has one chat box that only its two players share."""

    def setUp(self):
        super().setUp()
        self.challenge()
        self.match = Match.objects.get()
        self.match.status = "active"
        self.match.turn = self.teacher
        self.match.save()

    def say(self, user, text, **extra):
        self.client.force_login(user)
        return self.client.post(
            reverse("funzone:chat", args=[self.match.pk]),
            {"body": text}, **extra)

    def test_both_players_see_the_conversation(self):
        self.say(self.teacher, "Good luck")
        self.say(self.colleague, "You too")
        page = self.client.get(
            reverse("funzone:panel", args=[self.match.pk])).content.decode()
        self.assertIn("Good luck", page)
        self.assertIn("You too", page)
        self.assertEqual(
            MatchMessage.objects.filter(match=self.match).count(), 2)

    def test_a_blank_line_is_not_saved(self):
        self.say(self.teacher, "    ")
        self.assertFalse(MatchMessage.objects.exists())

    def test_a_long_line_is_cut_to_the_limit(self):
        self.say(self.teacher, "x" * 900)
        self.assertEqual(len(MatchMessage.objects.get().body), 500)

    def test_an_outsider_cannot_read_or_write_the_chat(self):
        self.say(self.outsider, "hello")
        self.assertFalse(MatchMessage.objects.exists())
        self.client.force_login(self.outsider)
        page = self.client.get(reverse("funzone:panel", args=[self.match.pk]))
        self.assertEqual(page.status_code, 404)

    def test_the_chat_box_is_on_every_game(self):
        from . import views
        for game in ("chess", "connect4", "quiz", "word"):
            with self.subTest(game=game):
                match = views._create_match(
                    self.school, game, self.teacher, self.colleague)
                match.status = "active"
                match.turn = self.teacher
                match.save()
                self.client.force_login(self.teacher)
                page = self.client.get(
                    reverse("funzone:play", args=[match.pk])).content.decode()
                self.assertIn("Table talk", page)
                self.assertIn('id="fz-chat-input"', page)

    def test_a_fetch_gets_only_the_chat_box(self):
        response = self.say(self.teacher, "Hello", HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Hello", body)
        self.assertIn('id="fz-chat"', body)
        self.assertNotIn("fz-board", body)

    def test_a_finished_game_still_shows_its_talk(self):
        self.say(self.teacher, "Well played")
        self.match.status = "finished"
        self.match.save()
        self.client.force_login(self.colleague)
        page = self.client.get(
            reverse("funzone:play", args=[self.match.pk])).content.decode()
        self.assertIn("Well played", page)
        self.assertNotIn('id="fz-chat-input"', page)


class FunZoneLeaderboardTests(FunZoneBase):
    def test_leaderboard_shows_only_the_current_school(self):
        from django.utils import timezone
        Match.objects.create(
            school=self.school, game="chess", creator=self.teacher,
            opponent=self.colleague, status="finished",
            winner=self.teacher, finished_at=timezone.now())
        Match.objects.create(
            school=self.other_school, game="chess", creator=self.outsider,
            opponent=self.outsider, status="finished",
            winner=self.outsider, finished_at=timezone.now())
        self.client.force_login(self.teacher)
        body = self.client.get(reverse("funzone:leaderboard")).content.decode()
        self.assertIn(self.teacher.get_full_name() or self.teacher.username, body)
        self.assertNotIn(self.outsider.username, body)


class FunZonePortalSidebarTests(TestCase):
    """FunZone appears in every staff portal, and never in a student's."""

    def setUp(self):
        from results.models import SchoolGroup, StaffRecord
        self.group = SchoolGroup.objects.create(name="Sidebar Group")
        self.school = School.objects.create(name="Sidebar School", group=self.group)
        self.campus = School.objects.create(name="Sidebar Campus", group=self.group)
        self.ceo = User.objects.create_user(
            username="fz_ceo_sidebar", password="pass", role="ceo")
        self.accountant = User.objects.create_user(
            username="fz_acct_sidebar", password="pass", role="staff",
            school=self.school)
        StaffRecord.objects.create(
            school=self.school, user=self.accountant, name="Sidebar Bursar",
            role="Accountant", email="bursar@sidebar.test")
        self.head = User.objects.create_user(
            username="fz_head_sidebar", password="pass", role="group_admin",
            school=self.school, school_group=self.group)

    def _labels(self, nav):
        return [item["label"] for item in nav]

    def test_accountant_portal_offers_funzone(self):
        from results.portal import portal_nav
        labels = self._labels(portal_nav("staff", self.accountant))
        self.assertIn("FunZone", labels)

    def test_ceo_control_tower_offers_funzone(self):
        from django.template.loader import render_to_string
        html = render_to_string(
            "partials/ct_sidebar.html",
            {"user": self.ceo, "active": "control_tower"})
        self.assertIn(reverse("funzone:home"), html)

    def test_hr_sidebar_offers_funzone(self):
        from django.template.loader import render_to_string
        html = render_to_string(
            "results/hr_includes/sub_sidebar.html", {"active": "dashboard"})
        self.assertIn(reverse("funzone:home"), html)

    def test_tuition_admin_sidebar_offers_funzone(self):
        from django.contrib.sessions.backends.db import SessionStore
        from django.template.loader import render_to_string
        from django.test import RequestFactory
        request = RequestFactory().get("/tuition/")
        request.user = self.accountant
        request.session = SessionStore()
        html = render_to_string("results/tuition/base.html", {}, request=request)
        self.assertIn(reverse("funzone:home"), html)

    def test_group_head_office_offers_funzone(self):
        from results import group_office
        sections = group_office.nav_sections(
            self.head, self.school, "overview")
        items = [item for section in sections for item in section["items"]]
        row = next(item for item in items if item["label"] == "FunZone")
        self.assertIn(reverse("funzone:home"), row["url"])
        self.assertIn(f"campus={self.school.pk}", row["url"])

    def test_ceo_picks_one_school_before_playing(self):
        self.client.force_login(self.ceo)
        page = self.client.get(reverse("funzone:home"))
        self.assertContains(page, "Choose a school")
        # Other pages wait for the choice instead of failing.
        before = self.client.get(reverse("funzone:leaderboard"))
        self.assertEqual(before.status_code, 302)
        self.assertEqual(before["Location"], reverse("funzone:home"))
        self.client.post(reverse("funzone:home"), {"school": self.school.pk})
        self.assertEqual(
            self.client.session["funzone_school_id"], self.school.pk)
        page = self.client.get(reverse("funzone:home"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, self.school.name)


class FunZoneComputerTests(FunZoneBase):
    """A single member can play Chess and Connect Four against the system."""

    def _start(self, game):
        self.client.force_login(self.teacher)
        return self.client.post(reverse("funzone:play_bot", args=[game]))

    def test_a_computer_game_needs_no_colleague(self):
        response = self._start("chess")
        match = Match.objects.get()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(match.vs_computer)
        self.assertIsNone(match.opponent)
        self.assertEqual(match.status, "active")
        self.assertEqual(match.turn, self.teacher)

    def test_the_computer_answers_a_morabaraba_placement(self):
        self._start("chess")
        match = Match.objects.get()
        self.client.post(reverse("funzone:move", args=[match.pk]),
                         {"to": "a7"})
        match.refresh_from_db()
        self.assertEqual(match.status, "active")
        self.assertEqual(match.turn, self.teacher)
        self.assertEqual(match.state["history"][0], "places a7")
        self.assertEqual(len(match.state["history"]), 2)

    def test_a_fetch_move_returns_the_panel_without_a_redirect(self):
        self._start("chess")
        match = Match.objects.get()
        response = self.client.post(
            reverse("funzone:move", args=[match.pk]),
            {"to": "a7"},
            HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "places a7")
        self.assertContains(response, 'data-side="w"')

    def test_a_bad_fetch_move_says_why_in_the_panel(self):
        self._start("chess")
        match = Match.objects.get()
        self.client.post(reverse("funzone:move", args=[match.pk]),
                         {"to": "a7"})
        response = self.client.post(
            reverse("funzone:move", args=[match.pk]),
            {"to": "a7"},
            HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "not empty")
        match.refresh_from_db()
        self.assertEqual(len(match.state["history"]), 2)

    def test_the_computer_answers_a_connect_four_drop(self):
        self._start("connect4")
        match = Match.objects.get()
        self.client.post(reverse("funzone:move", args=[match.pk]), {"col": "4"})
        match.refresh_from_db()
        self.assertEqual(sum(len(c) for c in match.state["cells"]), 2)
        self.assertEqual(match.state["cells"][3][0], "r")
        self.assertEqual(match.turn, self.teacher)

    def test_home_still_renders_with_a_computer_game(self):
        self._start("chess")
        response = self.client.get(reverse("funzone:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "The computer")

    def test_a_computer_win_is_not_a_school_score(self):
        self._start("connect4")
        match = Match.objects.get()
        match.status = "finished"
        match.winner = self.teacher
        match.result = "four in a row"
        match.save()
        response = self.client.get(reverse("funzone:leaderboard"))
        self.assertEqual(response.context["rows"], [])

    def test_a_student_or_parent_cannot_start_a_computer_game(self):
        for user in (self.student, self.parent):
            self.client.force_login(user)
            response = self.client.post(
                reverse("funzone:play_bot", args=["chess"]))
            self.assertEqual(response.status_code, 403)
        self.assertFalse(Match.objects.exists())


class FunZoneBlockedRoleTests(FunZoneBase):
    """Students and parents get no FunZone route and no sidebar link."""

    def test_every_funzone_route_refuses_students_and_parents(self):
        self.challenge()
        match = Match.objects.get()
        routes = [
            reverse("funzone:home"),
            reverse("funzone:challenge"),
            reverse("funzone:invitations"),
            reverse("funzone:leaderboard"),
            reverse("funzone:daily_word"),
            reverse("funzone:play", args=[match.pk]),
            reverse("funzone:panel", args=[match.pk]),
            reverse("funzone:state", args=[match.pk]),
        ]
        posts = [
            (reverse("funzone:move", args=[match.pk]), {"col": "1"}),
            (reverse("funzone:resign", args=[match.pk]), {}),
            (reverse("funzone:draw", args=[match.pk]), {}),
            (reverse("funzone:rematch", args=[match.pk]), {}),
            (reverse("funzone:play_bot", args=["chess"]), {}),
        ]
        for user in (self.student, self.parent):
            self.client.force_login(user)
            for url in routes:
                self.assertEqual(self.client.get(url).status_code, 403, url)
            for url, data in posts:
                self.assertEqual(
                    self.client.post(url, data).status_code, 403, url)

    def test_student_and_parent_sidebars_hide_funzone(self):
        from results.portal import portal_nav
        for role, user in (("student", self.student), ("parent", self.parent)):
            labels = [item["label"] for item in portal_nav(role, user)]
            self.assertNotIn("FunZone", labels)
            self.assertNotIn("funzone", " ".join(
                str(item.get("url") or "") for item in portal_nav(role, user)))


class FunZoneQuizComputerTests(FunZoneBase):
    """One member can play the Staff Quiz Duel against the computer."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.teacher)
        self.client.post(reverse("funzone:play_bot", args=["quiz"]))
        self.match = Match.objects.get()

    def test_a_quiz_game_starts_without_a_colleague(self):
        self.assertTrue(self.match.vs_computer)
        self.assertIsNone(self.match.opponent)
        self.assertEqual(self.match.status, "active")
        page = self.client.get(reverse("funzone:play", args=[self.match.pk]))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "The computer")

    def test_the_computer_answers_every_round(self):
        for _ in range(games.QUIZ_ROUNDS):
            self.client.post(reverse("funzone:move", args=[self.match.pk]),
                             {"choice": "0"})
        self.match.refresh_from_db()
        state = self.match.state
        self.assertTrue(state["over"])
        self.assertEqual(
            len(state["answers"][str(self.teacher.pk)]), games.QUIZ_ROUNDS)
        self.assertEqual(
            len(state["answers"][str(games.QUIZ_BOT_ID)]), games.QUIZ_ROUNDS)
        self.assertEqual(self.match.status, "finished")

    def test_a_computer_quiz_win_says_so(self):
        self.match.status = "finished"
        self.match.winner = None
        self.match.result = "higher score"
        self.match.save()
        page = self.client.get(reverse("funzone:play", args=[self.match.pk]))
        self.assertContains(page, "The computer wins")
        self.assertContains(page, "Higher score")


class FunZoneComputerResignTests(FunZoneBase):
    """A computer game can be resigned and the result is shown."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.teacher)
        self.client.post(reverse("funzone:play_bot", args=["chess"]))
        self.match = Match.objects.get()

    def test_the_resign_button_is_shown_for_a_computer_game(self):
        page = self.client.get(reverse("funzone:play", args=[self.match.pk]))
        self.assertContains(page, reverse("funzone:resign", args=[self.match.pk]))

    def test_resigning_finishes_the_game_for_the_computer(self):
        self.client.post(reverse("funzone:resign", args=[self.match.pk]))
        self.match.refresh_from_db()
        self.assertEqual(self.match.status, "finished")
        self.assertEqual(self.match.result, "resign")
        self.assertIsNone(self.match.winner)
        page = self.client.get(reverse("funzone:play", args=[self.match.pk]))
        self.assertContains(page, "The computer wins")
        self.assertContains(page, "You lost to the computer")


class FunZoneChessLevelTests(FunZoneBase):
    """The player picks how far ahead the Morabaraba computer looks."""

    def _start(self, level=None):
        self.client.force_login(self.teacher)
        data = {"skill": level} if level else {}
        self.client.post(reverse("funzone:play_bot", args=["chess"]), data)
        return Match.objects.order_by("-pk").first()

    def test_each_level_is_saved_and_shown_with_its_depth(self):
        for level in morabaraba.BOT_LEVEL_ORDER:
            with self.subTest(level=level):
                match = self._start(level)
                self.assertEqual(match.state["bot_level"], level)
                page = self.client.get(reverse("funzone:play", args=[match.pk]))
                self.assertContains(page, "Computer level:")
                self.assertContains(
                    page, f"<b>{morabaraba.BOT_LEVELS[level]['label']}</b>")

    def test_a_deeper_level_searches_further_ahead(self):
        depths = [morabaraba.BOT_LEVELS[k]["depth"]
                  for k in morabaraba.BOT_LEVEL_ORDER]
        self.assertEqual(depths, sorted(depths))
        self.assertGreater(depths[-1], depths[0])

    def test_a_stronger_level_slips_less_often(self):
        slips = [morabaraba.BOT_LEVELS[k]["slip"]
                 for k in morabaraba.BOT_LEVEL_ORDER]
        self.assertEqual(slips, sorted(slips, reverse=True))
        self.assertEqual(slips[-1], 0.0)

    def test_a_move_finishes_inside_the_time_limit(self):
        import time

        self.assertLessEqual(bot.MB_TIME_LIMIT, 0.8)
        match = self._start("advanced")
        state = Match.objects.get(pk=match.pk).state
        started = time.monotonic()
        choice = bot.morabaraba_move(state)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertIsNotNone(choice)

    def test_the_search_stops_when_time_runs_out(self):
        state = morabaraba.new_state()
        state["bot_level"] = "advanced"
        original = bot.MB_TIME_LIMIT
        bot.MB_TIME_LIMIT = 0.0
        try:
            choice = bot.morabaraba_move(state)
        finally:
            bot.MB_TIME_LIMIT = original
        self.assertIn(choice[1], {morabaraba.point_name(i) for i in range(24)})
        frm, to = choice
        self.assertEqual(frm, "")
        self.assertIn(to, {morabaraba.point_name(i) for i in range(24)})

    def test_an_unknown_level_falls_back_to_intermediate(self):
        for level in (None, "impossible"):
            with self.subTest(level=level):
                match = self._start(level)
                self.assertEqual(match.state["bot_level"], "intermediate")
                page = self.client.get(reverse("funzone:play", args=[match.pk]))
                self.assertContains(page, "<b>Intermediate</b>")

    def test_each_level_answers_with_a_legal_move(self):
        for level in morabaraba.BOT_LEVEL_ORDER:
            with self.subTest(level=level):
                match = self._start(level)
                self.client.post(reverse("funzone:move", args=[match.pk]),
                                 {"to": "d7"})
                match.refresh_from_db()
                self.assertEqual(len(match.state["points"]), 24)
                self.assertEqual(match.state["points"].count("w"), 1)
                self.assertEqual(match.state["points"].count("b"), 1)

    def test_a_rematch_keeps_the_chosen_level(self):
        match = self._start("advanced")
        match.status = "finished"
        match.save(update_fields=["status"])
        self.client.post(reverse("funzone:rematch", args=[match.pk]))
        new = Match.objects.order_by("-pk").first()
        self.assertNotEqual(new.pk, match.pk)
        self.assertEqual(new.state["bot_level"], "advanced")

    def test_the_game_page_spells_out_the_rules(self):
        match = self._start("beginner")
        page = self.client.get(reverse("funzone:play", args=[match.pk]))
        self.assertContains(page, "How to play Morabaraba")
        self.assertContains(page, "Three of your cows in a line make a mill")


class FunZoneQuizSkillTests(FunZoneBase):
    """The player picks the computer's quiz skill before the duel."""

    def _start(self, skill=None):
        self.client.force_login(self.teacher)
        data = {"skill": skill} if skill else {}
        self.client.post(reverse("funzone:play_bot", args=["quiz"]), data)
        return Match.objects.order_by("-pk").first()

    def test_each_choice_is_saved_and_shown_on_the_game_page(self):
        for skill, label in (("easy", "Easy"), ("hard", "Hard")):
            with self.subTest(skill=skill):
                match = self._start(skill)
                self.assertEqual(match.state["bot_skill"], skill)
                page = self.client.get(reverse("funzone:play", args=[match.pk]))
                self.assertContains(page, "Computer skill:")
                self.assertContains(page, f"<b>{label}</b>")

    def test_normal_skill_is_the_default(self):
        for skill in (None, "impossible"):
            with self.subTest(skill=skill):
                match = self._start(skill)
                self.assertEqual(match.state["bot_skill"], "normal")
                page = self.client.get(reverse("funzone:play", args=[match.pk]))
                self.assertContains(page, "<b>Normal</b>")

    def test_hard_answers_right_and_easy_answers_wrong_at_the_same_odds(self):
        from unittest import mock

        for skill, correct in (("hard", True), ("easy", False)):
            with self.subTest(skill=skill):
                match = self._start(skill)
                answer = match.state["questions"][0]["answer"]
                with mock.patch("modules.funzone.games.random.random",
                                return_value=0.5):
                    self.client.post(
                        reverse("funzone:move", args=[match.pk]),
                        {"choice": "0"})
                match.refresh_from_db()
                given = match.state["answers"][str(games.QUIZ_BOT_ID)][0]
                self.assertEqual(given == answer, correct)

    def test_a_rematch_keeps_the_chosen_skill(self):
        match = self._start("hard")
        match.status = "finished"
        match.save(update_fields=["status"])
        self.client.post(reverse("funzone:rematch", args=[match.pk]))
        new = Match.objects.order_by("-pk").first()
        self.assertNotEqual(new.pk, match.pk)
        self.assertEqual(new.state["bot_skill"], "hard")
