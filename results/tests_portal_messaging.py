"""Portal messaging: start, reply and privacy for every non-admin portal.

The school-admin Communication hub is untouched by these tests. They cover the
teacher/staff inbox, the parent inbox and the new student inbox: each one must
offer a way to start a private conversation with someone in the same school,
open that thread, reply inside it, and never reach a thread they are not in.
"""
from django.test import TestCase
from django.urls import reverse

from modules.communication.models import (
    Conversation,
    ConversationMember,
    Message,
)
from results.models import School, User


class PortalMessagingTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(name="Messaging School", code="MSG")
        self.other_school = School.objects.create(name="Elsewhere", code="ELSE")

        self.admin = User.objects.create_user(
            username="msg_admin", password="pass12345", role="admin",
            school=self.school, first_name="Ada", last_name="Admin")
        self.teacher = User.objects.create_user(
            username="msg_teacher", password="pass12345", role="teacher",
            school=self.school, first_name="Tom", last_name="Teacher")
        self.colleague = User.objects.create_user(
            username="msg_colleague", password="pass12345", role="staff",
            school=self.school, first_name="Sam", last_name="Store")
        self.parent = User.objects.create_user(
            username="msg_parent", password="pass12345", role="parent",
            school=self.school, first_name="Pat", last_name="Parent")
        self.other_parent = User.objects.create_user(
            username="msg_parent2", password="pass12345", role="parent",
            school=self.school, first_name="Quinn", last_name="Other")
        self.student = User.objects.create_user(
            username="msg_student", password="pass12345", role="student",
            school=self.school, first_name="Sue", last_name="Student")
        self.outsider = User.objects.create_user(
            username="msg_outsider", password="pass12345", role="teacher",
            school=self.school, first_name="Ola", last_name="Outsider")
        self.foreigner = User.objects.create_user(
            username="msg_foreign", password="pass12345", role="teacher",
            school=self.other_school, first_name="Fran", last_name="Foreign")

        for user in (self.teacher, self.colleague, self.parent,
                     self.other_parent, self.student, self.outsider,
                     self.foreigner):
            user.must_change_password = False
            user.save(update_fields=["must_change_password"])

    def _start(self, user, contact, text="Hello there"):
        self.client.force_login(user)
        return self.client.post(reverse("portal_message_start"),
                                {"contact": contact, "content": text})

    # ── Starting a conversation ───────────────────────────────────────────
    def test_teacher_inbox_offers_a_searchable_contact_list(self):
        self.client.force_login(self.teacher)
        resp = self.client.get(reverse("teacher_communication"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("New message", body)
        self.assertIn(reverse("portal_message_start"), body)
        # Same-school people appear, other tenants never do.
        self.assertIn("Sam Store", body)
        self.assertIn("Ada Admin", body)
        self.assertNotIn("Fran Foreign", body)

    def test_teacher_starts_conversation_and_it_opens(self):
        resp = self._start(self.teacher, f"u:{self.colleague.pk}", "Need more chalk")
        conv = Conversation.objects.get(conversation_type="direct")
        self.assertRedirects(resp, reverse("portal_conversation", args=[conv.pk]))
        self.assertEqual(conv.school, self.school)
        self.assertEqual(
            set(conv.members.values_list("user_id", flat=True)),
            {self.teacher.pk, self.colleague.pk})
        self.assertTrue(
            conv.messages.filter(sender=self.teacher, content="Need more chalk").exists())

        thread = self.client.get(reverse("portal_conversation", args=[conv.pk]))
        self.assertEqual(thread.status_code, 200)
        self.assertContains(thread, "Need more chalk")

    def test_second_message_reuses_the_same_direct_thread(self):
        self._start(self.teacher, f"u:{self.colleague.pk}", "First")
        self._start(self.teacher, f"u:{self.colleague.pk}", "Second")
        self.assertEqual(Conversation.objects.filter(conversation_type="direct").count(), 1)
        conv = Conversation.objects.get()
        self.assertEqual(conv.messages.filter(message_type="text").count(), 2)

    def test_reply_returns_to_the_portal_thread(self):
        self._start(self.teacher, f"u:{self.colleague.pk}", "Ping")
        conv = Conversation.objects.get()

        self.client.force_login(self.colleague)
        target = reverse("portal_conversation", args=[conv.pk])
        resp = self.client.post(
            reverse("module_communication:message_send", args=[conv.pk]),
            {"content": "Pong", "next": target})
        self.assertRedirects(resp, target)
        self.assertTrue(
            conv.messages.filter(sender=self.colleague, content="Pong").exists())

    def test_message_send_ignores_an_external_next_url(self):
        self._start(self.teacher, f"u:{self.colleague.pk}", "Ping")
        conv = Conversation.objects.get()
        self.client.force_login(self.colleague)
        resp = self.client.post(
            reverse("module_communication:message_send", args=[conv.pk]),
            {"content": "Pong", "next": "https://evil.example.com/"})
        self.assertFalse(resp.url.startswith("https://evil.example.com"))

    # ── Who each role may contact ─────────────────────────────────────────
    def test_parent_contacts_school_adults_not_other_parents(self):
        self.client.force_login(self.parent)
        body = self.client.get(reverse("parent_communication")).content.decode()
        self.assertIn("Ada Admin", body)
        self.assertIn("Tom Teacher", body)
        self.assertNotIn("Quinn Other", body)

    def test_parent_can_start_and_reply(self):
        resp = self._start(self.parent, f"u:{self.admin.pk}", "Fee question")
        conv = Conversation.objects.get()
        self.assertRedirects(resp, reverse("portal_conversation", args=[conv.pk]))

        self.client.force_login(self.admin)
        self.client.post(
            reverse("module_communication:message_send", args=[conv.pk]),
            {"content": "Answered", "next": reverse("portal_conversation", args=[conv.pk])})
        self.client.force_login(self.parent)
        body = self.client.get(reverse("portal_conversation", args=[conv.pk])).content.decode()
        self.assertIn("Answered", body)

    def test_parent_cannot_reach_a_parent_outside_the_list(self):
        self._start(self.parent, f"u:{self.other_parent.pk}", "Hi")
        self.assertFalse(Conversation.objects.exists())

    def test_student_has_an_inbox_and_can_write_to_a_teacher(self):
        self.client.force_login(self.student)
        resp = self.client.get(reverse("student_communication"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Tom Teacher", resp.content.decode())

        resp = self._start(self.student, f"u:{self.teacher.pk}", "Homework help")
        conv = Conversation.objects.get()
        self.assertRedirects(resp, reverse("portal_conversation", args=[conv.pk]))
        body = self.client.get(reverse("portal_conversation", args=[conv.pk])).content.decode()
        self.assertIn("Homework help", body)

    def test_store_manager_staff_account_uses_the_teacher_inbox(self):
        self.client.force_login(self.colleague)
        resp = self.client.get(reverse("teacher_communication"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Tom Teacher", resp.content.decode())

    # ── Private by default ────────────────────────────────────────────────
    def test_thread_is_invisible_to_non_members(self):
        self._start(self.teacher, f"u:{self.colleague.pk}", "Private")
        conv = Conversation.objects.get()

        for user in (self.outsider, self.parent, self.student):
            self.client.force_login(user)
            resp = self.client.get(reverse("portal_conversation", args=[conv.pk]))
            self.assertEqual(resp.status_code, 404, user.username)

    def test_thread_is_invisible_across_schools(self):
        self._start(self.teacher, f"u:{self.colleague.pk}", "Private")
        conv = Conversation.objects.get()
        self.client.force_login(self.foreigner)
        resp = self.client.get(reverse("portal_conversation", args=[conv.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_inbox_lists_group_conversations_the_user_was_added_to(self):
        group = Conversation.objects.create(
            school=self.school, title="Science Department",
            conversation_type="group", created_by=self.admin)
        ConversationMember.objects.create(conversation=group, user=self.admin)
        ConversationMember.objects.create(conversation=group, user=self.colleague)
        Message.objects.create(conversation=group, sender=self.admin, content="Meeting at 4")

        self.client.force_login(self.colleague)
        body = self.client.get(reverse("teacher_communication")).content.decode()
        self.assertIn("Science Department", body)
        thread = self.client.get(reverse("portal_conversation", args=[group.pk]))
        self.assertContains(thread, "Meeting at 4")

    def test_communication_row_shows_new_messages_from_login(self):
        """The sidebar badge announces new messages before the inbox is opened.

        A teacher writes to the colleague; on the colleague's dashboard (not
        the inbox) the Communication row must carry the count, and reading the
        thread clears it.
        """
        from django.core.cache import cache

        self._start(self.teacher, f"u:{self.colleague.pk}", "Urgent note")

        import re

        def sidebar_badge():
            body = self.client.get(reverse("staff_dashboard")).content.decode()
            match = re.search(r'class="ps-badge">(\d+) new<', body)
            return int(match.group(1)) if match else 0

        cache.clear()
        self.client.force_login(self.colleague)
        # One unread message + the "new message" notice it raised.
        self.assertEqual(sidebar_badge(), 2)

        conv = Conversation.objects.get()
        self.client.get(reverse("portal_conversation", args=[conv.pk]))
        cache.clear()
        self.assertEqual(sidebar_badge(), 0)

    def test_new_notification_reaches_the_recipient(self):
        self._start(self.teacher, f"u:{self.colleague.pk}", "Check this")
        from modules.communication.models import Notification

        note = Notification.objects.filter(user=self.colleague).first()
        self.assertIsNotNone(note)
        self.assertIn("Check this", note.body or "")
