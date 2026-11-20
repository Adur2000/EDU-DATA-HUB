"""Profile-picture helpers shared by the avatar view and template filters.

Uploaded pictures live in two places depending on which screen saved them
(``User.image`` from Edit Profile, ``UserProfile.image`` from the staff
record flow) and MEDIA_ROOT is not publicly served on every deployment.
Everything that needs a picture therefore goes through here: the avatar
endpoint streams the bytes, and the templates link to that endpoint instead
of base64-encoding the file into every page.
"""
import os

MIME_BY_SUFFIX = {
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
}


def avatar_field(user):
    """The first populated ImageField for ``user``, or ``None``."""
    if not user:
        return None
    candidates = [getattr(user, "image", None)]
    try:
        candidates.append(getattr(getattr(user, "userprofile"), "image", None))
    except Exception:
        pass
    for field in candidates:
        if not field:
            continue
        try:
            if field.storage.exists(field.name):
                return field
        except (ValueError, OSError, AttributeError):
            continue
    return None


def avatar_bytes(user):
    """``(payload, mime_type)`` for the user's picture, or ``None``."""
    field = avatar_field(user)
    if not field:
        return None
    try:
        with field.open("rb") as handle:
            payload = handle.read()
    except (ValueError, OSError, AttributeError):
        return None
    suffix = os.path.splitext(field.name)[1].lower()
    return payload, MIME_BY_SUFFIX.get(suffix, "image/jpeg")
