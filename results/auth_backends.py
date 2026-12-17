"""Forgiving username lookup for sign-in.

Django's ``ModelBackend`` matches ``username`` exactly, so ``Cynthia`` and
``cynthia`` are different accounts and ``DEMO`` is no account at all. On
phones the keyboard capitalises the first letter automatically, so people
whose username was stored in lower case were told "invalid username or
password" even with the right password.

This backend keeps the exact match as the fast path (``ModelBackend`` runs
first) and adds two fallbacks that still require the *password* to be
correct:

1. case-insensitive username (surrounding whitespace ignored),
2. email address, for people who sign in with the address on file.

Uniqueness is never assumed: when several accounts share the spelling up to
case, each one is checked against the supplied password and the first
authenticated match wins.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend

UserModel = get_user_model()


class SessionUserBackend(ModelBackend):
    """Load the signed-in user with the school and profile rows pages need.

    One SELECT with joins replaces the separate school, school-group, group
    plan and avatar-record queries made on every authenticated request.
    """

    def get_user(self, user_id):
        try:
            user = UserModel._default_manager.select_related(
                "school__group__plan", "school_group__plan",
                "userprofile", "teacher", "staff_record", "student_profile",
            ).get(pk=user_id)
        except UserModel.DoesNotExist:
            return None
        if not self.user_can_authenticate(user):
            return None
        # Tell avatars.user_with_records that the profile rows are already on
        # this instance, so it does not repeat the same SELECT on this page.
        user._records_loaded = True
        return user


class TolerantUsernameBackend(ModelBackend):
    """Case-insensitive username / email sign-in with password verification."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        field = UserModel.USERNAME_FIELD
        if username is None:
            username = kwargs.get(field)
        if username is None or password is None:
            return None

        identifier = str(username).strip()
        if not identifier:
            return None

        # 1. Username ignoring case (and stray whitespace from copy/paste).
        for user in (
            UserModel._default_manager.filter(**{f"{field}__iexact": identifier}).order_by("id")
        ):
            if user.check_password(password) and self.user_can_authenticate(user):
                return user

        # 2. Email address, so the address on file also works as a login.
        if "@" in identifier:
            for user in UserModel._default_manager.filter(email__iexact=identifier).order_by("id"):
                if user.check_password(password) and self.user_can_authenticate(user):
                    return user

        return None
