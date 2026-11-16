"""Parent portal communication privacy regressions.

The parent Notifications page is a private inbox: only conversations and
notifications addressed to the signed-in parent may appear, and same-school
users must not be able to open another family's conversation by URL.
"""
from django.test import TestCase
from django.urls import reverse

from results.models import Notification as LegacyNotification
from results.models import School, User
from results.portal import portal_nav
from modules.communication.models import (
    Conversation,
    ConversationMember,
    Message,
    Notification,
)


class ParentCommunicationPrivacyTests(TestCase):
    def setUp(self):
        self.school = School.objects.create(
            name="Private Parents School", code="PCOMM")
        self.admin = User.objects.create_user(
            username="pcomm_admin", password="pass12345", role="admin",
            school=self.school,
        )
        self.parent = User.objects.create_user(
            username="pcomm_parent", password="pass12345", role="parent",
            school=self.school,
        )
        self.parent.must_change_password = False
        self.parent.save(update_fields=["must_change_password"])
        self.other_parent = User.objects.create_user(
            username="pcomm_other", password="pass12345", role="parent",
            school=self.school,
        )

        self.own_conv = Conversation.objects.create(
            school=self.school, title="My child discussion", created_by=self.admin,
        )
        ConversationMember.objects.create(
            conversation=self.own_conv, user=self.parent,
        )
        ConversationMember.objects.create(
            conversation=self.own_conv, user=self.admin,
        )
        Message.objects.create(
            conversation=self.own_conv, sender=self.admin,
            content="Your child's private progress note.",
        )

        self.other_conv = Conversation.objects.create(
            school=self.school, title="Another family discussion",
            created_by=self.admin,
        )
        ConversationMember.objects.create(
            conversation=self.other_conv, user=self.other_parent,
        )
        ConversationMember.objects.create(
            conversation=self.other_conv, user=self.admin,
        )
        Message.objects.create(
            conversation=self.other_conv, sender=self.admin,
            content="Another family's private note.",
        )

        self.school_wide_conv = Conversation.objects.create(
            school=self.school, title="Unjoined staff broadcast",
            conversation_type="broadcast", created_by=self.admin,
        )
        ConversationMember.objects.create(
            conversation=self.school_wide_conv, user=self.admin, is_admin=True,
        )

        self.own_notice = Notification.objects.create(
            school=self.school, user=self.parent,
            title="Your fee balance", body="Only this parent should see this.",
        )
        self.other_notice = Notification.objects.create(
            school=self.school, user=self.other_parent,
            title="Another parent notice", body="Private to another parent.",
        )
        self.legacy_notice = LegacyNotification.objects.create(
            school=self.school, actor=self.admin,
            message="School-wide staff-only feed entry",
        )

        self.client.force_login(self.parent)

    def test_private_page_shows_only_own_messages_and_notifications(self):
        resp = self.client.get(reverse("parent_communication"))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("My child discussion", body)
        self.assertIn("Your fee balance", body)
        self.assertNotIn("Another family discussion", body)
        self.assertNotIn("Another parent notice", body)
        self.assertNotIn("Unjoined staff broadcast", body)
        self.assertNotIn("School-wide staff-only feed entry", body)

    def test_legacy_school_notification_feed_redirects_parent(self):
        resp = self.client.get(reverse("notifications"))
        self.assertRedirects(resp, reverse("parent_communication"))

    def test_another_conversation_url_is_denied_even_in_same_school(self):
        resp = self.client.get(
            reverse("module_communication:conversation_detail",
                    args=[self.other_conv.pk]))
        self.assertRedirects(resp, reverse("parent_communication"))
        own = self.client.get(
            reverse("module_communication:conversation_detail",
                    args=[self.own_conv.pk]))
        self.assertEqual(own.status_code, 200)
        self.assertContains(own, "private progress note.")

    def test_mark_all_read_does_not_touch_other_users_or_legacy_feed(self):
        self.client.post(
            reverse("module_communication:notifications_mark_all_read"))
        self.own_notice.refresh_from_db()
        self.other_notice.refresh_from_db()
        self.legacy_notice.refresh_from_db()
        self.assertTrue(self.own_notice.is_read)
        self.assertFalse(self.other_notice.is_read)
        self.assertFalse(self.legacy_notice.is_read)

    def test_sidebar_and_bell_link_to_parents_private_page(self):
        labels = {item["label"]: item["url"] for item in portal_nav("parent", self.parent)}
        self.assertEqual(
            labels["Notifications"], reverse("parent_communication"))
        body = self.client.get(reverse("parent_dashboard")).content.decode()
        self.assertIn(reverse("parent_communication"), body)
        self.assertNotIn(f'href="{reverse("notifications")}"', body)
