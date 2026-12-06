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


class DemoAwareBackend(ModelBackend):
    """``ModelBackend`` that refuses the published demo account when demo
    mode is off.

    The guard lives in ``user_can_authenticate`` so it applies to every login
    surface built on this backend — the main sign-in view, the portal login
    page and the Django admin — instead of only the view that happened to
    filter the typed username.
    """

    def user_can_authenticate(self, user):
        from .demo_views import demo_account_blocked

        if demo_account_blocked(user):
            return False
        return super().user_can_authenticate(user)


class TolerantUsernameBackend(DemoAwareBackend):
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
